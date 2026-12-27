"""An independent, manually maintained single-account ledger.

Prices and fees are decimal strings; arithmetic is exact to the cent using
moving weighted-average cost. Historical report payloads are never modified.
"""
from collections import deque
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator
from sqlalchemy import and_, insert, select, update
from .db import trades, calendar, market_daily
from .price_review import review_supplement
from .report_spaces import live_reports as reports, live_versions as versions
from .schemas import StrictModel, SH, valid_symbol
from .report_values import SNAPSHOT_AMOUNTS
from .report_values import RowEvidence, closing_sources, report_volume

CENT = Decimal("0.01")
PRICE = Decimal("0.0001")
ZERO = Decimal("0.00")
ORDER = (trades.c.trade_date, trades.c.trade_time, trades.c.id)
TRADE_FIELDS = ("asset_type", "industry", "client_id","trade_date","trade_time","market","code","name","side",
                "quantity","unit_price_cny","fee_cny","note")


class LedgerError(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value):
    return format(money(value), "f")


def positive_decimal(value, maximum, scale, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    raw = str(value)
    if not re.fullmatch(r"[0-9]{1,18}(\.[0-9]{1,4})?", raw):
        return None
    try:
        d = Decimal(raw)
        if (d < 0 or (not allow_zero and d == 0) or d > maximum or
            d.as_tuple().exponent < -scale):
            return None
        return d
    except InvalidOperation:
        return None


def signed_amount(value):
    if isinstance(value, bool) or not isinstance(value, (str,int,float,Decimal)):
        return None
    raw = str(value)
    if not re.fullmatch(r"-?[0-9]{1,18}(\.[0-9]{1,2})?", raw):
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def cost_price(value, maximum=Decimal("1000000")):
    if not isinstance(value, str):
        return None
    d = positive_decimal(value.removeprefix("-"), maximum, 4, allow_zero=True)
    return -d if d and value.startswith("-") else d


class TradeInput(StrictModel):
    asset_type: Literal["stock", "etf"] = "stock"
    industry: str = Field(default="", max_length=60)
    client_id: UUID
    trade_date: date
    trade_time: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}:[0-9]{2}$")
    market: Literal["SH","SZ","BJ"]
    code: str = Field(pattern=r"^[0-9]{6}$")
    name: str = Field(default="",max_length=150)
    side: Literal["opening","buy","sell"]
    quantity: int = Field(strict=True,gt=0,le=100_000_000)
    unit_price_cny: str = Field(max_length=24)
    fee_cny: str = Field(default="0",max_length=24)
    note: str = Field(default="",max_length=2000)

    @field_validator("trade_time")
    @classmethod
    def valid_time(cls, value):
        time.fromisoformat(value)
        return value

    @field_validator("unit_price_cny")
    @classmethod
    def valid_price(cls, value):
        d = cost_price(value)
        if d is None:
            raise ValueError("invalid decimal price")
        return format(d.quantize(PRICE), "f")

    @field_validator("fee_cny")
    @classmethod
    def valid_fee(cls, value):
        d = positive_decimal(value, Decimal("1000000000"), 2, allow_zero=True)
        if d is None:
            raise ValueError("invalid fee")
        return fmt(d)

    @model_validator(mode="after")
    def check_trade(self):
        if self.trade_date > datetime.now(SH).date():
            raise ValueError("future trade date")
        if self.side != "opening" and Decimal(self.unit_price_cny) <= 0:
            raise ValueError("trade price must be positive")
        if self.side == "opening" and (Decimal(self.fee_cny) != 0 or self.trade_time != "00:00:00"):
            raise ValueError("opening must be at midnight and include fees in opening cost")
        return self


class VoidInput(StrictModel):
    reason: str = Field(min_length=1,max_length=500)

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("reason required")
        return value.strip()


@dataclass
class Position:
    market: str
    code: str
    name: str = ""
    quantity: int = 0
    cost: Decimal = ZERO
    realized: Decimal = ZERO
    sold_cost: Decimal = ZERO
    fees: Decimal = ZERO
    entries: int = 0
    asset_type: str = "stock"
    industry: str = ""
    cycle_realized: Decimal = ZERO


def apply(position, row):
    side, qty = row["side"], row["quantity"]
    security = row.get("asset_type", "stock")
    if position.entries and security != position.asset_type:
        raise LedgerError("asset_type_conflict")
    position.asset_type = security
    if row.get("industry", "").strip():
        position.industry = row["industry"].strip()
    if not position.quantity:
        position.cycle_realized = ZERO
    gross = money(Decimal(row["unit_price_cny"]) * qty)
    fee = Decimal(row["fee_cny"])
    if side == "opening" and position.entries:
        raise LedgerError("opening_must_be_first")
    if side in ("opening","buy"):
        position.quantity += qty
        position.cost += gross + fee
    elif side == "sell":
        if qty > position.quantity:
            raise LedgerError("insufficient_shares")
        allocated = position.cost if qty == position.quantity else money(
            position.cost * Decimal(qty) / Decimal(position.quantity))
        position.cost -= allocated
        position.quantity -= qty
        position.sold_cost += allocated
        position.realized += gross - fee - allocated
        position.cycle_realized += gross - fee - allocated
    else:
        raise LedgerError("invalid_trade_side",422)
    position.fees += fee
    position.entries += 1
    if row["name"]:
        position.name = row["name"]


def replay(rows):
    positions = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for row in rows:
            key = row["market"],row["code"]
            if key not in positions:
                positions[key] = Position(*key)
            apply(positions[key],row)
    return positions


def active_rows(conn, market=None, code=None, through=None):
    stmt = select(trades).where(trades.c.voided_at.is_(None))
    if market is not None:
        stmt = stmt.where(trades.c.market==market,trades.c.code==code)
    if through is not None:
        stmt = stmt.where(trades.c.trade_date<=through)
    return conn.execute(stmt.order_by(*ORDER)).mappings()


def add_trade(engine, trade):
    data = trade.model_dump(mode="json")
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        existing = conn.execute(select(trades).where(trades.c.client_id==data["client_id"])).mappings().one_or_none()
        if existing:
            if any(existing[k] != data[k] for k in TRADE_FIELDS):
                raise LedgerError("client_id_conflict")
            return {"status":"duplicate","trade":dict(existing)}
        if trade.side != "opening":
            is_open = conn.execute(select(calendar.c.is_open).where(
                calendar.c.trade_date==data["trade_date"])).scalar_one_or_none()
            if is_open != 1:
                raise LedgerError("calendar_missing" if is_open is None else "market_closed",422)
        row_id = conn.execute(insert(trades).values(**data,
            created_at=datetime.now(timezone.utc).isoformat())).inserted_primary_key[0]
        replay(active_rows(conn,trade.market,trade.code))
        row=conn.execute(select(trades).where(trades.c.id==row_id)).mappings().one()
        return {"status":"created","trade":dict(row)}


def void_trade(engine, trade_id, reason):
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        row = conn.execute(select(trades).where(trades.c.id==trade_id)).mappings().one_or_none()
        if row is None:
            raise LedgerError("trade_not_found",404)
        if row["voided_at"] is not None:
            if row["void_reason"] != reason:
                raise LedgerError("already_voided")
            return {"status":"duplicate","id":trade_id}
        conn.execute(update(trades).where(trades.c.id==trade_id).values(
            voided_at=datetime.now(timezone.utc).isoformat(),void_reason=reason))
        replay(active_rows(conn,row["market"],row["code"]))
        return {"status":"voided","id":trade_id}


def list_trades(engine, limit, offset, symbol=None, include_voided=True):
    stmt=select(trades)
    if not include_voided:
        stmt=stmt.where(trades.c.voided_at.is_(None))
    if symbol:
        stmt=stmt.where(trades.c.market==symbol[0],trades.c.code==symbol[1])
    with engine.connect() as conn:
        rows=conn.execute(stmt.order_by(*(c.desc() for c in ORDER)).offset(offset).limit(limit+1)).mappings().all()
    return {"items":[dict(r) for r in rows[:limit]],"has_more":len(rows)>limit}


def exact_report_record(conn, day, version=None):
    if version is None:
        version = conn.execute(select(reports.c.latest_version).where(
            reports.c.trade_date == day, reports.c.report_type == "daily_market")).scalar_one_or_none()
    if version is None:
        return None, None, None
    row = conn.execute(select(versions.c.payload, versions.c.saved_at).where(
        versions.c.trade_date == day, versions.c.report_type == "daily_market",
        versions.c.version == version)).one_or_none()
    if row is None:
        return None, None, None
    return json.loads(row.payload), version, row.saved_at


def exact_report(conn, day, version=None):
    return exact_report_record(conn, day, version)[:2]


def verified_section(payload, section):
    if not payload:
        return False
    quality=payload.get("data_quality",{}).get(section,{})
    return quality.get("status")=="verified"


PRICE_FIELDS = ("open", "high", "low", "close")


def candle_problem(row):
    """A close-only quote is valid. Submitted OHLC must be complete and coherent."""
    if not any(row.get(k) is not None for k in PRICE_FIELDS[:3]):
        return None
    if any(row.get(k) is None or row[k] == "" for k in PRICE_FIELDS):
        return "incomplete_ohlc"
    prices = [positive_decimal(row[k], Decimal("1000000"), 4) for k in PRICE_FIELDS]
    opened, high, low, close = prices
    if None in prices or not (low <= opened <= high and low <= close <= high):
        return "invalid_ohlc"
    return None


def report_quotes(payload, day, explain=None, *, saved_at=None, include_portfolio=True, symbol=None):
    """Yield only eligible rows, shared by the chart, preflight and valuation."""
    if payload.get("report_type", "daily_market") not in ("post_market", "daily_market"):
        return
    close_ids = closing_sources(payload, day, saved_at=saved_at)
    for section in ("stock_daily", "portfolio_snapshot"):
        if section == "portfolio_snapshot" and not include_portfolio:
            continue
        evidence = RowEvidence(payload, section, day)
        if explain is None and evidence.status not in ("verified", "partial"):
            continue
        for index, row in enumerate(payload.get(section, [])):
            if symbol is not None and (row.get("market"), row.get("code")) != symbol:
                continue
            problems = evidence.problems(row, close_ids=close_ids)
            if not valid_symbol(row):
                problems.append("invalid_symbol")
            if row.get("price_basis") != "unadjusted":
                problems.append("invalid_basis")
            price = positive_decimal(row.get("close"), Decimal("1000000"), 4)
            if price is None:
                problems.append("invalid_close")
            # A position snapshot is evidence for its close, never for a candle.
            if section == "stock_daily" and (problem := candle_problem(row)):
                problems.append(problem)
            if problems:
                if explain:
                    for reason in problems:
                        explain(section, index, reason)
                continue
            values = {"close": format(price, ".4f")}
            if section == "stock_daily" and row.get("open") is not None:
                values.update({k: format(Decimal(str(row[k])), ".4f") for k in PRICE_FIELDS[:3]})
            if section == "stock_daily":
                volume, issue = report_volume(row)
                if issue and explain:
                    explain(section, index, *issue)
                if volume is not None:
                    values["volume"] = volume
            yield section, index, (row["market"], row["code"]), values


def closes(payload, day, *, explain=None, supplements=None, saved_at=None):
    """Use one decision for valuation and optional row-level quality explanations."""
    prices = {}
    if not payload:
        return prices
    accepted = []
    supplement_clashes = set()
    candle_values, volumes = {}, {}
    for section, index, key, values in report_quotes(payload, day, explain, saved_at=saved_at):
        prices.setdefault(key, set()).add(Decimal(values["close"]))
        if explain:
            accepted.append((section, index, key, values))
            if "open" in values:
                candles = candle_values.setdefault(key, {k: set() for k in PRICE_FIELDS[:3]})
                for k in candles:
                    candles[k].add(values[k])
            if "volume" in values:
                volumes.setdefault(key, set()).add(values["volume"])
            extra = supplements.get(key) if supplements else None
            if extra:
                fields = [k for k in values if extra.get(k) is not None and values[k] != extra[k]]
                if fields:
                    if "volume" in fields and payload[section][index].get("volume") is None:
                        fields[fields.index("volume")] = "volume_shares"
                    explain(section, index, "supplement_conflict", " / ".join(fields))
                    if "close" in fields:
                        supplement_clashes.add(key)
    # Equal observations count once. On conflict, neither source can be preferred.
    for section, index, key, values in accepted:
        if len(prices[key]) > 1:
            explain(section, index, "conflict")
        if "volume" in values and len(volumes[key]) > 1:
            field = "volume" if payload[section][index].get("volume") is not None else "volume_shares"
            explain(section, index, "volume_conflict", field)
        if "open" in values:
            conflicts = [k for k, readings in candle_values[key].items() if len(readings) > 1]
            if conflicts:
                explain(section, index, "ohlc_conflict", " / ".join(conflicts))
    for key in supplement_clashes:
        prices[key].add(Decimal(supplements[key]["close"]))
    return prices


def verified_closes(conn, payload, day, *, saved_at=None):
    prices = closes(payload, day, saved_at=saved_at)
    archived = set(prices)
    c = market_daily.c
    rows = conn.execute(select(market_daily).join_from(market_daily, calendar,
        calendar.c.trade_date == c.trade_date).where(c.trade_date == day, calendar.c.is_open == 1))
    for row in rows.mappings():
        values, _, _ = review_supplement(row)
        if values["close"] is not None:
            prices.setdefault((row["market"], row["code"]), set()).add(Decimal(values["close"]))
    return prices, archived


def share_count(value):
    if isinstance(value,bool):
        return None
    if isinstance(value,int):
        return value if 0<=value<=1_000_000_000_000 else None
    if isinstance(value,str) and re.fullmatch(r"[0-9]{1,13}",value):
        return share_count(int(value))
    return None


def archive_quantities(payload, *, saved_at=None):
    if not verified_section(payload,"portfolio_snapshot"):
        return None
    result={}
    day=payload.get("trade_date")
    evidence = RowEvidence(payload, "portfolio_snapshot", day, saved_at=saved_at)
    if not payload.get("portfolio_snapshot") and evidence.problems({}):
        return None
    for row in payload.get("portfolio_snapshot",[]):
        if not valid_symbol(row) or evidence.problems(row):
            return None
        key=row["market"],row["code"]
        qty=share_count(row.get("quantity"))
        if qty is None or key in result:
            return None
        result[key]=qty
    return result


def portfolio(engine, day, requested_version=None):
    with engine.connect() as conn:
        # Explicit read transaction makes ledger and report comparisons consistent.
        conn.exec_driver_sql("BEGIN")
        entries=list(active_rows(conn,through=day))
        positions=replay(entries)
        payload, version, saved_at = exact_report_record(conn, day, requested_version)
        if requested_version is not None and version is None:
            raise LedgerError("version_not_found",404)
        # A manual calendar correction must invalidate all valuations for this date,
        # including closes from reports that were valid at publication time.
        opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == day))
        calendar_status = {1: "open", 0: "closed"}.get(opened, "unknown")
        known, archived = verified_closes(conn, payload, day, saved_at=saved_at) if opened == 1 else ({}, set())
        archive=archive_quantities(payload, saved_at=saved_at) if opened == 1 else None
    rows=[]
    total_cost,total_realized,total_sold,total_fees=ZERO,ZERO,ZERO,ZERO
    market_value=ZERO
    valued=0
    with localcontext() as ctx:
        ctx.prec=50
        for key,p in sorted(positions.items()):
            total_cost+=p.cost
            total_realized+=p.realized
            total_sold+=p.sold_cost
            total_fees+=p.fees
            if not p.quantity:
                continue
            candidates=known.get(key,set())
            price=next(iter(candidates)) if len(candidates)==1 else None
            value=money(price*p.quantity) if price is not None else None
            if value is not None:
                valued+=1
                market_value+=value
            rows.append({"market":p.market,"code":p.code,"name":p.name,
                "asset_type":p.asset_type,"industry":p.industry,
                "net_unit_cost_cny":format(((p.cost-p.cycle_realized)/p.quantity).quantize(PRICE, rounding=ROUND_HALF_UP),"f"),
                "cycle_realized_cny":fmt(p.cycle_realized),
                "quantity":p.quantity,"cost_cny":fmt(p.cost),
                "average_cost_cny":format((p.cost/p.quantity).quantize(PRICE,rounding=ROUND_HALF_UP),"f"),
                "close":format(price,"f") if price is not None else None,
                "price_source": ("report" if key in archived else "supplement") if price is not None else None,
                "price_status":"verified" if price is not None else ("conflict" if len(candidates)>1 else "unavailable"),
                "market_value_cny":fmt(value) if value is not None else None,
                "unrealized_pnl_cny":fmt(value-p.cost) if value is not None else None,
                "realized_pnl_cny":fmt(p.realized)})
        has_ledger=bool(positions)
        complete=has_ledger and valued==len(rows)
        comparison=[]
        # Unknown archive and empty/uninitialized ledger are not zero holdings.
        if archive is not None and has_ledger:
            for key in sorted(set(positions)|set(archive)):
                quantity=positions[key].quantity if key in positions else 0
                dot_quantity=archive.get(key,0)
                if quantity or dot_quantity:
                    comparison.append({"market":key[0],"code":key[1],"ledger_quantity":quantity,
                        "archive_quantity":dot_quantity,"difference":quantity-dot_quantity,
                        "status":"matched" if quantity==dot_quantity else "different"})
        return {"as_of":day,"report_version":version,"ledger_initialized":has_ledger,
                "calendar_status": calendar_status,
                "valuation_date":day if complete and rows else None,
                "exposure":exposure(rows, market_value, complete),
                "intraday":intraday_matches(entries, day),
                "positions":rows,"valuation_coverage":{"priced":valued,"total":len(rows)},
                "totals":{"cost_cny":fmt(total_cost) if has_ledger else None,
                    "realized_pnl_cny":fmt(total_realized) if has_ledger else None,
                    "sold_cost_cny":fmt(total_sold) if has_ledger else None,
                    "fees_cny":fmt(total_fees) if has_ledger else None,
                    "realized_return_pct":format((total_realized/total_sold*100).quantize(CENT,rounding=ROUND_HALF_UP),"f") if total_sold>0 else None,
                    "total_pnl_cny":fmt(total_realized+market_value-total_cost) if complete else None,
                    "market_value_cny":fmt(market_value) if complete else None,
                    "unrealized_pnl_cny":fmt(market_value-total_cost) if complete else None},
                "archive_comparison":{"status":"available" if archive is not None and has_ledger else "unavailable",
                    "rows":comparison}}


def snapshot_history(engine, limit=200, through=None):
    """Summarize immutable, latest report snapshots; no account-return assumptions."""
    join=reports.join(versions,and_(reports.c.trade_date==versions.c.trade_date,
        reports.c.report_type==versions.c.report_type,reports.c.latest_version==versions.c.version))
    # Retain the archived amounts even when the current calendar no longer
    # supports a valuation. Consumers can exclude these dates from charts.
    join = join.outerjoin(calendar, calendar.c.trade_date == versions.c.trade_date)
    stmt=select(versions.c.trade_date,versions.c.version,versions.c.payload,versions.c.saved_at,
                calendar.c.is_open).select_from(join).where(versions.c.report_type=="daily_market")
    if through:
        stmt=stmt.where(versions.c.trade_date<=through)
    # Decode and discard each full report before reading the next one.
    result = []
    with engine.connect() as conn:
        for record in conn.execute(stmt.order_by(versions.c.trade_date.desc()).limit(limit)).mappings():
            item = snapshot_totals(json.loads(record["payload"]), record["trade_date"], record["version"],
                                   saved_at=record["saved_at"])
            item["calendar_status"] = {1: "open", 0: "closed"}.get(record["is_open"], "unknown")
            result.append(item)
    result.reverse()
    return result


def snapshot_totals(payload, day, version, *, saved_at=None):
    rows=payload.get("portfolio_snapshot",[])
    quantity=archive_quantities(payload, saved_at=saved_at)
    item={"trade_date":day,"version":version,
          "status":payload.get("data_quality",{}).get("portfolio_snapshot",{}).get("status","unverified"),
          "positions":len([q for q in quantity.values() if q>0]) if quantity is not None else None}
    # Old confirmations establish quantities, not the value of today's close.
    close_ids = closing_sources(payload, day, saved_at=saved_at)
    evidence = RowEvidence(payload, "portfolio_snapshot", day, saved_at=saved_at)
    valued = quantity is not None and not any(evidence.problems(row, close_ids=close_ids) for row in rows)
    for field in SNAPSHOT_AMOUNTS:
        values=[signed_amount(row.get(field)) for row in rows] if valued else None
        if values is not None and all(v is not None for v in values):
            if field=="market_value_cny" and any(v<0 for v in values):
                item[field]=None
            else:
                item[field]=fmt(sum(values,ZERO))
        else:
            item[field]=None
    return item


def exposure(rows, total, complete):
    """Only publish weights when every security has a same-day valuation."""
    def weight(value):
        return format((100 * value / total).quantize(CENT, rounding=ROUND_HALF_UP), "f")

    view = {"by_type": [], "by_industry": [], "top_one_pct": None, "top_three_pct": None}
    for row in rows:
        row["weight_pct"] = None
    if not complete or not total:
        return view
    amounts = [Decimal(r["market_value_cny"]) for r in rows]
    for row, amount in zip(rows, amounts):
        row["weight_pct"] = weight(amount)
    view["top_one_pct"] = weight(max(amounts))
    view["top_three_pct"] = weight(sum(sorted(amounts, reverse=True)[:3]))
    for key, dest in (("asset_type", "by_type"), ("industry", "by_industry")):
        groups = {}
        for row, amount in zip(rows, amounts):
            label = row[key] or "未分类"
            groups[label] = groups.get(label, ZERO) + amount
        view[dest] = [{"label": label, "market_value_cny": fmt(value), "weight_pct": weight(value)}
                      for label, value in sorted(groups.items(), key=lambda x: -x[1])]
    return view


def intraday_matches(entries, day):
    """Pair opposite fills FIFO by symbol for the selected day, allocating fees once."""
    queues, matches = {}, {}
    for row in entries:
        if row["trade_date"] != day or row["side"] == "opening":
            continue
        key = row["market"], row["code"]
        queue = queues.setdefault(key, deque())
        qty, side = row["quantity"], row["side"]
        price, fee = Decimal(row["unit_price_cny"]), Decimal(row["fee_cny"])
        while queue and queue[0]["side"] != side and qty:
            lot = queue[0]
            n = min(lot["qty"], qty)
            prior_fee = money(lot["fee"] * n / lot["qty"])
            this_fee = money(fee * n / qty)
            diff = price - lot["price"] if side == "sell" else lot["price"] - price
            pair = matches.setdefault((*key, lot["side"]), dict(market=key[0], code=key[1],
                first_side=lot["side"], quantity=0, spread=ZERO, fees=ZERO))
            pair["quantity"] += n
            pair["spread"] += diff * n
            pair["fees"] += this_fee + prior_fee
            qty -= n
            fee -= this_fee
            lot["fee"] -= prior_fee
            lot["qty"] -= n
            if not lot["qty"]:
                queue.popleft()
        if qty:
            queue.append(dict(side=side, qty=qty, price=price, fee=fee))
    items, total = [], ZERO
    for item in matches.values():
        fees = item.pop("fees")
        net = money(item.pop("spread")) - fees
        total += net
        items.append(dict(item, fee_cny=fmt(fees), net_spread_cny=fmt(net)))
    return {"trade_date": day, "items": items, "net_spread_cny": fmt(total) if items else None}
