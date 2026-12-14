from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import pytest
from sqlalchemy import insert, select, func
from fastapi.testclient import TestClient
from backend.db import make_engine, metadata, calendar, trades
from backend.portfolio import (TradeInput, add_trade, void_trade, portfolio,
    snapshot_history, LedgerError, list_trades)
from backend.archive import publish
from backend.schemas import DailyReport
from backend.main import create_app
from backend.security import password_hash
from test_archive import report, ORIGIN, HEAD, TOKEN

D1="2026-01-05"
D2="2026-01-06"
D3="2026-01-07"

@pytest.fixture
def ledger_db(tmp_path):
    engine=make_engine(tmp_path/"ledger.db")
    metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(insert(calendar),[dict(trade_date=d,is_open=1) for d in (D1,D2,D3)])
    yield engine
    engine.dispose()

def trade(day=D1,side="buy",quantity=100,price="10",fee="5",clock="09:30:00",**kw):
    data=dict(client_id=str(uuid4()),trade_date=day,trade_time=clock,market="SZ",code="000001",
              name="fixture",side=side,quantity=quantity,unit_price_cny=price,fee_cny=fee,note="")
    data.update(kw)
    return TradeInput.model_validate(data)

def test_weighted_cost_and_partial_sell(ledger_db):
    buy1=trade()
    add_trade(ledger_db,buy1)
    assert add_trade(ledger_db,buy1)["status"]=="duplicate"
    add_trade(ledger_db,trade(D2,quantity=100,price="12",fee="5"))
    add_trade(ledger_db,trade(D3,"sell",50,"15","5"))
    view=portfolio(ledger_db,D3)
    assert view["positions"][0]["quantity"]==150
    assert view["totals"]["cost_cny"]=="1657.50"
    assert view["totals"]["realized_pnl_cny"]=="192.50"
    assert view["totals"]["sold_cost_cny"]=="552.50"
    assert view["totals"]["fees_cny"]=="15.00"
    assert view["totals"]["market_value_cny"] is None
    assert portfolio(ledger_db,D1)["positions"][0]["quantity"]==100
    add_trade(ledger_db,trade(D3,"sell",150,"14","5",clock="10:00:00"))
    final=portfolio(ledger_db,D3)
    assert final["positions"]==[]
    assert final["totals"]["cost_cny"]=="0.00"
    assert final["totals"]["realized_pnl_cny"]=="630.00"
    assert final["totals"]["market_value_cny"]=="0.00"

def test_opening_void_and_chronology(ledger_db):
    opening=add_trade(ledger_db,trade(D1,"opening",100,"9.1234","0","00:00:00"))
    sell=add_trade(ledger_db,trade(D2,"sell",100,"11","5"))
    with pytest.raises(LedgerError,match="insufficient_shares"):
        void_trade(ledger_db,opening["trade"]["id"],"wrong opening")
    with pytest.raises(LedgerError,match="opening_must_be_first"):
        add_trade(ledger_db,trade(D3,"opening",100,"9","0","00:00:00"))
    assert void_trade(ledger_db,sell["trade"]["id"],"mistaken record")["status"]=="voided"
    assert void_trade(ledger_db,sell["trade"]["id"],"mistaken record")["status"]=="duplicate"
    assert portfolio(ledger_db,D3)["positions"][0]["quantity"]==100
    assert list_trades(ledger_db,50,0)["items"][0]["void_reason"]=="mistaken record"
    assert len(list_trades(ledger_db,50,0,include_voided=False)["items"])==1

def test_no_negative_and_concurrent_idempotency(ledger_db):
    with pytest.raises(LedgerError,match="insufficient_shares"):
        add_trade(ledger_db,trade(D1,"sell",1))
    first=trade()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:add_trade(ledger_db,first)["status"],range(4)))
    assert results.count("created")==1 and results.count("duplicate")==3
    with pytest.raises(LedgerError,match="client_id_conflict"):
        add_trade(ledger_db,first.model_copy(update={"quantity":200}))
    with pytest.raises(LedgerError,match="insufficient_shares"):
        add_trade(ledger_db,trade(D2,"sell",101))
    with ledger_db.connect() as c:
        assert c.execute(select(func.count()).select_from(trades)).scalar_one()==1

def archived(day=D1, price="12.34", include=True, other_price=None):
    data=report().model_dump(mode="json")
    data.update(trade_date=day,generated_at=day+"T20:30:00+08:00")
    data["data_sources"][0].update(data_date=day,acquired_at=day+"T20:00:00+08:00")
    # Keep the fixture's verified market summary and add same-day explicit price basis.
    data["portfolio_snapshot"]=[dict(market="SZ",code="000001",quantity=100,
        close=price,price_basis="unadjusted",market_value_cny="1234.00",
        unrealized_pnl_cny="229.00",daily_pnl_cny="20.00")] if include else []
    data["data_quality"]["portfolio_snapshot"]={"status":"verified","source_ids":["example"]}
    if other_price is not None:
        data["stock_daily"]=[dict(market="SZ",code="000001",close=other_price,price_basis="unadjusted")]
        data["data_quality"]["stock_daily"]={"status":"verified","source_ids":["example"]}
    return DailyReport.model_validate(data)

def test_valuation_and_snapshot_immutability(ledger_db):
    add_trade(ledger_db,trade())
    assert publish(ledger_db,archived(),ORIGIN)["status"]=="created"
    view=portfolio(ledger_db,D1,1)
    assert view["totals"]["market_value_cny"]=="1234.00"
    assert view["totals"]["unrealized_pnl_cny"]=="229.00"
    assert view["archive_comparison"]["rows"][0]["status"]=="matched"
    assert portfolio(ledger_db,D2)["totals"]["market_value_cny"] is None
    assert snapshot_history(ledger_db)[0]["market_value_cny"]=="1234.00"
    add_trade(ledger_db,trade(D1,quantity=100,clock="10:00:00"))
    assert portfolio(ledger_db,D1)["archive_comparison"]["rows"][0]["difference"]==100
    # Local ledger changes do not change the report or its historical aggregate.
    assert snapshot_history(ledger_db)[0]["market_value_cny"]=="1234.00"
    assert publish(ledger_db,archived(D2,other_price="12.99"),ORIGIN)["status"]=="created"
    conflict=portfolio(ledger_db,D2)
    assert conflict["positions"][0]["price_status"]=="conflict"
    assert conflict["totals"]["market_value_cny"] is None

def test_no_zero_for_unknown_and_invalid_price_basis(ledger_db):
    empty=portfolio(ledger_db,D1)
    assert empty["totals"]["cost_cny"] is None
    assert empty["totals"]["market_value_cny"] is None
    add_trade(ledger_db,trade())
    data=archived().model_dump(mode="json")
    del data["portfolio_snapshot"][0]["price_basis"]
    del data["portfolio_snapshot"][0]["daily_pnl_cny"]
    publish(ledger_db,DailyReport.model_validate(data),ORIGIN)
    assert portfolio(ledger_db,D1)["totals"]["market_value_cny"] is None
    assert snapshot_history(ledger_db)[0]["daily_pnl_cny"] is None

def test_api_isolation_and_csrf(ledger_db):
    app=create_app(engine=ledger_db,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as client:
        assert client.get("/api/v1/trades",headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert client.get("/api/v1/portfolio/ledger").status_code==401
        assert client.post("/api/v1/trades",headers=HEAD,json=trade().model_dump(mode="json")).status_code==401
        assert client.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        body=trade().model_dump(mode="json")
        assert client.post("/api/v1/trades",json=body).status_code==403
        response=client.post("/api/v1/trades",headers=HEAD,json=body)
        assert response.json()["status"]=="created",response.text
        assert client.get("/api/v1/portfolio/ledger?as_of="+D1).json()["positions"][0]["quantity"]==100
        assert client.get("/api/v1/trades").json()["items"][0]["code"]=="000001"
        assert client.post("/api/v1/trades/"+str(response.json()["trade"]["id"])+"/void",headers=HEAD,json={"reason":"test correction"}).status_code==200


def test_stale_snapshot_is_not_counted_as_current_holdings(ledger_db):
    add_trade(ledger_db,trade())
    data=archived().model_dump(mode="json")
    data["portfolio_snapshot"][0]["trade_date"]="2026-01-04"
    assert publish(ledger_db,DailyReport.model_validate(data),ORIGIN)["status"]=="created"
    view=portfolio(ledger_db,D1)
    assert view["archive_comparison"]["status"]=="unavailable"
    assert view["totals"]["market_value_cny"] is None
    snapshot=snapshot_history(ledger_db)[0]
    assert snapshot["positions"] is None
    assert snapshot["market_value_cny"] is None
    assert snapshot["daily_pnl_cny"] is None
