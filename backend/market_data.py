"""Calendar and raw daily-bar ingestion. Never fetch data or rewrite reports."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool, field_validator, model_validator
from sqlalchemy import insert, select, update

from .db import calendar, calendar_sources, market_daily as daily
from .portfolio import LedgerError, positive_decimal
from .schemas import SH, StrictModel


class CalendarRange(StrictModel):
    start_date: date
    end_date: date
    coverage: Literal["complete"]
    open_dates: list[date] = Field(min_length=1, max_length=732)

    @model_validator(mode="after")
    def bounded(self):
        if (not 0 <= (self.end_date - self.start_date).days <= 731 or self.start_date.year < 1990
                or self.end_date.year > 2100 or len(set(self.open_dates)) != len(self.open_dates)
                or not all(self.start_date <= day <= self.end_date for day in self.open_dates)):
            raise ValueError("invalid_calendar_range")
        return self

    def expand(self):
        opened = set(self.open_dates)
        days = (self.start_date + timedelta(days=i) for i in range((self.end_date - self.start_date).days + 1))
        return {day.isoformat(): int(day in opened) for day in days}


class Symbol(StrictModel):
    market: Literal["SH", "SZ", "BJ"]
    code: str = Field(pattern=r"^[0-9]{6}$")


class Quote(Symbol):
    trade_date: date
    price_basis: Literal["unadjusted"]
    close: str
    open: str | None = None
    high: str | None = None
    low: str | None = None
    volume: int | None = Field(None, strict=True, ge=0, le=10**15, description="Shares or fund units, not lots")

    @field_validator("open", "high", "low", "close")
    @classmethod
    def normalized(cls, value):
        if value is None:
            return None
        price = positive_decimal(value, Decimal("1000000"), 4)
        if price is None:
            raise ValueError("invalid_price")
        return format(price, ".4f")

    @model_validator(mode="after")
    def candle(self):
        if any(v is not None for v in (self.open, self.high, self.low)):
            if not all((self.open, self.high, self.low)) or not all(
                    Decimal(self.low) <= Decimal(x) <= Decimal(self.high) for x in (self.open, self.close)):
                raise ValueError("invalid_ohlc")
        return self


class MarketBatch(StrictModel):
    provider: str = Field(min_length=1, max_length=120)
    tool: str = Field(min_length=1, max_length=120)
    acquired_at: datetime
    status: Literal["verified"]
    calendar: CalendarRange | None = None
    prices: list[Quote] = Field(default_factory=list, max_length=2000)
    dry_run: StrictBool = True

    @model_validator(mode="after")
    def verified(self):
        if (not self.provider.strip() or not self.tool.strip() or self.acquired_at.utcoffset() is None
                or self.acquired_at > datetime.now(SH) or not (self.prices or self.calendar)):
            raise ValueError("missing_verified_data")
        if len({(p.market, p.code, p.trade_date) for p in self.prices}) != len(self.prices):
            raise ValueError("duplicate_price")
        if any(datetime.combine(p.trade_date, time(15), SH) > self.acquired_at for p in self.prices):
            raise ValueError("incomplete_session")
        return self


class History(Symbol):
    start_date: date | None = None
    end_date: date | None = None
    limit: int = Field(120, strict=True, ge=1, le=500)
    offset: int = Field(0, strict=True, ge=0, le=1_000_000)


def ingest(engine, batch, actor):
    days = batch.calendar.expand() if batch.calendar else {}
    meta = dict(provider=batch.provider.strip(), tool=batch.tool.strip(),
                acquired_at=batch.acquired_at.isoformat(), actor=actor)
    conflicts, additions, bars, upgrades = [], [], [], []
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if batch.dry_run else "BEGIN IMMEDIATE")
        dates = set(days) | {p.trade_date.isoformat() for p in batch.prices}
        known = dict(conn.execute(select(calendar).where(
            calendar.c.trade_date.between(min(dates), max(dates)))).all())
        for ds, opened in days.items():
            if ds not in known:
                additions.append(dict(trade_date=ds, is_open=opened))
                known[ds] = opened
            elif known[ds] != opened:
                # Explicit manual decisions always win. Never replace an existing session.
                conflicts.append(ds)
        for quote in batch.prices:
            ds = quote.trade_date.isoformat()
            if known.get(ds) != 1:
                raise LedgerError("market_closed" if ds in known else "calendar_missing")
            values = quote.model_dump(mode="json", exclude={"price_basis"})
            key = (quote.market, quote.code, ds)
            where = (daily.c.market == key[0], daily.c.code == key[1], daily.c.trade_date == ds)
            row = conn.execute(select(daily).where(*where)).mappings().first()
            if not row:
                bars.append({**values, **meta})
                continue
            missing = {}
            for field in ("close", "open", "high", "low", "volume"):
                if values[field] is not None and values[field] != row[field]:
                    if row[field] is not None:
                        raise LedgerError("price_conflict")
                    missing[field] = values[field]
            if missing:
                upgrades.append((where, missing))
        if not batch.dry_run:
            if additions:
                conn.execute(insert(calendar), additions)
                conn.execute(insert(calendar_sources), [dict(trade_date=d["trade_date"], **meta) for d in additions])
            if bars:
                conn.execute(insert(daily), bars)
            for where, missing in upgrades:
                conn.execute(update(daily).where(*where).values(**missing, **meta))
    changed = additions or bars or upgrades
    return {"status": "preview" if batch.dry_run else "saved" if changed else "duplicate",
            "calendar_added": len(additions), "calendar_conflicts": conflicts,
            "prices_added": len(bars), "prices_enriched": len(upgrades),
            "prices_unchanged": len(batch.prices) - len(bars) - len(upgrades)}


def history(conn, q):
    if q.start_date and q.end_date and q.start_date > q.end_date:
        raise LedgerError("invalid_range", 422)
    c = daily.c
    stmt = select(*(col for col in c if col.name != "actor")).join_from(daily, calendar,
        calendar.c.trade_date == c.trade_date).where(
            c.market == q.market, c.code == q.code, calendar.c.is_open == 1)
    if q.start_date:
        stmt = stmt.where(c.trade_date >= q.start_date.isoformat())
    if q.end_date:
        stmt = stmt.where(c.trade_date <= q.end_date.isoformat())
    rows = conn.execute(stmt.order_by(c.trade_date.desc()).offset(q.offset).limit(q.limit+1)).mappings().all()
    return {"items": [dict(row) for row in reversed(rows[:q.limit])], "price_basis": "unadjusted",
            "has_more": len(rows) > q.limit, "offset": q.offset, "limit": q.limit}


def gaps(conn, query, observation_result):
    # Only disclose dates and symbols of authorized research, never include holdings.
    required = set()
    for item in observation_result["items"]:
        if not item["code"]:
            continue
        if item["base_price_status"] == "price_missing":
            required.add((item["origin_date"], item["market"], item["code"]))
        condition = item.get("condition_check", {})
        if condition.get("status") == "price_missing":
            required.add((condition["missing_date"], item["market"], item["code"]))
        for outcome in (*item["results"].values(), *condition.get("results", {}).values()):
            if outcome["status"] == "target_price_missing":
                required.add((outcome["target_date"], item["market"], item["code"]))
    start = date.fromisoformat(observation_result["start_date"])
    end = min(date.fromisoformat(observation_result["end_date"]) + timedelta(days=366),
              date.fromisoformat(observation_result["effective_as_of"]))
    known = set(conn.scalars(select(calendar.c.trade_date).where(
        calendar.c.trade_date.between(start.isoformat(), end.isoformat()))))
    days = [(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)]
    return {"unknown_dates": [day for day in days if day not in known],
            "missing_quotes": [dict(trade_date=d, market=m, code=c) for d, m, c in sorted(required)],
            "has_more": observation_result["has_more"], "offset": query.offset, "limit": query.limit}
