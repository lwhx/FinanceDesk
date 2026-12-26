"""Read-only rechecks use the same snapshot and quality rules as live report detail."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from backend.archive import publish
from backend.db import calendar, legacy_tests, logs, notification_batches, reports, stock_refs, versions
from backend.main import create_app
from backend.report_quality import mcp_exclusions
from backend.report_spaces import SESSIONS
from backend.schemas import DailyReport
from backend.security import password_hash
from test_archive import DAY, ORIGIN, TOKEN, engine, report
from test_reliable_reports import fixture_payload, login

URL = "/api/v1/report-recheck"


@pytest.fixture
def client(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as web:
        yield web


def snapshot(engine):
    with engine.connect() as conn:
        return [conn.execute(select(table)).all()
                for table in (reports, versions, stock_refs, logs, notification_batches)]


def test_recheck_requires_session_and_bounded_page(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers={"Authorization": "Bearer " + TOKEN}).status_code == 401
    login(client)
    for query in ("start_date=2026-01-10&end_date=2026-01-01", "report_type=daily_market_test",
                  "offset=-1", "limit=0", "limit=21"):
        assert client.get(URL + "?" + query).status_code == 422
    response = client.get(URL)
    assert response.json() == {"items": [], "more": False}
    assert response.headers["cache-control"] == "no-store"


def test_recheck_only_latest_formal_versions_and_no_writes(client, engine):
    login(client)
    for session in SESSIONS:
        for test in (False, True):
            payload = fixture_payload(test)
            payload["report_type"] = session
            assert publish(engine, DailyReport.model_validate(payload), ORIGIN)["version"] == 1
    updated = fixture_payload()
    updated.update(base_version=1, generated_at=DAY + "T21:00:00+08:00")
    updated["sector_rankings"] *= 2
    assert publish(engine, DailyReport.model_validate(updated), ORIGIN)["version"] == 2
    before = snapshot(engine)
    response = client.get(URL, params={"limit": 2, "start_date": DAY, "end_date": DAY})
    assert "private" not in response.text and "payload" not in response.text
    first = response.json()
    assert first["more"] and [row["report_type"] for row in first["items"]] == ["post_market", "intraday"]
    latest = first["items"][0]
    assert latest["version"] == 2
    assert latest["quality"] == client.get("/api/v1/reports/" + DAY).json()["quality"]
    assert "sector_rankings.duplicate_id" in latest["quality"]["warnings"]
    second = client.get(URL, params={"limit": 2, "offset": 2}).json()
    assert not second["more"] and len(second["items"]) == 1
    assert second["items"][0]["report_type"] == "pre_market"
    assert client.get(URL + "?report_type=daily_market").json()["items"] == [latest]
    assert client.get(URL + "?report_type=intraday").json()["items"] == [first["items"][1]]
    assert snapshot(engine) == before


def test_recheck_dates_and_legacy_quarantine(client, engine):
    login(client)
    older = "2026-01-02"
    with engine.begin() as conn:
        conn.execute(insert(calendar).values(trade_date=older, is_open=1))
    assert publish(engine, report(trade_date=older), ORIGIN)["version"] == 1
    assert publish(engine, report(), ORIGIN)["version"] == 1
    revised = report(base_version=1, generated_at=DAY + "T21:00:00+08:00",
                     market_summary={"conclusion": "quarantined"})
    assert publish(engine, revised, ORIGIN)["version"] == 2
    with engine.begin() as conn:
        conn.execute(insert(legacy_tests).values(trade_date=DAY, version=2))
    found = client.get(URL).json()["items"]
    assert [(v["trade_date"], v["version"]) for v in found] == [(DAY, 1), (older, 1)]
    assert client.get(URL + "?end_date=" + older).json()["items"] == [found[1]]
    assert client.get(URL + "?start_date=" + DAY).json()["items"] == [found[0]]


def test_recheck_unreadable_version_isolated_and_never_echoed(client, engine):
    login(client)
    assert publish(engine, report(), ORIGIN)["success"]
    assert publish(engine, report(report_type="intraday"), ORIGIN)["success"]
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.report_type == "intraday").values(payload="private bad JSON"))
    response = client.get(URL)
    assert "private" not in response.text
    valid, invalid = response.json()["items"]
    assert valid["quality"] and valid["error"] is None
    assert invalid["quality"] is None and invalid["error"] == "report_unreadable"


def test_recheck_aliases_on_requested_page_only(client, engine, monkeypatch):
    from backend.routers import recheck
    login(client)
    body = fixture_payload()
    sector = body["sector_rankings"][0]
    sector["change_pct"] = sector.pop("pct_change")
    for session in SESSIONS:
        body["report_type"] = session
        assert publish(engine, DailyReport.model_validate(body), ORIGIN)["success"]
    calls = []
    original = recheck.assess

    def observe(payload, conn, *, saved_at):
        assert saved_at
        calls.append(payload["report_type"])
        return original(payload, conn, saved_at=saved_at)

    monkeypatch.setattr(recheck, "assess", observe)
    data = client.get(URL + "?limit=1&offset=1").json()
    assert data["more"] and calls == ["intraday"]
    quality = data["items"][0]["quality"]
    assert quality["statistics"]["sector_rankings"] == {"usable": 1, "total": 1}
    assert quality["rows"]["sector_rankings"]["alias_count"] == 1
    current = client.get("/api/v1/reports/" + DAY + "?report_type=intraday").json()
    assert current["report"]["sector_rankings"] == [sector]


def test_legacy_alias_conflicts_match_preview_recheck_and_period_without_rewriting(client, engine):
    login(client)
    body = fixture_payload()
    body["data_quality"]["market_sentiment"] = {"status": "verified", "source_ids": ["example"], "note": ""}
    body["market_sentiment"] = {"up_count": 7, "advance_count": 8, "decline_count": 9,
                                "down_count": True, "limit_down_count": 0}
    body["market_funds"].update(market_scope="沪深两市", amount_cny_unit="private-unit")
    report = DailyReport.model_validate(body)
    preview = publish(engine, report, ORIGIN, dry_run=True)["quality"]
    assert set(preview["warnings"]) == {"market_sentiment.count_conflict", "market_sentiment.invalid_count",
                                        "market_funds.invalid_amount_unit"}
    assert {item["field"] for item in preview["exclusions"]} == {
        "advance_count / up_count", "down_count", "amount_cny_unit"}
    assert publish(engine, report, ORIGIN)["quality"] == preview
    before = snapshot(engine)
    recheck = client.get(URL)
    assert "private-unit" not in recheck.text
    assert recheck.json()["items"][0]["quality"] == preview
    current = client.get("/api/v1/reports/" + DAY).json()
    assert current["quality"] == preview and current["report"] == body
    summary = client.get("/api/v1/period-reports", params={"kind": "week", "anchor": DAY}).json()
    assert summary["daily"][0]["sentiment"] == {
        "advance_count": None, "decline_count": None, "limit_up_count": None, "limit_down_count": 0}
    assert summary["funds"]["turnover_cny"]["covered_days"] == 0
    assert snapshot(engine) == before


def test_repair_hints_localize_missing_inputs_without_exposing_records_or_rewriting(client, engine):
    login(client)
    body = fixture_payload()
    body["market_sentiment"] = {"up_count": 12, "trade_date": "2026-01-02",
                                "verification_status": "partial", "source_ids": ["private-source"]}
    body["data_quality"]["market_sentiment"] = {"status": "verified", "source_ids": ["example"]}
    body["sector_rankings"] = [{"series_id": f"series:{i}"} for i in range(24)]
    body["sector_rankings"].extend([{"series_id": "bad", "pct_change": "private-price"},
                                    {"series_id": "zero", "pct_change": 0}, {"pct_change": 1}])
    body["market_funds"] = {"net_inflow_cny": 0}
    body["stock_daily"][0].pop("price_basis")
    model = DailyReport.model_validate(body)
    before = snapshot(engine)
    preview = publish(engine, model, ORIGIN, dry_run=True)["quality"]
    assert snapshot(engine) == before
    assert publish(engine, model, ORIGIN)["quality"] == preview
    saved = snapshot(engine)
    response = client.get(URL)
    assert "private" not in response.text and response.json()["items"][0]["quality"] == preview
    fields = {(e["section"], e["reason"]): e for e in preview["exclusions"]}
    for item in fields.values():
        assert item["hint"] and item["missing_count"] == len(item["missing_indices"])
    for reason, field in (("unverified", "verification_status"), ("unverified_source", "source_ids"),
                          ("wrong_day", "trade_date")):
        item = fields["market_sentiment", reason]
        assert item["indices"] == [0] and item["field"] == field and not item["missing_indices"]
    prices = fields["sector_rankings", "invalid_value"]
    assert prices["indices"] == list(range(25)) and prices["missing_indices"] == list(range(24))
    assert fields["sector_rankings", "missing_id"]["missing_indices"] == [26]
    for reason in ("invalid_turnover", "missing_scope", "missing_method"):
        assert fields["market_funds", reason]["missing_indices"] == [0]
    assert fields["stock_daily", "invalid_basis"]["missing_indices"] == [0]
    limited = mcp_exclusions(preview, with_prices=False)
    assert not any(e["section"] == "stock_daily" for e in limited)
    group = next(e for e in limited if e["reason"] == "invalid_value")
    assert group["count"] == 25 and group["missing_count"] == 24
    assert group["indices"] == group["missing_indices"] == list(range(20))
    assert snapshot(engine) == saved


INDEX = URL + "/index"


def test_index_bounded_same_as_history_no_payload_or_test(client, engine, monkeypatch):
    from backend.routers import recheck
    assert client.get(INDEX).status_code == 401
    login(client)
    for query in ("start_date=2026-01-10&end_date=2026-01-01", "report_type=post_market_test",
                  "offset=-1", "limit=0", "limit=51"):
        assert client.get(INDEX + "?" + query).status_code == 422
    assert client.get(URL + "?snapshot=wrong").status_code == 422
    for session in SESSIONS:
        assert publish(engine, report(report_type=session), ORIGIN)["success"]
        assert publish(engine, report(report_type=session, is_test=True), ORIGIN)["success"]
    before = snapshot(engine)
    monkeypatch.setattr(recheck, "assess", lambda *_: pytest.fail("index parsed report content"))
    one = client.get(INDEX, params={"limit": 2})
    assert one.headers["cache-control"] == "no-store"
    first = one.json()
    last = client.get(INDEX, params={"limit": 2, "offset": 2}).json()
    assert first["snapshot"] == last["snapshot"] and first["total"] == last["total"] == 3
    assert len(first["items"]) == 2 and len(last["items"]) == 1
    expected = client.get("/api/v1/reports?report_type=all").json()
    assert first["items"] + last["items"] == [
        dict(trade_date=r["trade_date"], report_type=r["report_type"], version=r["latest_version"])
        for r in expected]
    assert client.get(INDEX + "?report_type=daily_market").json()["items"] == first["items"][:1]
    assert snapshot(engine) == before


def test_pinned_batch_tracks_revisions_and_reports_only_eligible_gaps(client, engine):
    login(client)
    body = report().model_dump(mode="json")
    body["data_quality"]["ai_analysis"] = {"status": "not_applicable"}
    assert publish(engine, DailyReport.model_validate(body), ORIGIN)["success"]
    assert publish(engine, report(report_type="intraday"), ORIGIN)["success"]
    index = client.get(INDEX).json()
    opts = {"snapshot": index["snapshot"], "summary": True, "limit": 1}
    before = snapshot(engine)
    first = client.get(URL, params=opts).json()
    assert first["more"]
    q = first["items"][0]["quality"]
    assert "ai_analysis" not in q["empty_modules"] and "market_summary" not in q["empty_modules"]
    assert "sector_rankings" in q["empty_modules"]
    assert not ({"rows", "preflight", "exclusions"} & q.keys())
    assert snapshot(engine) == before
    assert publish(engine, report(report_type="pre_market", is_test=True), ORIGIN)["success"]
    assert not client.get(URL, params={**opts, "offset": 1}).json()["more"]
    assert publish(engine, report(base_version=1, market_summary={"conclusion": "correction"},
                                  generated_at=DAY + "T22:00:00+08:00"), ORIGIN)["success"]
    stale = client.get(URL, params={**opts, "offset": 1})
    assert stale.status_code == 409 and stale.json()["detail"] == "archive_changed"
    newer = client.get(INDEX).json()
    assert newer["total"] == index["total"] and newer["snapshot"] != index["snapshot"]
    assert client.get(URL, params={"snapshot": newer["snapshot"]}).json()["items"][0]["version"] == 2


def test_batch_cannot_mix_pages_on_new_archive_or_quarantine(client, engine):
    login(client)
    assert publish(engine, report(), ORIGIN)["success"]
    old = client.get(INDEX).json()["snapshot"]
    assert publish(engine, report(report_type="intraday"), ORIGIN)["success"]
    assert client.get(URL, params={"snapshot": old}).status_code == 409
    new = client.get(INDEX).json()["snapshot"]
    with engine.begin() as conn:
        conn.execute(insert(legacy_tests).values(trade_date=DAY, version=1))
    assert client.get(URL, params={"snapshot": new}).status_code == 409
    assert client.get(INDEX).json()["total"] == 1
