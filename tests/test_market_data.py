from datetime import date
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from backend.db import calendar, market_daily, versions
from backend.market_data import MarketBatch, ingest
from backend.portfolio import LedgerError
from test_archive import DAY, engine
from test_mcp_portfolio import rpc, bearer
from test_oauth import web, HEAD
from test_observations import db, save, daily, observation, pick, D1, D2

META = dict(status="verified", acquired_at="2026-01-31T15:30:00+08:00", provider="fixture", tool="daily")
CAL = dict(start_date="2026-01-04",end_date="2026-01-06",coverage="complete",open_dates=[DAY,"2026-01-06"])


def quote(day=DAY, **changes):
    return {**dict(trade_date=day, market="SZ", code="000001", close="12", price_basis="unadjusted"), **changes}


def test_mcp_calendar_preserves_manual_and_prices_idempotent(web, engine):
    read = bearer(engine, "market.read")
    write = bearer(engine, "market.sync")
    payload = dict(**META, calendar=CAL, prices=[quote()])
    assert rpc(web, read, "sync_market_data", **payload)["error_code"] == "insufficient_scope"
    assert not rpc(web, write, "get_price_history", market="SZ", code="000001")["success"]
    assert rpc(web, write, "sync_market_data", **payload)["calendar_added"] == 2
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(calendar)) == 1
    for expected in ("saved","duplicate"):
        assert rpc(web, write, "sync_market_data", **payload, dry_run=False)["status"] == expected
    assert web.post("/api/v1/calendar", headers=HEAD, json=[dict(trade_date="2026-01-06", is_open=False)]).is_success
    out = rpc(web, write, "sync_market_data", **payload, dry_run=False)
    assert out["calendar_conflicts"] == ["2026-01-06"]
    assert web.get("/api/v1/market/status").json()["calendar"]["count"] == 1
    old = rpc(web, read, "get_price_history", market="SZ", code="000001")["items"]
    assert old[0]["close"] == "12.0000" and "actor" not in old[0]
    body = dict(**META, prices=[quote(open="11", high="13", low="10", volume=123)], dry_run=False)
    assert web.post("/api/v1/market/sync", json=body).status_code == 403
    assert web.post("/api/v1/market/sync", headers=HEAD, json=body).json()["prices_enriched"] == 1
    assert web.get("/api/v1/market/history?market=SZ&code=000001").json()["items"][0]["high"] == "13.0000"
    web.cookies.clear()
    assert web.get("/api/v1/market/status").status_code == 401


@pytest.mark.parametrize("change", [
    {"calendar":dict(CAL, coverage="partial")}, {"calendar":dict(CAL, open_dates=[])},
    {"prices":[quote(),quote()]}, {"prices":[quote(high="15")]}, {"prices":[quote(price_basis="adjusted")]},
    {"prices":[quote(close="-1")]}, {"prices":[quote(open="10",low="11",high="14")]},
    {"prices":[quote()], "status":"pending"}, {"prices":[quote()], "acquired_at":DAY+"T14:59:59+08:00"},
])
def test_invalid_batch(change):
    with pytest.raises(ValidationError):
        MarketBatch.model_validate({**META,**change})


def test_atomic_batch_rollback(engine):
    with pytest.raises(LedgerError,match="market_closed"):
        ingest(engine,MarketBatch(**META,calendar=CAL,prices=[quote(),quote("2026-01-04")],dry_run=False),"web")
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(calendar))==1
        assert not conn.scalar(select(func.count()).select_from(market_daily))


def test_supplemented_prices_never_rewrite_archives(db):
    save(db,daily(D1,"10",watch=[observation()]))
    assert pick(db)["items"][0]["results"]["1"]["status"]=="target_price_missing"
    ingest(db,MarketBatch(**META,prices=[quote(D2)],dry_run=False),"web")
    first=pick(db)["items"][0]["results"]["1"]
    assert first["target_source"]=="supplement" and first["return_pct"]=="20.0000"
    with db.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(versions))==1
    with pytest.raises(LedgerError,match="price_conflict"):
        ingest(db,MarketBatch(**META,prices=[quote(D2,close="14")],dry_run=False),"web")
    save(db,daily(D2,"13"))
    assert pick(db)["items"][0]["results"]["1"]["status"]=="target_price_conflict"


def test_missing_prices_follow_first_formal_observations(web, engine):
    token=bearer(engine,"research.read","market.read")
    q=dict(as_of="2026-01-06",start_date=DAY,end_date=DAY)
    ingest(engine,MarketBatch(**META,calendar=CAL,dry_run=False),"web")
    save(engine,daily(date.fromisoformat(DAY),"10",watch=[observation()]))
    out=rpc(web,token,"get_market_data_gaps",**q)
    assert out["missing_quotes"]==[dict(trade_date="2026-01-06",market="SZ",code="000001")]
    ingest(engine,MarketBatch(**META,prices=[quote("2026-01-06")],dry_run=False),"web")
    assert not rpc(web,token,"get_market_data_gaps",**q)["missing_quotes"]


def test_large_batch_has_bounded_queries_and_atomic_enrichment(engine):
    from sqlalchemy import event

    statements = []
    def track(conn, cursor, sql, params, context, many):
        statements.append(sql.split()[0])

    event.listen(engine, "before_cursor_execute", track)
    try:
        quotes = [quote(code=f"{n:06d}") for n in range(2000)]
        batch = MarketBatch(**META, prices=quotes, dry_run=False)
        assert ingest(engine, batch, "web")["prices_added"] == 2000
        assert statements.count("SELECT") <= 10
        statements.clear()
        assert ingest(engine, batch, "web")["prices_unchanged"] == 2000
        assert statements.count("SELECT") <= 10

        updates = [{**row, "volume": i} for i, row in enumerate(quotes)]
        updates[0].update(open="10", high="14", low="9")
        updates[-1]["close"] = "13"
        with pytest.raises(LedgerError, match="price_conflict"):
            ingest(engine, MarketBatch(**META, prices=updates, dry_run=False), "web")
        with engine.connect() as conn:
            assert conn.scalar(select(func.count(market_daily.c.volume))) == 0
        updates[-1]["close"] = "12"
        statements.clear()
        result = ingest(engine, MarketBatch(**META, prices=updates, dry_run=False), "web")
        assert result["prices_enriched"] == 2000 and statements.count("UPDATE") == 1
        with engine.connect() as conn:
            assert conn.scalar(select(func.count(market_daily.c.volume))) == 2000
            assert conn.execute(select(market_daily.c.high, market_daily.c.volume).where(
                market_daily.c.code == "000000")).one() == ("14.0000", 0)
        assert ingest(engine, batch, "web")["status"] == "duplicate"
    finally:
        event.remove(engine, "before_cursor_execute", track)


def test_manual_calendar_spans_sql_parameter_batches(web, engine):
    from datetime import timedelta
    origin = date.fromisoformat(DAY)
    ingest(engine, MarketBatch(**META, calendar=CAL, dry_run=False), "web")
    manual = [dict(trade_date=(origin+timedelta(days=i)).isoformat(), is_open=False)
              for i in range(2000)]
    response = web.post("/api/v1/calendar", headers=HEAD, json=manual)
    assert response.json() == {"success": True, "count": 2000}
    assert web.get("/api/v1/market/status").json()["calendar"]["count"] == 1
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(calendar)) == 2001
        assert conn.scalar(select(func.sum(calendar.c.is_open))) == 0
