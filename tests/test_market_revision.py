"""Price and calendar updates invalidate all derived data without a new report."""
from test_archive import DAY, engine, report, publish, ORIGIN
from test_oauth import web, HEAD
from test_market_data import META, quote
from test_mcp_portfolio import bearer, rpc


def test_calendar_and_market_changes_invalidate_snapshots(web, engine):
    publish(engine, report(), ORIGIN)
    sync = bearer(engine, "market.sync")

    def state():
        return (web.get("/api/v1/runtime?details=true").json()["market_revision"],
                web.get("/api/v1/report-recheck/index").json()["snapshot"])

    first = state()
    assert first[0] == "initial"
    batch = dict(**META, prices=[quote()])
    assert rpc(web, sync, "sync_market_data", **batch)["status"] == "preview"
    assert state() == first
    assert rpc(web, sync, "sync_market_data", **batch, dry_run=False)["status"] == "saved"
    second = state()
    assert all(a != b for a, b in zip(first, second))
    assert web.get("/api/v1/report-recheck", params={"snapshot": first[1]}).status_code == 409
    assert rpc(web, sync, "sync_market_data", **batch, dry_run=False)["status"] == "duplicate"
    assert state() == second
    assert web.post("/api/v1/calendar", headers=HEAD, json=[dict(trade_date=DAY, is_open=False)]).is_success
    third = state()
    assert all(a != b for a, b in zip(second, third))
    assert "calendar.calendar_closed" in web.get("/api/v1/reports/" + DAY).json()["quality"]["warnings"]
    assert web.post("/api/v1/calendar", headers=HEAD, json=[dict(trade_date=DAY, is_open=False)]).is_success
    assert state() == third
