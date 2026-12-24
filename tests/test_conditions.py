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
