from datetime import date, datetime, timedelta
import pytest
from sqlalchemy import insert, update
from fastapi.testclient import TestClient
from backend.db import make_engine, metadata, calendar, versions
from backend.schemas import DailyReport, SH
from backend.archive import publish
from backend.observations import verify_observations
from backend.main import create_app
from backend.security import password_hash
from backend.portfolio import LedgerError
from test_archive import report, ORIGIN, HEAD, TOKEN

D1=date(2026,1,9)  # Friday
D2=date(2026,1,12)
D3=date(2026,1,13)
D4=date(2026,1,14)
NOW=datetime(2026,2,28,16,0,tzinfo=SH)
SYMBOL=dict(market="SZ",code="000001",name="fixture")

@pytest.fixture
def db(tmp_path):
    e=make_engine(tmp_path/"observations.db")
    metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(calendar),[dict(trade_date=(D1+timedelta(days=i)).isoformat(),
            is_open=int((D1+timedelta(days=i)).weekday()<5)) for i in range(60)])
    yield e
    e.dispose()

def daily(day, price, watch=(), research=(), extra_price=None, basis="unadjusted",
          base_version=None, hour=20, source_status="verified"):
    data=report().model_dump(mode="json")
    ds=day.isoformat()
    data.update(trade_date=ds,generated_at=ds+f"T{hour:02d}:30:00+08:00",base_version=base_version)
    data["data_sources"][0].update(data_date=ds,acquired_at=ds+"T16:00:00+08:00")
    data["stock_daily"]=[] if price is None else [dict(**SYMBOL,close=price,price_basis=basis)]
    data["data_quality"]["stock_daily"]={"status":source_status,"source_ids":["example"]}
    data["tomorrow_watchlist"]=list(watch)
    data["stock_research"]=list(research)
    for section, rows in (("tomorrow_watchlist",watch),("stock_research",research)):
        data["data_quality"][section]={"status":"unverified" if rows else "pending"}
    if extra_price is not None:
        data["portfolio_snapshot"]=[dict(**SYMBOL,close=extra_price,price_basis="unadjusted")]
        data["data_quality"]["portfolio_snapshot"]={"status":"verified","source_ids":["example"]}
    return DailyReport.model_validate(data)

def save(db, value, timely=True):
    result=publish(db,value,ORIGIN)
    assert result["success"],result
    if timely:
        with db.begin() as c:
            c.execute(update(versions).where(versions.c.trade_date==value.trade_date.isoformat(),
                versions.c.version==result["version"]).values(
                    saved_at=value.generated_at.isoformat()))
    return result

def pick(db, start=D1,end=D1,as_of=D4,kind="watch",**kwargs):
    return verify_observations(db,start,end,as_of,kind,now=NOW,**kwargs)

def observation(**kw):
    return dict(dict(**SYMBOL,type="stock",direction="bullish",verification_mode="unconditional",reason="original"),**kw)

def test_horizons_calendar_and_original_version(db):
    save(db,daily(D1,"10",watch=[observation()]))
    save(db,daily(D1,"10",watch=[observation(direction="bearish",reason="later edit")],
        base_version=1,hour=21))
    save(db,daily(D2,"11"))
    save(db,daily(D4,"9"))
    out=pick(db)
    assert out["total"]==1
    row=out["items"][0]
    assert row["origin_version"]==1 and row["reason"]=="original" and row["direction"]=="bullish"
    assert row["timing"]=="on_time"
    assert row["base_price_version"]==2
    assert row["results"]["1"]["target_date"]==D2.isoformat()
    assert row["results"]["1"]["return_pct"]=="10.0000"
    assert row["results"]["1"]["direction_result"]=="match"
    assert row["results"]["3"]["target_date"]==D4.isoformat()
    assert row["results"]["3"]["return_pct"]=="-10.0000"
    assert row["results"]["3"]["direction_result"]=="opposite"
    assert row["results"]["5"]["status"]=="not_due"
    assert out["summary"]["1"]["hit_rate_pct"]=="100.00"
    assert out["summary"]["3"]["hit_rate_pct"]=="0.00"

def test_missing_calendar_not_weekday_guess(db):
    from sqlalchemy import delete
    save(db,daily(D1,"10",watch=[observation()]))
    save(db,daily(D2,"11"))
    with db.begin() as c:
        c.execute(delete(calendar).where(calendar.c.trade_date=="2026-01-10"))
    out=pick(db)["items"][0]
    assert out["timing"]=="calendar_unknown"
    assert out["results"]["1"]["status"]=="calendar_missing"
    assert out["results"]["1"]["target_date"] is None

def test_missing_conflicting_or_wrong_basis_price(db):
    save(db,daily(D1,"10",watch=[observation()]))
    save(db,daily(D3,"12"))
    row=pick(db)["items"][0]
    assert row["results"]["1"]["status"]=="target_price_missing"
    save(db,daily(D2,"11",extra_price="10.8"))
    row=pick(db)["items"][0]
    assert row["results"]["1"]["status"]=="target_price_conflict"
    assert row["results"]["1"]["return_pct"] is None
    save(db,daily(D4,"12",basis="forward_adjusted"))
    assert pick(db)["items"][0]["results"]["3"]["status"]=="target_price_missing"

def test_no_baseline_and_late_archive_excluded(db):
    save(db,daily(D1,None,watch=[observation()]),timely=False)
    save(db,daily(D2,"11"))
    row=pick(db)["items"][0]
    assert row["timing"]=="late"
    assert row["results"]["1"]["status"]=="base_price_missing"
    assert row["results"]["1"]["direction_result"] is None
    # Later price correction can be used but not retroactively make the opinion timely.
    save(db,daily(D1,"10",watch=[observation()],base_version=1,hour=21))
    out=pick(db)
    assert out["items"][0]["results"]["1"]["return_pct"]=="10.0000"
    assert out["summary"]["1"]["not_scored"]==1
    assert out["summary"]["1"]["hit_rate_pct"] is None

def test_conditional_and_nonstock_never_scored(db):
    save(db,daily(D1,"10",watch=[
        observation(trigger="above threshold"),observation(direction="neutral"),
        observation(verification_mode="conditional"),
        dict(type="sector",name="sector fixture")],
        research=[dict(**SYMBOL,direction="bearish",verification_mode="unconditional",analysis="original research")]))
    save(db,daily(D2,"10"))
    out=pick(db,limit=2)
    assert out["total"]==4 and out["has_more"] and len(out["items"])==2
    assert out["summary"]["1"]["not_scored"]==3 and out["summary"]["1"]["unsupported"]==1
    hist=pick(db,kind="research")
    assert hist["items"][0]["reason"]=="original research"
    assert hist["items"][0]["results"]["1"]["direction_result"]=="flat"
    assert hist["summary"]["1"]["hit_rate_pct"] is None
    assert pick(db,symbol=("SZ","000001"))["total"]==3

def test_asof_cutoff_and_auth(db):
    save(db,daily(D1,"10",watch=[observation()]))
    save(db,daily(D2,"11"))
    out=verify_observations(db,D1,D1,D2,"watch",now=datetime(2026,1,12,10,tzinfo=SH))
    assert out["items"][0]["results"]["1"]["status"]=="not_due"
    with pytest.raises(LedgerError):
        pick(db,start=D1-timedelta(days=31))
    app=create_app(engine=db,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    path="/api/v1/observations/verify?start_date=2026-01-09&end_date=2026-01-09&as_of=2026-01-14"
    with TestClient(app) as client:
        assert client.get(path,headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert client.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert client.get(path).json()["total"]==1
        assert client.get(path+"&kind=bad").status_code==422


def test_corrected_origin_calendar_never_scores_closed_day(db):
    save(db,daily(D1,"10",watch=[observation()]))
    save(db,daily(D2,"11"))
    with db.begin() as c:
        c.execute(update(calendar).where(calendar.c.trade_date==D1.isoformat()).values(is_open=0))
    result=pick(db)
    row=result["items"][0]
    assert row["base_close"] is None
    assert row["results"]["1"]["status"]=="base_calendar_invalid"
    assert row["results"]["1"]["direction_result"] is None
    assert result["summary"]["1"]["hit_rate_pct"] is None
