"""Calendar and raw daily-bar ingestion. Never fetch data or rewrite reports."""
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool, field_validator, model_validator
from sqlalchemy import bindparam, insert, select, tuple_, update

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
    confirmation: str | None = Field(None, pattern=r'^[a-f0-9]{64}$')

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


def existing_quotes(conn, quotes):
    # Three bindings per key. Stay below SQLite's legacy 999-variable limit.
    keys = [(q.market, q.code, q.trade_date.isoformat()) for q in quotes]
    identity = tuple_(daily.c.market, daily.c.code, daily.c.trade_date)
    rows = {}
    for offset in range(0, len(keys), 300):
        stmt = select(daily).where(identity.in_(keys[offset:offset + 300]))
        for row in conn.execute(stmt).mappings():
            rows[row["market"], row["code"], row["trade_date"]] = row
    return rows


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
        existing = existing_quotes(conn, batch.prices)
        for quote in batch.prices:
            ds = quote.trade_date.isoformat()
            if known.get(ds) != 1:
                raise LedgerError("market_closed" if ds in known else "calendar_missing")
            values = quote.model_dump(mode="json", exclude={"price_basis"})
            key = (quote.market, quote.code, ds)
            row = existing.get(key)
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
                # Supply a uniform shape so all enrichments share one executemany.
                upgrades.append({"k_market": key[0], "k_code": key[1], "k_date": ds,
                    **{k: missing.get(k, row[k]) for k in ("open", "high", "low", "volume")}})
        # Confirm the exact preview under the same lock that protects the write.
        # Clients predating preview confirmations retain idempotent direct sync.
        plan = [batch.model_dump(mode="json", exclude={"dry_run", "confirmation"}),
                additions, conflicts, bars, upgrades]
        confirmation = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if not batch.dry_run:
            if batch.confirmation is not None and confirmation != batch.confirmation:
                raise LedgerError("market_preview_changed", 409)
            if additions:
                conn.execute(insert(calendar), additions)
                conn.execute(insert(calendar_sources), [dict(trade_date=d["trade_date"], **meta) for d in additions])
            if bars:
                conn.execute(insert(daily), bars)
            if upgrades:
                stmt = update(daily).where(daily.c.market == bindparam("k_market"),
                    daily.c.code == bindparam("k_code"), daily.c.trade_date == bindparam("k_date"))
                conn.execute(stmt.values(**meta), upgrades)
    changed = additions or bars or upgrades
    preview = {"confirmation": confirmation} if batch.dry_run else {}
    return {**preview, "status": "preview" if batch.dry_run else "saved" if changed else "duplicate",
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


def gaps(query, observation_result):
    """Return just the next blocking dates and due quotes on this page."""
    missing, conflicts, unknown = set(), set(), set()

    def collect(item, day, status):
        key = (day, item["market"], item["code"])
        if status in ("price_missing", "target_price_missing"):
            missing.add(key)
        elif status in ("price_conflict", "target_price_conflict"):
            conflicts.add(key)

    for item in observation_result["items"]:
        if not item["code"]:
            continue
        condition = item.get("condition_check")
        if condition:
            gap = condition.get("missing_date")
            if gap and condition["status"] in ("calendar_missing", "triggered"):
                unknown.add(gap)
            elif gap:
                collect(item, gap, condition["status"])
            results = condition.get("results", {})
        else:
            if item["missing_calendar_date"]:
                unknown.add(item["missing_calendar_date"])
            collect(item, item["origin_date"], item["base_price_status"])
            results = item["results"]
        for outcome in results.values():
            collect(item, outcome["target_date"], outcome["status"])

    def quotes(values):
        return [dict(trade_date=d, market=m, code=c) for d, m, c in sorted(values)]

    return {"unknown_dates": sorted(unknown), "missing_quotes": quotes(missing),
            "conflicting_quotes": quotes(conflicts), "has_more": observation_result["has_more"],
            "offset": query.offset, "limit": query.limit}


def chart(conn, symbol, limit, end, *, start='1990-01-01'):
    """Select exact daily closes without inventing intraday extremes or filling missing sessions."""
    from pydantic import ValidationError
    from sqlalchemy import and_
    from .db import stock_refs
    from .report_spaces import live_reports as reports, live_versions as versions
    from .report_values import RowEvidence

    dates = list(conn.scalars(select(calendar.c.trade_date).where(
        calendar.c.is_open == 1, calendar.c.trade_date.between(start, end)).order_by(calendar.c.trade_date.desc()).limit(limit)))
    if not dates:
        return {"items": [], "conflicts": [], "price_basis": "unadjusted"}
    candidates = {d: [] for d in dates}
    stmt = select(daily).where(daily.c.market == symbol.market, daily.c.code == symbol.code,
                               daily.c.trade_date.in_(dates))
    for row in conn.execute(stmt).mappings():
        candidates[row["trade_date"]].append(dict(source="supplement",
            **{k:row[k] for k in ("open","high","low","close","volume")}))
    v, r, ref = versions.c, reports.c, stock_refs.c
    stmt = select(v.trade_date,v.version,v.payload).join_from(versions,reports,and_(
        v.report_type == r.report_type, v.trade_date == r.trade_date, v.version == r.latest_version
    )).where(v.trade_date.in_(dates), select(ref.code).where(
        ref.market == symbol.market, ref.code == symbol.code, ref.trade_date == v.trade_date,
        ref.report_type == v.report_type, ref.version == v.version, ref.section.in_(("stock_daily", "portfolio_snapshot"))).exists())
    for day, version, raw in conn.execute(stmt):
        report = json.loads(raw)
        # Match the sources used by portfolio valuation and observation scoring.
        # A snapshot may supply a close, never derive a daily candle from its holdings fields.
        snapshot = RowEvidence(report, "portfolio_snapshot", day)
        for row in report["portfolio_snapshot"]:
            if (row.get("market") == symbol.market and row.get("code") == symbol.code
                    and not snapshot.problems(row) and row.get("price_basis") == "unadjusted"):
                close = positive_decimal(row.get("close"), Decimal("1000000"), 4)
                if close is not None:
                    candidates[day].append(dict(source="report", version=version, close=format(close, ".4f"),
                                                open=None, high=None, low=None, volume=None))
        evidence = RowEvidence(report, "stock_daily", day)
        for row in report["stock_daily"]:
            if (row.get("market") != symbol.market or row.get("code") != symbol.code
                    or row.get("price_basis") != "unadjusted" or evidence.problems(row)):
                continue
            values = {k:str(row[k]) for k in ("open","high","low","close") if row.get(k) is not None}
            try:
                quote = Quote(**symbol.model_dump(),trade_date=day,price_basis="unadjusted",**values)
            except ValidationError:
                price = positive_decimal(row.get("close"), Decimal("1000000"),4)
                if price is None:
                    continue
                quote = Quote(**symbol.model_dump(),trade_date=day,price_basis="unadjusted",close=str(price))
            candidates[day].append(dict(source="report",version=version,
                **quote.model_dump(include={"open","high","low","close","volume"})))
    conflicts, result = [], []
    for ds in reversed(dates):
        bars = candidates[ds]
        if any(len({b[k] for b in bars if b[k] is not None}) > 1 for k in ("open","high","low","close")):
            conflicts.append(ds)
            bars = []
        best = max(bars, key=lambda b: b["open"] is not None, default=None)
        if best and best.get("volume") is None:
            best["volume"] = next((b["volume"] for b in bars if b.get("volume") is not None), None)
        result.append({"trade_date":ds, "bar":best})
    return {"items":result, "conflicts":conflicts, "price_basis":"unadjusted"}


def coverage_gaps(conn, symbol, start, end, now):
    """Read calendar and candles in one snapshot. Never infer market holidays."""
    if start.year < 1990 or end > now.date() or not 0 <= (end - start).days < 366:
        raise LedgerError("invalid_range", 422)
    known = dict(conn.execute(select(calendar).where(
        calendar.c.trade_date.between(start.isoformat(), end.isoformat()))).all())
    result = chart(conn, symbol, 366, end.isoformat(), start=start.isoformat())
    bars = {item["trade_date"]: item["bar"] for item in result["items"]}
    conflicts = set(result["conflicts"])
    gaps = []
    sessions = complete = 0
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        key = day.isoformat()
        if key not in known:
            gaps.append({"trade_date": key, "reason": "calendar_missing"})
            continue
        if not known[key] or (day == now.date() and now.time() < time(15)):
            continue
        sessions += 1
        if key in conflicts:
            reason = "price_conflict"
        elif not bars.get(key):
            reason = "close_missing"
        elif bars[key]["open"] is None:
            reason = "ohlc_missing"
        else:
            complete += 1
            continue
        gaps.append({"trade_date": key, "reason": reason})
    return {**symbol.model_dump(), "start_date": start.isoformat(), "end_date": end.isoformat(),
            "sessions": sessions, "complete": complete, "items": gaps}
