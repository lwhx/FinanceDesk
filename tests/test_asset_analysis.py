from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.portfolio import add_trade,portfolio,LedgerError,void_trade
from backend.portfolio_sync import Holding
from backend.market_data import MarketBatch,ingest
from test_portfolio import ledger_db, trade, D1, D2
from test_archive import engine
from test_oauth import web
from test_mcp_portfolio import bearer, rpc
from test_market_data import META,quote


def test_negative_cost_and_proportional_sale(ledger_db):
    add_trade(ledger_db,trade(D1,"opening",200,"-1.0123","0","00:00:00"))
    add_trade(ledger_db,trade(D2,"sell",100,"2","1"))
    v=portfolio(ledger_db,D2)
    assert v["totals"]["cost_cny"]=="-101.23"
    assert v["totals"]["realized_pnl_cny"]=="300.23"
    assert v["totals"]["realized_return_pct"] is None
    assert v["positions"][0]["net_unit_cost_cny"]=="-4.0146"
    assert Holding(market="SH", code="510300", asset_type="etf",quantity=100,average_cost_cny="-1").average_cost_cny=="-1.0000"
    for side in ("buy","sell"):
        with pytest.raises(ValidationError):
            trade(side=side,price="-1")


def test_day_matching_changes_neither_total_nor_prior_cycle(ledger_db):
    add_trade(ledger_db,trade(D1,"opening",200,"5","0","00:00:00"))
    add_trade(ledger_db,trade(D2,"sell",150,"10","3"))
    add_trade(ledger_db,trade(D2,"buy",50,"9","1","10:00:00"))
    later=add_trade(ledger_db,trade(D2,"buy",100,"8","1","11:00:00"))
    v=portfolio(ledger_db,D2)
    assert v["intraday"]["net_spread_cny"]=="245.00"
    assert v["intraday"]["items"][0]["quantity"]==150
    assert v["positions"][0]["net_unit_cost_cny"]=="3.7750"
    assert v["totals"]["realized_pnl_cny"]=="747.00"
    void_trade(ledger_db,later["trade"]["id"],"correction")
    assert portfolio(ledger_db,D2)["intraday"]["net_spread_cny"]=="48.00"
    assert portfolio(ledger_db,D1)["intraday"]["net_spread_cny"] is None


def test_valuation_coverage_etf_and_industries(ledger_db):
    add_trade(ledger_db,trade(industry="半导体"))
    etf=dict(market="SH",code="510300",asset_type="etf",industry="宽基")
    add_trade(ledger_db,trade(price="4.123",**etf))
    ingest(ledger_db, MarketBatch(**META,prices=[quote(close="12")],dry_run=False), "web")
    v=portfolio(ledger_db,D1)
    assert not v["exposure"]["by_type"] and v["totals"]["total_pnl_cny"] is None
    ingest(ledger_db, MarketBatch(**META,prices=[quote(market="SH",code="510300",close="4")],dry_run=False), "web")
    v=portfolio(ledger_db,D1)
    assert v["exposure"]["top_one_pct"]=="75.00"
    assert v["exposure"]["by_type"][1]["label"]=="etf"
    assert v["totals"]["total_pnl_cny"]=="177.70"
    assert sum(Decimal(r["weight_pct"]) for r in v["exposure"]["by_industry"])==100
    with pytest.raises(LedgerError,match="asset_type_conflict"):
        add_trade(ledger_db,trade(D2,market="SH",code="510300"))


def test_analysis_permissions(engine,web):
    add_trade(engine,trade(note="private"))
    read=bearer(engine,"portfolio.read")
    assert not rpc(web,read,"get_portfolio_analysis")["success"]
    token=bearer(engine,"portfolio.read","trades.read")
    out=rpc(web,token,"get_portfolio_analysis",as_of=D1)
    assert "private" not in str(out) and out["ledger_initialized"]
