"""Regression coverage for test archives, migration, preview and daily analytics."""
from datetime import date
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, func

from backend.archive import canonical_hash, publish
from backend.db import logs, versions, make_engine, stock_refs
from backend.main import create_app
from backend.observations import verify_observations
from backend.period_reports import build_period_report
from backend.portfolio import exact_report, snapshot_history
from backend.schemas import DailyReport
from backend.security import password_hash
from backend.webdav_backup import check_database
from test_archive import DAY, ORIGIN, HEAD, TOKEN, engine, report
from test_monitoring import build, NOW, states
from test_unified_migration import _run_alembic

DATE = date.fromisoformat(DAY)


def fixture_payload(test=False):
    payload = report().model_dump(mode="json")
    if test:
        payload["market_summary"]["is_test"] = True
    payload["sector_rankings"] = [{"thscode": "881155.TI", "pct_change": 1.5}]
    payload["market_funds"] = {"market_scope": "SH_SZ", "amount_cny": "123.45"}
    payload["stock_daily"] = [{"market": "SZ", "code": "000001", "price_basis": "unadjusted", "close": 20}]
    payload["tomorrow_watchlist"] = [{"type": "stock", "market": "SZ", "code": "000001", "reason": "private"}]
    for key in ("sector_rankings", "stock_daily", "market_funds", "tomorrow_watchlist"):
        payload["data_quality"][key] = {"status": "verified", "source_ids": ["example"], "note": ""}
    return payload


def login(client):
    assert client.post("/api/v1/login", headers=HEAD,
        json={"username": "admin", "password": "test-password"}).is_success


def period(engine):
    return build_period_report(engine, "week", DATE, now=NOW)


def test_preview_and_separate_archives(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as client:
        payload = fixture_payload(True)
        route = "/api/v1/reports"
        assert client.post(route + "/preview", headers=HEAD, json=payload).status_code == 401
        login(client)
        assert client.post(route + "/preview", json=payload).status_code == 403
        check = client.post(route + "/preview", headers=HEAD, json=payload).json()
        assert check["status"] == "preview" and check["projected_status"] == "created"
        assert check["is_test"] and not check["report_url"] and "private" not in json.dumps(check)
        with engine.connect() as conn:
            for table in (logs, versions, stock_refs):
                assert conn.scalar(select(func.count()).select_from(table)) == 0
        saved = client.post(route + "/import", headers=HEAD, json=payload).json()
        assert saved["quality"] == check["quality"] and saved["report_url"].endswith("&test=1")
        assert client.get(route).json() == []
        assert client.get(route + "/" + DAY).status_code == 404
        assert client.get(route + "?test=true").json()[0]["latest_version"] == 1
        assert client.get(route + "/" + DAY + "?test=1").json()["report"] == payload
        assert client.get("/api/v1/stocks?q=000001").json() == []
        assert client.get("/api/v1/stocks/SZ/000001").json() == []
        assert snapshot_history(engine) == [] and period(engine)["coverage"]["archived_days"] == 0
        assert verify_observations(engine, DATE, DATE, DATE, "watch", now=NOW)["total"] == 0
        assert publish(engine, report(), ORIGIN)["version"] == 1
        assert client.get(route + "/" + DAY).json()["report"] == report().model_dump(mode="json")
        assert client.post(route + "/import", headers=HEAD, json=payload).json()["status"] == "duplicate"
        payload["market_summary"]["conclusion"] = "different"
        conflict = client.post(route + "/preview", headers=HEAD, json=payload).json()
        assert not conflict["success"] and conflict["error_code"] == "base_version_mismatch"
        assert len(client.get("/api/v1/publish-logs").json()) == 3


def test_strict_marker_and_test_monitor_isolation(engine):
    with pytest.raises(ValueError):
        report(market_summary={"is_test": "true"})
    with pytest.raises(ValueError):
        report(is_test=False, market_summary={"is_test": True})
    assert "is_test" not in report().model_dump(mode="json")
    publish(engine, report(is_test=True), ORIGIN, source="mcp")
    publish(engine, report(is_test=True, market_summary={"conclusion": "another"}), ORIGIN, source="mcp")
    monitor = build(engine)
    monitor.tick(NOW)
    assert states(monitor) == {"report_missing": "active"}
    assert monitor.status(NOW)["latest_report_date"] is None


def test_period_compatibility_and_immutable_payload(engine):
    payload = fixture_payload()
    quality = publish(engine, DailyReport.model_validate(payload), ORIGIN)["quality"]
    assert quality["warnings"] == [] and quality["statistics"]["turnover"]
    summary = period(engine)
    assert summary["sectors"]["items"][0]["series_id"] == "ths:881155.TI"
    assert summary["funds"]["turnover_cny"]["period_sum_cny"] == "123.45"
    with engine.connect() as conn:
        assert exact_report(conn, DAY)[0] == payload


def test_partial_data_and_conflicts_are_not_silently_combined(engine):
    payload = fixture_payload()
    payload["sector_rankings"] *= 2
    payload["market_funds"]["turnover_cny"] = "345.00"
    payload["stock_daily"].append({**payload["stock_daily"][0], "close": 21})
    quality = publish(engine, DailyReport.model_validate(payload), ORIGIN)["quality"]
    assert set(quality["warnings"]) == {"sector_rankings.duplicate_id", "market_funds.invalid_turnover",
                                        "closes.conflict"}
    assert not quality["statistics"]["turnover"] and quality["statistics"]["sector_rankings"]["usable"] == 0
    assert period(engine)["funds"]["turnover_cny"]["covered_days"] == 0
    payload["market_funds"] = {"amount_cny": 0}
    payload["data_quality"]["market_funds"]["status"] = "partial"
    result = publish(engine, DailyReport.model_validate(payload), ORIGIN, dry_run=True)
    assert {"market_funds.unverified", "market_funds.missing_scope"} <= set(result["quality"]["warnings"])


@pytest.mark.parametrize("formal", [None, 1, 2])
def test_legacy_0009_quarantine_and_confirmed_migration(tmp_path, formal):
    db = tmp_path / "v020.sqlite3"
    _run_alembic(db, "0009_chatgpt_oauth")
    marked = [n for n in (1, 2) if n != formal]
    target = max(marked)
    with sqlite3.connect(db) as c:
        c.execute("INSERT INTO trading_calendar VALUES (?,1)", (DAY,))
        c.execute("INSERT INTO reports VALUES (?, 'daily_market', 2)", (DAY,))
        for n in (1, 2):
            payload = fixture_payload(n != formal)
            if n == 1:
                payload["market_summary"]["conclusion"] = "initial"
            if n == target:
                raw = json.dumps(payload)
            c.execute("INSERT INTO report_versions VALUES (?,'daily_market',?,?,?,?,?)",
                      (DAY, n, canonical_hash(payload), NOW.isoformat(), NOW.isoformat(), json.dumps(payload)))
            c.execute("INSERT INTO stock_refs VALUES (?, 'daily_market', ?, 'stock_daily', 0, 'SZ','000001','sample')",
                      (DAY, n))
            c.execute("INSERT INTO publish_logs(saved_at,trade_date,status,version,source) VALUES (?,?, 'created',?,'mcp')",
                      (NOW.isoformat(), DAY, n))
    _run_alembic(db, "head")
    _run_alembic(db, "head")
    assert len(list(tmp_path.glob("*.pre-0010-*.bak"))) == 1
    engine = make_engine(db)
    def check_formal():
        with engine.connect() as conn:
            assert exact_report(conn, DAY)[1] == formal
            assert exact_report(conn, DAY, target) == (None, None)
            historical = select(logs.c.is_test).where(logs.c.status == "created").order_by(logs.c.id)
            assert conn.scalars(historical).all() == [int(n in marked) for n in (1, 2)]
        assert period(engine)["coverage"]["archived_days"] == int(formal is not None)
        observations = verify_observations(engine, DATE, DATE, DATE, "watch", now=NOW)
        assert [item["origin_version"] for item in observations["items"]] == ([formal] if formal else [])
    check_formal()
    assert publish(engine, report(), ORIGIN)["error_code"] == "test_migration_pending"
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as client:
        route = "/api/v1/test-migrations"
        assert client.get(route).status_code == 401
        login(client)
        plan = client.get(route).json()[0]
        assert plan["versions"] == marked
        assert client.post(route, json=plan).status_code == 403
        assert client.post(route, json={**plan, "confirmation": "0"*64}, headers=HEAD).status_code == 409
        assert client.post(route, json=plan, headers=HEAD).json()["moved"] == len(plan["versions"])
        assert client.post(route, json=plan, headers=HEAD).status_code == 409
        assert client.get(route).json() == []
        followup, = client.get("/api/v1/test-migration-followup").json()
        assert followup["trade_date"] == DAY and followup["latest"] == formal
        assert client.get("/api/v1/reports/"+DAY+f"?test=true&version={target}").json()["report"] == json.loads(raw)
        assert len(client.get("/api/v1/stocks?q=000001").json()) == int(formal is not None)
    check_formal()
    with engine.connect() as conn:
        assert conn.scalars(select(logs.c.error_code).where(logs.c.status == "rejected")).all() == [
            "test_migration_pending"]
    with sqlite3.connect(db) as c:
        assert check_database(c) == "0018_oauth_access_scope"
        assert c.execute("SELECT payload FROM report_versions WHERE report_type='daily_market_test' AND version=?", (target,)).fetchone()[0] == raw
    assert publish(engine, DailyReport.model_validate_json(raw), ORIGIN)["status"] == "duplicate"
    if not formal:
        assert publish(engine, report(), ORIGIN)["version"] == 1


def test_updated_and_rejected_receipts_describe_only_the_submission(engine):
    original = fixture_payload()
    original["data_quality"]["ai_analysis"]["note"] = "private-previous-note"
    assert publish(engine, DailyReport.model_validate(original), ORIGIN)["version"] == 1
    assert publish(engine, DailyReport.model_validate({**original, "is_test": False}), ORIGIN)["status"] == "duplicate"
    newer = fixture_payload()
    newer.update(base_version=1, generated_at=DAY+"T21:00:00+08:00")
    newer["sector_rankings"][0]["pct_change"] = -2.5
    for dry in [True, False]:
        result = publish(engine, DailyReport.model_validate(newer), ORIGIN, dry_run=dry)
        assert result["status"] == ("preview" if dry else "updated")
        assert result["quality"]["statistics"]["sector_rankings"]["usable"] == 1
        assert "private-previous-note" not in json.dumps(result)
    newer.update(base_version=2, generated_at=DAY+"T21:30:00+08:00")
    newer["data_quality"]["market_funds"]["status"] = "partial"
    result = publish(engine, DailyReport.model_validate(newer), ORIGIN)
    assert result["error_code"] == "verified_section_downgrade"
    assert result["quality"]["modules"]["market_funds"] == "partial"
