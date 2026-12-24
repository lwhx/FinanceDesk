from datetime import date,timedelta
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import pytest
from pydantic import ValidationError
from sqlalchemy import insert,delete,select,func
from fastapi.testclient import TestClient
from backend.db import make_engine,metadata,calendar,backtest_runs,backtest_datasets
from backend.backtest import (DatasetInput,CSVInput,RunInput,parse_csv,import_dataset,
    run_backtest,run_detail,simulate,CSV_FIELDS)
from backend.portfolio import LedgerError
from backend.main import create_app
from backend.security import password_hash
from test_archive import ORIGIN,HEAD,TOKEN

DAYS=["2026-01-05","2026-01-06","2026-01-07","2026-01-08","2026-01-09","2026-01-12","2026-01-13","2026-01-14"]

@pytest.fixture
def db(tmp_path):
    e=make_engine(tmp_path/"backtest.db")
    metadata.create_all(e)
    with e.begin() as c:
        start=date.fromisoformat(DAYS[0])
        c.execute(insert(calendar),[dict(trade_date=(start+timedelta(days=i)).isoformat(),
            is_open=int((start+timedelta(days=i)).isoformat() in DAYS)) for i in range(10)])
    yield e
    e.dispose()

def bar(day,close,opening=None,**kw):
    return dict(dict(trade_date=day,status="trading",open=str(opening if opening is not None else close),
        close=str(close),signal_close=str(close),limit_mode="unlimited",limit_up=None,limit_down=None,
        buyable_open=True,sellable_open=True),**kw)

def make_data(bars=None,**kw):
    if bars is None:
        bars=[bar(d,p) for d,p in zip(DAYS,[10,11,12,13,8,7,6,9])]
    return DatasetInput.model_validate(dict(dict(market="SZ",code="000001",name="synthetic",
        source="test fixtures",signal_basis="unadjusted",corporate_actions="none_confirmed",bars=bars),**kw))

def params(identity="a"*64,**kw):
    return RunInput.model_validate(dict(dict(dataset_id=identity,start_date=DAYS[0],end_date=DAYS[-1],
        fast_window=2,slow_window=3,initial_cash_cny="10000",allocation_pct="100",
        commission_bps="0",minimum_commission_cny="0",sell_tax_bps="0",transfer_bps="0",
        slippage_bps="0"),**kw))

def test_no_lookahead_exact_pnl_and_equity():
    result=simulate(make_data(),params())
    fills=result["fills"]
    assert fills[0]["side"]=="buy"
    assert fills[0]["signal_date"]==DAYS[2] and fills[0]["trade_date"]==DAYS[3]
    assert fills[0]["quantity"]==700 and fills[0]["price_cny"]=="13.00"
    assert fills[1]["side"]=="sell" and fills[1]["trade_date"]==DAYS[5]
    assert fills[1]["signal_date"]==DAYS[4]
    assert result["metrics"]["ending_equity_cny"]=="5800.00"
    assert result["metrics"]["total_return_pct"]=="-42.0000"
    assert result["metrics"]["realized_pnl_cny"]=="-4200.00"
    assert result["metrics"]["max_drawdown_pct"]=="42.0000"
    assert result["metrics"]["win_rate_pct"]=="0.0000"
    assert all(x["trade_date"]>x["signal_date"] for x in fills)

def test_buy_budget_fee_and_slippage():
    p=params(initial_cash_cny="100",commission_bps="3",minimum_commission_cny="5",
        transfer_bps="0",sell_tax_bps="5",slippage_bps="10")
    result=simulate(make_data(),p)
    assert result["fills"]==[]
    assert result["metrics"]["blocked_count"]>0
    p=p.model_copy(update={"initial_cash_cny":"10000"})
    result=simulate(make_data(),p)
    buy,sell=result["fills"][:2]
    assert buy["price_cny"]=="13.02" and sell["price_cny"]=="6.99"
    assert buy["fee_cny"]=="5.00" and sell["fee_cny"]=="7.45"
    assert all(Decimal(x["cash_cny"])>=0 for x in result["equity"])
    assert result["metrics"]["total_fees_cny"]=="12.45"

def test_suspension_blocked_and_no_future_fill():
    bars=[bar(d,p) for d,p in zip(DAYS,[10,11,12,13,14,15,16,17])]
    bars[3]=bar(DAYS[3],13,limit_mode="limited",limit_up="13",limit_down="10",buyable_open=False)
    bars[4]=dict(trade_date=DAYS[4],status="suspended",open=None,close=None,signal_close=None,
        limit_mode="suspended",limit_up=None,limit_down=None,buyable_open=False,sellable_open=False)
    result=simulate(make_data(bars),params())
    assert [b["reason"] for b in result["blocked_orders"]]==["open_blocked","suspended"]
    assert result["fills"][0]["signal_date"]==DAYS[5]
    assert result["fills"][0]["trade_date"]==DAYS[6]
    assert result["metrics"]["ending_quantity"]>0
    assert result["metrics"]["closed_trades"]==0
    assert result["metrics"]["win_rate_pct"] is None
    assert result["equity"][4]["mark_status"]=="carried_suspension"

def test_suspension_carries_existing_position_only():
    bars=[bar(d,p) for d,p in zip(DAYS,[10,11,12,13,14,15,16,17])]
    bars[4]=dict(trade_date=DAYS[4],status="suspended",open=None,close=None,signal_close=None,
        limit_mode="suspended",limit_up=None,limit_down=None,buyable_open=False,sellable_open=False)
    result=simulate(make_data(bars),params())
    assert result["equity"][3]["quantity"]>0
    assert result["equity"][4]["equity_cny"]==result["equity"][3]["equity_cny"]
    assert result["equity"][4]["mark_close_cny"]=="13.00"
    assert result["metrics"]["closed_trades"]==0

def test_warmup_and_no_final_liquidation():
    result=simulate(make_data(),params(start_date=DAYS[2],end_date=DAYS[3]))
    assert len(result["equity"])==2 and len(result["fills"])==1
    assert result["fills"][0]["trade_date"]==DAYS[3]
    assert result["metrics"]["ending_quantity"]>0
    with pytest.raises(LedgerError,match="backtest_insufficient_warmup"):
        simulate(make_data(),params(end_date=DAYS[1]))
    with pytest.raises(LedgerError,match="backtest_dates_not_in_dataset"):
        simulate(make_data(),params(end_date="2026-01-11"))

def test_reject_missing_calendar_and_noncontinuous_bars(db):
    data=make_data()
    with pytest.raises(LedgerError,match="backtest_bars_not_continuous"):
        import_dataset(db,make_data(data.model_dump(mode="json")["bars"][:2]+data.model_dump(mode="json")["bars"][3:]))
    with db.begin() as c:
        c.execute(delete(calendar).where(calendar.c.trade_date=="2026-01-10"))
    with pytest.raises(LedgerError,match="backtest_calendar_missing"):
        import_dataset(db,data)

def test_data_contract_and_csv():
    data=make_data().model_dump(mode="json")
    with pytest.raises(ValidationError):
        make_data(code="300001")
    with pytest.raises(ValidationError):
        make_data(corporate_actions="unknown")
    with pytest.raises(ValidationError):
        make_data([data["bars"][0],data["bars"][0]])
    bad=dict(data["bars"][0],limit_mode="limited",limit_up="10",limit_down="9",buyable_open=True)
    with pytest.raises(ValidationError):
        make_data([bad]+data["bars"][1:])
    adjusted=dict(data["bars"][0],signal_close="20")
    with pytest.raises(ValidationError):
        make_data([adjusted]+data["bars"][1:])
    import csv,io
    output=io.StringIO()
    writer=csv.DictWriter(output,fieldnames=CSV_FIELDS)
    writer.writeheader();writer.writerows(data["bars"])
    meta={k:v for k,v in data.items() if k!="bars"}
    body=CSVInput.model_validate(dict(**meta,csv_text=output.getvalue()))
    assert parse_csv(body)==make_data()
    with pytest.raises(LedgerError,match="invalid_backtest_csv"):
        parse_csv(body.model_copy(update={"csv_text":"date,close\n2026-01-05,10"}))

def test_idempotent_import_and_saved_run(db):
    a=import_dataset(db,make_data())
    assert a["status"]=="created"
    assert import_dataset(db,make_data())["status"]=="duplicate"
    p=params(a["dataset"]["id"])
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:run_backtest(db,p),range(3)))
    assert sorted(r["status"] for r in results)==["created","duplicate","duplicate"]
    first=results[0]
    assert run_detail(db,first["id"])["result"]==first["result"]
    with db.connect() as conn:
        assert conn.execute(select(func.count()).select_from(backtest_runs)).scalar_one()==1
        assert conn.execute(select(func.count()).select_from(backtest_datasets)).scalar_one()==1

def test_api_auth_and_mcp_isolation(db):
    app=create_app(engine=db,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as c:
        path="/api/v1/backtests/datasets"
        assert c.get(path,headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert c.post(path,json=make_data().model_dump(mode="json"),headers=HEAD).status_code==401
        assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert c.post(path,json=make_data().model_dump(mode="json")).status_code==403
        imp=c.post(path,json=make_data().model_dump(mode="json"),headers=HEAD)
        assert imp.status_code==200,imp.text
        p=params(imp.json()["dataset"]["id"])
        run=c.post("/api/v1/backtests/runs",json=p.model_dump(mode="json"),headers=HEAD)
        assert run.status_code==200,run.text
        assert c.get("/api/v1/backtests/runs/"+run.json()["id"]).json()["result"]==run.json()["result"]
        assert len(c.get("/api/v1/backtests/runs").json()["items"])==1


def test_strategy_timing_and_blocked_buys():
    result = simulate(make_data(), params(strategy="breakout"))
    assert [(r["side"], r["signal_date"], r["trade_date"]) for r in result["fills"]] == [
        ("buy", DAYS[3], DAYS[4]), ("sell", DAYS[4], DAYS[5])]
    with pytest.raises(LedgerError, match="insufficient_warmup"):
        simulate(make_data(), params(strategy="breakout", end_date=DAYS[2]))
    flat = make_data([bar(day, 10) for day in DAYS])
    assert simulate(flat, params(strategy="breakout"))["fills"] == []
    flat.bars[1].buyable_open = False
    result = simulate(flat, params(strategy="buy_hold", slow_window=20))
    assert result["blocked_orders"][0]["reason"] == "open_blocked"
    assert len(result["fills"]) == 1 and result["fills"][0]["trade_date"] == DAYS[2]
    assert result["metrics"]["ending_quantity"] == 1000
    with pytest.raises(ValidationError):
        params(strategy="unknown")


def test_sma_digest_compatibility_and_strategy_separation(db):
    from backend.backtest import digest, ENGINE_VERSION
    dataset = import_dataset(db, make_data())["dataset"]["id"]
    legacy = params(dataset).model_dump(mode="json", exclude={"strategy"})
    original = run_backtest(db, RunInput(**legacy))
    assert original["id"] == digest({"engine": ENGINE_VERSION, "params": legacy})
    assert original["result"]["parameters"] == legacy
    assert run_backtest(db, params(dataset, strategy="sma"))["status"] == "duplicate"
    ids = {run_backtest(db, params(dataset, strategy=s))["id"] for s in ("sma", "buy_hold", "breakout")}
    assert len(ids) == 3


def portfolio_input(ids, cash="2400.01", weights=("50", "50")):
    from backend.backtest import PortfolioRun
    return PortfolioRun(initial_cash_cny=cash, allocations=[
        dict(run_id=key, weight_pct=weight) for key, weight in zip(ids, weights)])


def test_portfolio_replays_lots_and_cash_without_writing(db):
    from backend.backtest import simulate_portfolio
    dataset = import_dataset(db, make_data())["dataset"]["id"]
    ids = [run_backtest(db, params(dataset, strategy=s, minimum_commission_cny="5"))["id"]
           for s in ("sma", "buy_hold")]
    result = simulate_portfolio(db, portfolio_input(ids))
    # The first 13 yuan open is unaffordable. Only the fresh signal can fill at 8.
    assert result["components"][0]["blocked_count"] == 1
    assert result["components"][0]["fill_count"] == 2
    assert result["components"][0]["ending_equity_cny"] == "1090.00"
    assert result["components"][1]["fill_count"] == 1
    assert result["metrics"]["residual_cash_cny"] == "0.01"
    assert result["metrics"]["total_fees_cny"] == "15.00"
    assert result["metrics"]["ending_equity_cny"] == "2085.01"
    assert result["equity"][0]["equity_cny"] == "2400.01"
    assert [r["trade_date"] for r in result["equity"]] == DAYS
    assert result["metrics"]["max_drawdown_pct"] == max(
        (r["drawdown_pct"] for r in result["equity"]), key=Decimal)
    assert simulate_portfolio(db, portfolio_input(ids[::-1]))["equity"] == result["equity"]
    with db.connect() as c:
        assert c.scalar(select(func.count()).select_from(backtest_runs)) == 2
    with pytest.raises(ValidationError):
        portfolio_input(ids, weights=("50", "49.99"))
    with pytest.raises(ValidationError):
        portfolio_input([ids[0], ids[0]])
    with pytest.raises(LedgerError, match="allocation_too_small"):
        simulate_portfolio(db, portfolio_input(ids, "0.01"))
    with pytest.raises(LedgerError, match="run_not_found"):
        simulate_portfolio(db, portfolio_input([ids[0], "b" * 64]))
    other = run_backtest(db, params(dataset, end_date=DAYS[-2]))["id"]
    with pytest.raises(LedgerError, match="period_mismatch"):
        simulate_portfolio(db, portfolio_input([ids[0], other]))
    with db.begin() as c:
        c.execute(delete(calendar).where(calendar.c.trade_date == DAYS[3]))
    with pytest.raises(LedgerError, match="calendar_missing"):
        simulate_portfolio(db, portfolio_input(ids))


def test_portfolio_auth(db):
    path = "/api/v1/backtests/portfolio"
    dataset = import_dataset(db, make_data())["dataset"]["id"]
    ids = [run_backtest(db, params(dataset, strategy=s))["id"] for s in ("sma", "buy_hold")]
    body = portfolio_input(ids).model_dump()
    app = create_app(engine=db, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.post(path, json=body, headers=HEAD).status_code == 401
        c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "test-password"})
        assert c.post(path, json=body).status_code == 403
        assert c.post(path, json=body, headers=HEAD).json()["metrics"]["ending_equity_cny"] == "2100.01"
