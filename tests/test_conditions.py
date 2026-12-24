import pytest
from test_observations import db, observation, daily, save, pick, D1, D2, D3, D4
from test_archive import engine
from test_mcp_portfolio import bearer, rpc
from test_oauth import web

RULE = {"field":"close", "op":"gte", "price":"11.50", "within_days":2, "cancel_price":"9"}


def conditional(**changes):
    return observation(verification_mode="conditional",condition={**RULE, **changes})


def test_condition_uses_first_real_trigger_and_separate_stats(db):
    save(db,daily(D1,"10",watch=[conditional(), observation(direction="bearish")]))
    save(db,daily(D2,"11"))
    save(db,daily(D3,"12"))
    save(db,daily(D4,"15"))
    out=pick(db,limit=1)
    check=out["items"][0]["condition_check"]
    assert check["event_date"]==D3.isoformat() and check["event_version"]==1
    assert check["results"]["1"]["return_pct"]=="25.0000"
    assert out["condition_counts"]=={"triggered":1}
    assert out["summary"]["1"]["opposite"]==1 and out["summary"]["1"]["not_scored"]==1
    assert out["performance"][0]["mode"]=="conditional"
    assert out["performance"][0]["hit_rate_pct"]=="100.00"
    assert out["performance"]==pick(db,offset=1)["performance"]


@pytest.mark.parametrize(("price","expected"), [(None,"price_missing"),("8","cancelled"),("11","expired")])
def test_missing_price_never_skipped_or_misclassified(db,price,expected):
    save(db,daily(D1,"10",watch=[conditional()]))
    save(db,daily(D2,price))
    save(db,daily(D3,"11" if price=="11" else "13"))
    assert pick(db,as_of=D1)["condition_counts"]=={"waiting":1}
    assert pick(db)["condition_counts"]=={expected:1}
    assert not pick(db)["performance"]


def test_late_or_malformed_rule_never_scored(db):
    save(db,daily(D1,"10",watch=[conditional(), conditional(within_days=True),
        conditional(op="gte",cancel_price=12),conditional(field="high")]), timely=False)
    assert pick(db)["condition_counts"]=={"not_prospective":1, "unsupported":3}
    assert not pick(db)["performance"]


def test_aggregate_only_requires_research_scope(web,engine):
    key=bearer(engine,"research.read")
    out=rpc(web,key,"get_research_performance")
    assert out["success"] and "items" not in out and out["performance"]==[]
    assert not rpc(web,bearer(engine,"reports.read"),"get_research_performance")["success"]


@pytest.mark.parametrize("last,status", [("8","cancelled"), ("11","expired")])
def test_ended_rules_do_not_request_unrelated_future_prices(db, last, status):
    from backend.observations import verify_observations
    from test_observations import NOW
    save(db, daily(D1, "10", watch=[conditional()]))
    save(db, daily(D2, "11"))
    save(db, daily(D3, last))
    assert pick(db)["condition_counts"] == {status:1}
    pending = verify_observations(db, D1, D1, D4, "watch", now=NOW, pending_only=True)
    assert not pending["items"] and pending["total"] == 0


def test_missing_calendar_can_be_repaired_before_trigger(engine, web):
    from backend.market_data import ingest, MarketBatch
    from test_market_data import META, quote
    from test_archive import DAY
    from datetime import date
    key = bearer(engine, "market.read", "research.read")
    q = dict(start_date=DAY, end_date=DAY, as_of="2026-01-12")
    empty = rpc(web, key, "get_market_data_gaps", **q)
    assert empty["unknown_dates"] == [] and empty["missing_quotes"] == []
    save(engine, daily(date.fromisoformat(DAY), "10", watch=[conditional()]))
    gaps = rpc(web, key, "get_market_data_gaps", **q)
    assert gaps["unknown_dates"] == ["2026-01-06"]
    pending = rpc(web, key, "get_pending_observations", **q)
    assert pending["condition_counts"] == {"calendar_missing":1}
    ingest(engine, MarketBatch(**META, calendar=dict(start_date=DAY, end_date="2026-01-07",
        coverage="complete", open_dates=[DAY, "2026-01-06", "2026-01-07"]),
        prices=[quote("2026-01-06")], dry_run=False), "web")
    pending = rpc(web, key, "get_pending_observations", **q)
    check = pending["items"][0]["condition_check"]
    assert check["event_source"] == "supplement" and check["status"] == "triggered"
    gaps = rpc(web, key, "get_market_data_gaps", **q)
    assert gaps["unknown_dates"] == ["2026-01-08"]
    assert gaps["missing_quotes"] == [dict(trade_date="2026-01-07",market="SZ",code="000001")]
    save(engine, daily(date(2026,1,6), "14"))
    gaps = rpc(web, key, "get_market_data_gaps", **q)
    assert gaps["conflicting_quotes"] == [dict(trade_date="2026-01-06",market="SZ",code="000001")]
    assert gaps["missing_quotes"] == [] and gaps["unknown_dates"] == []
