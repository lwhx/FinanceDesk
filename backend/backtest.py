"""Daily-bar simulations and independent capital allocations. No external data or orders."""
import csv
import hashlib
import io
import json
import re
from collections import deque
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, ROUND_FLOOR, localcontext
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import select, insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .db import calendar, backtest_datasets, backtest_runs
from .schemas import SH, StrictModel
from .portfolio import LedgerError, money, fmt, positive_decimal

ENGINE_VERSION = "sma-next-open-v1"
ENGINES = {
    "sma": ENGINE_VERSION,
    "breakout": "breakout-next-open-v1",
    "buy_hold": "buy-hold-next-open-v1",
}
MAX_BARS = 5000
FEN = Decimal("0.01")
BPS = Decimal(10000)
ZERO = Decimal(0)
CSV_FIELDS = ("trade_date","status","open","close","signal_close","limit_mode",
              "limit_up","limit_down","buyable_open","sellable_open")


def decimal_string(value, maximum, scale, zero=False):
    d=positive_decimal(value, Decimal(maximum), scale, allow_zero=zero)
    if d is None:
        raise ValueError("invalid decimal")
    return format(d.normalize(),"f")


class Bar(StrictModel):
    trade_date: date
    status: Literal["trading","suspended"]
    open: str | None
    close: str | None
    signal_close: str | None
    limit_mode: Literal["limited","unlimited","suspended"]
    limit_up: str | None
    limit_down: str | None
    buyable_open: bool = Field(strict=True)
    sellable_open: bool = Field(strict=True)

    @field_validator("open","close","limit_up","limit_down")
    @classmethod
    def raw_price(cls,value):
        return None if value is None else decimal_string(value,"1000000",2)

    @field_validator("signal_close")
    @classmethod
    def signal_price(cls,value):
        return None if value is None else decimal_string(value,"1000000",4)

    @model_validator(mode="after")
    def check(self):
        prices=(self.open,self.close,self.signal_close,self.limit_up,self.limit_down)
        if self.status=="suspended":
            if any(x is not None for x in prices) or self.limit_mode!="suspended" or self.buyable_open or self.sellable_open:
                raise ValueError("suspension must be explicit with null prices and blocked orders")
        else:
            if any(x is None for x in prices[:3]) or self.limit_mode=="suspended":
                raise ValueError("trading bar requires raw and signal prices")
            if self.limit_mode=="limited":
                if self.limit_up is None or self.limit_down is None:
                    raise ValueError("limited session requires explicit bounds")
                lo,hi=Decimal(self.limit_down),Decimal(self.limit_up)
                opening,closing=Decimal(self.open),Decimal(self.close)
                if not lo<hi or not lo<=opening<=hi or not lo<=closing<=hi:
                    raise ValueError("prices outside provided limits")
                # Conservative model: no buy at upper-limit open, no sell at lower-limit open.
                if (opening==hi and self.buyable_open) or (opening==lo and self.sellable_open):
                    raise ValueError("limit-open flags must be conservative")
            elif self.limit_up is not None or self.limit_down is not None:
                raise ValueError("unlimited session must not supply limits")
        return self


class DatasetMeta(StrictModel):
    market: Literal["SH","SZ"]
    code: str = Field(pattern=r"^[0-9]{6}$")
    name: str = Field(default="",max_length=150)
    source: str = Field(min_length=1,max_length=200)
    signal_basis: Literal["unadjusted","adjusted"]
    corporate_actions: Literal["none_confirmed"]
    # This prototype models ordinary A-share board lots, not all venues/security types.
    security_type: Literal["ordinary_a_share"] = "ordinary_a_share"

    @model_validator(mode="after")
    def ordinary(self):
        prefixes=("600","601","603","605") if self.market=="SH" else ("000","001","002","003")
        if not self.code.startswith(prefixes) or not self.source.strip():
            raise ValueError("ordinary main-board A shares and explicit source only")
        return self


class DatasetInput(DatasetMeta):
    bars: list[Bar] = Field(min_length=2,max_length=MAX_BARS)

    @model_validator(mode="after")
    def check_bars(self):
        dates=[b.trade_date for b in self.bars]
        if dates!=sorted(set(dates)):
            raise ValueError("bars must be strictly chronological and unique")
        now=datetime.now(SH)
        cutoff=now.date() if now.time()>=time(15) else now.date()-timedelta(days=1)
        if dates[-1]>cutoff or dates[0]<date(1990,1,1):
            raise ValueError("incomplete or future trading session")
        if not any(b.status=="trading" for b in self.bars):
            raise ValueError("no trading bars")
        if self.signal_basis=="unadjusted" and any(b.signal_close!=b.close for b in self.bars):
            raise ValueError("unadjusted signal must equal raw close")
        return self


class CSVInput(DatasetMeta):
    csv_text: str = Field(min_length=1,max_length=2500000)


def parse_csv(body):
    try:
        reader=csv.DictReader(io.StringIO(body.csv_text.lstrip("\ufeff"),newline=""),strict=True)
        if reader.fieldnames is None or len(reader.fieldnames)!=len(CSV_FIELDS) or set(reader.fieldnames)!=set(CSV_FIELDS):
            raise ValueError()
        bars=[]
        for row in reader:
            if len(bars)>=MAX_BARS or None in row or any(v is None for v in row.values()):
                raise ValueError()
            for key in ("buyable_open","sellable_open"):
                val=row[key].strip().lower()
                if val not in ("true","false","1","0"):
                    raise ValueError()
                row[key]=val in ("true","1")
            for key in ("open","close","signal_close","limit_up","limit_down"):
                row[key]=row[key].strip() or None
            bars.append(row)
        return DatasetInput.model_validate({**body.model_dump(exclude={"csv_text"}),"bars":bars})
    except (ValueError,ValidationError,csv.Error):
        raise LedgerError("invalid_backtest_csv",422) from None


class RunInput(StrictModel):
    strategy: Literal["sma", "breakout", "buy_hold"] = "sma"
    dataset_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    start_date: date
    end_date: date
    fast_window: int = Field(default=5,strict=True,ge=2,le=120)
    slow_window: int = Field(default=20,strict=True,ge=3,le=250)
    initial_cash_cny: str = "100000"
    allocation_pct: str = "100"
    commission_bps: str = "3"
    minimum_commission_cny: str = "5"
    sell_tax_bps: str = "5"
    transfer_bps: str = "0.1"
    slippage_bps: str = "5"

    @field_validator("initial_cash_cny")
    @classmethod
    def capital(cls,v):
        return decimal_string(v,"1000000000",2)

    @field_validator("allocation_pct")
    @classmethod
    def allocation(cls,v):
        return decimal_string(v,"100",2)

    @field_validator("commission_bps","sell_tax_bps","transfer_bps","slippage_bps")
    @classmethod
    def bps(cls,v):
        return decimal_string(v,"1000",4,zero=True)

    @field_validator("minimum_commission_cny")
    @classmethod
    def min_fee(cls,v):
        return decimal_string(v,"100000",2,zero=True)

    @model_validator(mode="after")
    def params(self):
        if self.fast_window>=self.slow_window or self.start_date>=self.end_date:
            raise ValueError("invalid windows or range")
        return self


def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,
        separators=(",",":"),allow_nan=False).encode()).hexdigest()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def check_calendar(conn,data):
    start,end=data.bars[0].trade_date,data.bars[-1].trade_date
    if (end-start).days>8000:
        raise LedgerError("backtest_range_too_long",422)
    known=dict(conn.execute(select(calendar.c.trade_date,calendar.c.is_open).where(
        calendar.c.trade_date>=start.isoformat(),calendar.c.trade_date<=end.isoformat())).all())
    expected=[]
    for i in range((end-start).days+1):
        day=(start+timedelta(days=i)).isoformat()
        if known.get(day) not in (0,1):
            raise LedgerError("backtest_calendar_missing",422)
        if known[day]==1:
            expected.append(day)
    if expected!=[b.trade_date.isoformat() for b in data.bars]:
        raise LedgerError("backtest_bars_not_continuous",422)


def dataset_public(row):
    return {k:v for k,v in dict(row).items() if k!="payload"}


def import_dataset(engine,data):
    payload=data.model_dump(mode="json")
    identity=digest(payload)
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        check_calendar(conn,data)
        stmt=sqlite_insert(backtest_datasets).values(id=identity,market=data.market,code=data.code,
            name=data.name,source=data.source,signal_basis=data.signal_basis,
            start_date=data.bars[0].trade_date.isoformat(),end_date=data.bars[-1].trade_date.isoformat(),
            bar_count=len(data.bars),created_at=now_iso(),payload=json.dumps(payload,ensure_ascii=False))
        result=conn.execute(stmt.on_conflict_do_nothing(index_elements=[backtest_datasets.c.id]))
        row=conn.execute(select(backtest_datasets).where(backtest_datasets.c.id==identity)).mappings().one()
        return {"status":"created" if result.rowcount else "duplicate","dataset":dataset_public(row)}


def dataset_list(engine,limit,offset):
    with engine.connect() as conn:
        fields = [c for c in backtest_datasets.c if c.name != "payload"]
        rows=conn.execute(select(*fields).order_by(backtest_datasets.c.created_at.desc(),
            backtest_datasets.c.id).limit(limit+1).offset(offset)).mappings().all()
        return {"items":[dataset_public(x) for x in rows[:limit]],"has_more":len(rows)>limit}


def price_at_open(bar,side,slippage):
    if bar.status!="trading":
        return None,"suspended"
    if not (bar.buyable_open if side=="buy" else bar.sellable_open):
        return None,"open_blocked"
    raw=Decimal(bar.open)
    price=(raw*(1+slippage/BPS) if side=="buy" else raw*(1-slippage/BPS)).quantize(
        FEN,rounding=ROUND_CEILING if side=="buy" else ROUND_FLOOR)
    if price<=0:
        return None,"invalid_execution_price"
    if bar.limit_mode=="limited" and not Decimal(bar.limit_down)<=price<=Decimal(bar.limit_up):
        return None,"slippage_outside_limit"
    return price,None


def fees(gross,side,p):
    commission=max(money(gross*Decimal(p.commission_bps)/BPS),Decimal(p.minimum_commission_cny))
    transfer=money(gross*Decimal(p.transfer_bps)/BPS)
    tax=money(gross*Decimal(p.sell_tax_bps)/BPS) if side=="sell" else ZERO
    return commission+transfer+tax


def affordable_lots(cash,price,p):
    budget=cash*Decimal(p.allocation_pct)/100
    low,high=0,int(budget//(price*100))
    while low<high:
        mid=(low+high+1)//2
        gross=price*mid*100
        if gross+fees(gross,"buy",p)<=budget:
            low=mid
        else:
            high=mid-1
    return low*100


def pct(numerator,denominator):
    if not denominator:
        return None
    return format((numerator/denominator*100).quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP),"f")


def run_parameters(p):
    # Keep previously persisted SMA run IDs and their exported payloads stable.
    return p.model_dump(mode="json", exclude={"strategy"} if p.strategy == "sma" else set())


def simulate(data,p):
    available={b.trade_date for b in data.bars}
    if p.start_date not in available or p.end_date not in available:
        raise LedgerError("backtest_dates_not_in_dataset",422)
    required = {"sma": p.slow_window, "breakout": p.slow_window + 1, "buy_hold": 1}
    if sum(b.status=="trading" and b.trade_date<=p.end_date for b in data.bars)<required[p.strategy]:
        raise LedgerError("backtest_insufficient_warmup",422)
    with localcontext() as ctx:
        ctx.prec=50
        initial=Decimal(p.initial_cash_cny)
        cash=initial
        quantity=0
        cost=ZERO
        realized=ZERO
        total_fees=ZERO
        peak=initial
        worst=ZERO
        prices=deque(maxlen=p.slow_window)
        pending=None
        last_close=None
        equity_rows=[]
        fills=[]
        blocked=[]
        won=lost=flat=0
        for bar in data.bars:
            day=bar.trade_date
            if day>p.end_date:
                break
            if day<p.start_date:
                if bar.status=="trading":
                    prices.append(Decimal(bar.signal_close))
                    last_close=Decimal(bar.close)
                continue
            if pending:
                side,signal_day=pending
                pending=None
                price,reason=price_at_open(bar,side,Decimal(p.slippage_bps))
                qty=0
                if price is not None:
                    qty=affordable_lots(cash,price,p) if side=="buy" else quantity
                    if not qty:
                        reason="insufficient_cash" if side=="buy" else "no_position"
                    else:
                        gross=price*qty
                        fee=fees(gross,side,p)
                        pnl=None
                        if side=="sell" and cash+gross<fee:
                            reason="insufficient_cash_for_fees"
                        elif side=="buy":
                            cash-=gross+fee
                            quantity=qty
                            cost=gross+fee
                        else:
                            cash+=gross-fee
                            quantity=0
                            pnl=gross-fee-cost
                            realized+=pnl
                            cost=ZERO
                            won+=pnl>0
                            lost+=pnl<0
                            flat+=pnl==0
                        if reason is None:
                            total_fees+=fee
                            fills.append({"trade_date":day.isoformat(),"signal_date":signal_day,"side":side,
                                "quantity":qty,"price_cny":fmt(price),"gross_cny":fmt(gross),"fee_cny":fmt(fee),
                                "realized_pnl_cny":fmt(pnl) if pnl is not None else None,"cash_cny":fmt(cash)})
                if reason:
                    blocked.append({"trade_date":day.isoformat(),"signal_date":signal_day,"side":side,"reason":reason})
            fast=slow=None
            if bar.status=="trading":
                last_close=Decimal(bar.close)
                close = Decimal(bar.signal_close)
                enter = exit_position = False
                if p.strategy == "buy_hold":
                    enter = True
                elif p.strategy == "breakout" and len(prices) == p.slow_window:
                    # Exclude today's close from both thresholds.
                    enter = close > max(prices)
                    exit_position = close < min(list(prices)[-p.fast_window:])
                prices.append(close)
                if p.strategy == "sma" and len(prices) == p.slow_window:
                    fast = sum(list(prices)[-p.fast_window:], ZERO) / p.fast_window
                    slow = sum(prices, ZERO) / p.slow_window
                    enter, exit_position = fast > slow, fast <= slow
                if quantity == 0 and enter:
                    pending = ("buy", day.isoformat())
                elif quantity > 0 and exit_position:
                    pending = ("sell", day.isoformat())
            value=last_close*quantity if quantity else ZERO
            equity=cash+value
            peak=max(peak,equity)
            dd=(peak-equity)/peak
            worst=max(worst,dd)
            equity_rows.append({"trade_date":day.isoformat(),"cash_cny":fmt(cash),
                "market_value_cny":fmt(value),"equity_cny":fmt(equity),"quantity":quantity,
                "mark_close_cny":fmt(last_close) if last_close is not None else None,
                "mark_status":"carried_suspension" if bar.status=="suspended" else "close",
                "drawdown_pct":pct(dd,Decimal(1)),
                "fast_ma":format(fast.quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP),"f") if fast is not None else None,
                "slow_ma":format(slow.quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP),"f") if slow is not None else None})
        end_equity=cash+(last_close*quantity if quantity else ZERO)
        closed=won+lost+flat
        return {"engine_version":ENGINES[p.strategy],"parameters":run_parameters(p),
            "dataset":{"market":data.market,"code":data.code,"name":data.name,"source":data.source,
                       "signal_basis":data.signal_basis,"corporate_actions":data.corporate_actions},
            "metrics":{"initial_cash_cny":fmt(initial),"ending_equity_cny":fmt(end_equity),
                "ending_cash_cny":fmt(cash),"ending_quantity":quantity,
                "total_return_pct":pct(end_equity-initial,initial),
                "max_drawdown_pct":pct(worst,Decimal(1)),"realized_pnl_cny":fmt(realized),
                "unrealized_pnl_cny":fmt(last_close*quantity-cost if quantity else ZERO),
                "total_fees_cny":fmt(total_fees),"fill_count":len(fills),"closed_trades":closed,
                "winning_trades":won,"losing_trades":lost,"flat_trades":flat,
                "win_rate_pct":pct(Decimal(won),Decimal(closed)),
                "blocked_count":len(blocked),"unexecuted_final_signal":pending[0] if pending else None},
            "equity":equity_rows,"fills":fills,"blocked_orders":blocked,
            "assumptions":{"execution":"next_session_open","lot_size":100,"position":"long_only_single_symbol",
                "forced_liquidation":False,"mark":"last_raw_close_on_explicit_suspension",
                "corporate_actions":"unsupported_user_attested_none","external_calls":False,
                "liquidity":"provided_open_flags_no_orderbook_model"}}


def run_backtest(engine,p):
    identity=digest({"engine":ENGINES[p.strategy],"params":run_parameters(p)})
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        raw=conn.execute(select(backtest_datasets.c.payload).where(
            backtest_datasets.c.id==p.dataset_id)).scalar_one_or_none()
        if raw is None:
            raise LedgerError("backtest_dataset_not_found",404)
        data=DatasetInput.model_validate_json(raw)
        check_calendar(conn,data)
        existing=conn.execute(select(backtest_runs.c.payload).where(backtest_runs.c.id==identity)).scalar_one_or_none()
        if existing:
            return {"status":"duplicate","id":identity,"result":json.loads(existing)}
    result=simulate(data,p)
    with engine.begin() as conn:
        # Recheck calendar in the write transaction to guard concurrent corrections.
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        check_calendar(conn,data)
        stmt=sqlite_insert(backtest_runs).values(id=identity,dataset_id=p.dataset_id,strategy=ENGINES[p.strategy],
            start_date=p.start_date.isoformat(),end_date=p.end_date.isoformat(),created_at=now_iso(),
            payload=json.dumps(result,ensure_ascii=False,allow_nan=False))
        inserted=conn.execute(stmt.on_conflict_do_nothing(index_elements=[backtest_runs.c.id])).rowcount
        if not inserted:
            result=json.loads(conn.execute(select(backtest_runs.c.payload).where(backtest_runs.c.id==identity)).scalar_one())
    return {"status":"created" if inserted else "duplicate","id":identity,"result":result}


def run_list(engine,limit,offset):
    with engine.connect() as conn:
        rows=conn.execute(select(backtest_runs.c.id,backtest_runs.c.dataset_id,backtest_runs.c.strategy,
            backtest_runs.c.start_date,backtest_runs.c.end_date,backtest_runs.c.created_at,
            backtest_datasets.c.market,backtest_datasets.c.code,backtest_datasets.c.name)
            .join(backtest_datasets,backtest_datasets.c.id==backtest_runs.c.dataset_id)
            .order_by(backtest_runs.c.created_at.desc(),backtest_runs.c.id)
            .limit(limit+1).offset(offset)).mappings().all()
        return {"items":[dict(r) for r in rows[:limit]],"has_more":len(rows)>limit}


def run_detail(engine,identity):
    with engine.connect() as conn:
        payload=conn.execute(select(backtest_runs.c.payload).where(backtest_runs.c.id==identity)).scalar_one_or_none()
    if payload is None:
        raise LedgerError("backtest_run_not_found",404)
    return {"id":identity,"result":json.loads(payload)}


class Allocation(StrictModel):
    run_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    weight_pct: str

    @field_validator("weight_pct")
    @classmethod
    def weight(cls, value):
        return decimal_string(value, "100", 2)


class PortfolioRun(StrictModel):
    initial_cash_cny: str
    allocations: list[Allocation] = Field(min_length=2, max_length=8)

    @field_validator("initial_cash_cny")
    @classmethod
    def capital(cls, value):
        return decimal_string(value, "1000000000", 2)

    @model_validator(mode="after")
    def weights(self):
        if len({a.run_id for a in self.allocations}) != len(self.allocations):
            raise ValueError("duplicate run")
        if sum(Decimal(a.weight_pct) for a in self.allocations) != 100:
            raise ValueError("weights must total 100 percent")
        return self


def replay_inputs(conn, allocation, capital):
    row = conn.execute(
        select(backtest_runs.c.payload, backtest_datasets.c.payload)
        .join(backtest_datasets, backtest_runs.c.dataset_id == backtest_datasets.c.id)
        .where(backtest_runs.c.id == allocation.run_id)
    ).one_or_none()
    if row is None:
        raise LedgerError("backtest_run_not_found", 404)
    saved = json.loads(row[0])
    params = RunInput.model_validate({**saved["parameters"], "initial_cash_cny": fmt(capital)})
    if saved["engine_version"] != ENGINES[params.strategy]:
        raise LedgerError("backtest_engine_changed", 422)
    data = DatasetInput.model_validate_json(row[1])
    check_calendar(conn, data)
    return data, params


def simulate_portfolio(engine, body):
    """Replay independent accounts from the same calendar snapshot. Never rescale saved P&L."""
    initial = Decimal(body.initial_cash_cny)
    residual = initial
    inputs = []
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        for allocation in body.allocations:
            capital = (initial * Decimal(allocation.weight_pct) / 100).quantize(FEN, rounding=ROUND_FLOOR)
            if capital < FEN:
                raise LedgerError("backtest_allocation_too_small", 422)
            data, params = replay_inputs(conn, allocation, capital)
            inputs.append((allocation, capital, data, params))
            residual -= capital

    totals = {}
    components = []
    total_fees = ZERO
    for allocation, capital, data, params in inputs:
        replay = simulate(data, params)
        rows, metrics = replay["equity"], replay["metrics"]
        days = [row["trade_date"] for row in rows]
        if not totals:
            totals = dict.fromkeys(days, residual)
        elif days != list(totals):
            raise LedgerError("backtest_period_mismatch", 422)
        for row in rows:
            totals[row["trade_date"]] += Decimal(row["equity_cny"])
        total_fees += Decimal(metrics["total_fees_cny"])
        gain = Decimal(metrics["ending_equity_cny"]) - capital
        components.append({
            **allocation.model_dump(), "market": data.market, "code": data.code,
            "strategy": params.strategy, "initial_cash_cny": fmt(capital),
            "ending_equity_cny": metrics["ending_equity_cny"], "total_return_pct": metrics["total_return_pct"],
            "total_fees_cny": metrics["total_fees_cny"], "fill_count": metrics["fill_count"],
            "blocked_count": metrics["blocked_count"], "contribution_pct": pct(gain, initial),
        })
    peak, worst = initial, ZERO
    equity = []
    for day, value in totals.items():
        peak = max(peak, value)
        drawdown = (peak - value) / peak
        worst = max(worst, drawdown)
        equity.append({"trade_date": day, "equity_cny": fmt(value), "drawdown_pct": pct(drawdown, Decimal(1))})
    ending = Decimal(equity[-1]["equity_cny"])
    return {
        "engine_version": "independent-accounts-v1", "components": components, "equity": equity,
        "metrics": {"initial_cash_cny": fmt(initial), "residual_cash_cny": fmt(residual),
                    "ending_equity_cny": fmt(ending), "total_fees_cny": fmt(total_fees),
                    "total_return_pct": pct(ending - initial, initial), "max_drawdown_pct": pct(worst, Decimal(1))},
    }
