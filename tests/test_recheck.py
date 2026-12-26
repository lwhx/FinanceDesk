"""Read-only rechecks use the same snapshot and quality rules as live report detail."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from backend.archive import publish
from backend.db import calendar, legacy_tests, logs, notification_batches, reports, stock_refs, versions
from backend.main import create_app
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

    def observe(payload):
        calls.append(payload["report_type"])
        return original(payload)

    monkeypatch.setattr(recheck, "assess", observe)
    data = client.get(URL + "?limit=1&offset=1").json()
    assert data["more"] and calls == ["intraday"]
    quality = data["items"][0]["quality"]
    assert quality["statistics"]["sector_rankings"] == {"usable": 1, "total": 1}
    assert quality["rows"]["sector_rankings"]["alias_count"] == 1
    current = client.get("/api/v1/reports/" + DAY + "?report_type=intraday").json()
    assert current["report"]["sector_rankings"] == [sector]
