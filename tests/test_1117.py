"""Release flow with authenticated test clients and isolated SQLite archives."""
import pytest
from sqlalchemy import select

from backend import local_drill
from backend.archive import publish
from backend.db import calendar_sources
from test_archive import DAY, ORIGIN, engine, report
from test_mcp_portfolio import bearer, rpc
from test_oauth import web, HEAD, PW
from test_report_repairs import counts, PATH
from test_row_targets import example
from test_114_diagnostics import mixed_day
from test_117_market import post


@pytest.mark.parametrize("patch", [
    dict(tool="get_fund_market_snapshot"), dict(tool="get_fund_nav"),
    dict(security_type="fund"), dict(symbols=["SH588710"]), dict(price_basis="adjusted"),
    dict(data_date="2026-01-04"),
])
def test_mismatched_quotes_rejected_at_preview_and_repair(web, engine, patch):
    args = example()
    data = args["report"]
    data["is_test"] = False
    data["data_sources"].append({**data["data_sources"][0], "id": "bad", **patch})
    data["data_quality"]["stock_daily"]["source_ids"].append("bad")
    row = data["stock_daily"][0]
    row["source_ids"] = ["bad"]
    token = bearer(engine, "reports.write")
    before = counts(engine)
    result = rpc(web, token, "publish_daily_report", **args)
    assert not result["success"]
    assert any(x["first_row"] == 1 and x["section"] == "stock_daily"
               for x in result["quality"]["preflight"]["row_checks"])
    assert counts(engine) == before
    del row["source_ids"]
    assert post(engine, data)["success"]
    request = dict(trade_date=DAY, report_type="post_market", version=1,
                   section="stock_daily", rows=[1], reviewed=True)
    before = counts(engine)
    for source, status in [("bad", 422), ("demo", 200)]:
        result = web.post(PATH+"evidence", json={**request, "source_ids": [source]}, headers=HEAD)
        assert result.status_code == status, result.text[:200]
    assert counts(engine) == before


def test_pending_slot_cannot_bypass_quarantine(web, engine):
    mixed_day(engine)
    before = counts(engine)
    for days in (7, 14, 30):
        rows = web.get(f"/api/v1/publications?days={days}&end_date={DAY}").json()["rows"]
        assert len(rows) == 3*days
        assert [r["report_type"] for r in rows if r["migration_pending"]] == ["post_market"]
    assert publish(engine, report(), ORIGIN, backfill=True)["error_code"] == "test_migration_pending"
    assert counts(engine) == (before[0], before[1]+1, before[2])  # rejection log only


def test_evidence_only_requires_matching_dates_and_fresh_preview(web, engine):
    path = "/api/v1/market/calendar/evidence"
    data = dict(provider="exchange", tool="notice", status="verified", acquired_at=DAY+"T16:00:00+08:00",
                sessions=[dict(trade_date=DAY, is_open=True)])
    def send(**kwargs):
        return web.post(path, headers=HEAD, json={**data, **kwargs})
    assert web.post(path, json=data).status_code == 403
    assert send(provider="未知").status_code == 422
    for day in (DAY, "2026-01-02"):
        assert send(sessions=[dict(trade_date=day, is_open=False)]).json()["calendar_conflicts"] == [day]
    plan = send().json()
    assert plan["sources_added"] == 1 and plan["calendar_added"] == 0
    save = dict(dry_run=False, confirmation=plan["confirmation"])
    assert send(provider="changed", **save).status_code == 409
    assert send(**save).status_code == 200
    assert send(**save).status_code == 409
    assert send().json()["sources_added"] == 0
    with engine.connect() as conn:
        assert conn.scalar(select(calendar_sources.c.provider)) == "exchange"


def test_drill_is_opt_in_admin_only_and_claimed_once(web, engine, monkeypatch):
    calls = []
    def simulate(db):
        calls.append(db)
        return dict(verified=True, snapshot="demo")
    monkeypatch.setattr(local_drill, "rehearse", simulate)
    local_drill.run_due(engine)
    assert not calls
    path = "/api/v1/backups/drill-policy"
    data = dict(mode="both", interval=7, expected=None, current_password=PW)
    assert web.put(path, json=data).status_code == 403
    assert web.put(path, headers=HEAD, json={**data, "interval": 2}).status_code == 422
    assert web.put(path, headers=HEAD, json={**data, "current_password": "bad"}).status_code == 403
    assert web.put(path, headers=HEAD, json=data).json()["mode"] == "both"
    assert web.put(path, headers=HEAD, json=data).status_code == 409
    for _ in range(2):
        local_drill.run_due(engine)
    assert len(calls) == 1
