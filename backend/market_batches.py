"""Grouped MCP inputs, explicit trading sessions and bounded backfill plans."""
from datetime import date, datetime, time, timedelta
from typing import Literal

from pydantic import Field, StrictBool, model_validator
from sqlalchemy import select

from .db import calendar
from .market_data import MarketBatch, Quote, Symbol, coverage_gaps
from .schemas import SH, StrictModel


class VerifiedBatch(StrictModel):
    provider: str = Field(min_length=1, max_length=120)
    tool: str = Field(min_length=1, max_length=120)
    acquired_at: datetime
    status: Literal["verified"]
    dry_run: StrictBool = True
    confirmation: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def require_preview(self):
        if not self.dry_run and not self.confirmation:
            raise ValueError("preview_required")
        return self


class Bar(StrictModel):
    trade_date: date
    close: str
    open: str | None = None
    high: str | None = None
    low: str | None = None
    volume: int | None = Field(None, strict=True, ge=0, le=10**15)


class Series(Symbol):
    price_basis: Literal["unadjusted"]
    bars: list[Bar] = Field(min_length=1, max_length=2000)


class PriceBatch(VerifiedBatch):
    series: list[Series] = Field(min_length=1, max_length=50)

    def normalized(self):
        if sum(len(s.bars) for s in self.series) > 2000:
            raise ValueError("too_many_bars")
        prices = [Quote(market=s.market, code=s.code, price_basis=s.price_basis,
                        **bar.model_dump()) for s in self.series for bar in s.bars]
        return MarketBatch(**self.model_dump(exclude={"series"}), prices=prices)


class Session(StrictModel):
    trade_date: date
    is_open: StrictBool


class ExplicitDays(StrictModel):
    sessions: list[Session] = Field(min_length=1, max_length=732)

    @model_validator(mode="after")
    def validate_dates(self):
        if len(self.expand()) != len(self.sessions) or any(
                not 1990 <= s.trade_date.year <= 2100 for s in self.sessions):
            raise ValueError("invalid_calendar_dates")
        return self

    def expand(self):
        return {s.trade_date.isoformat(): int(s.is_open) for s in self.sessions}


class SessionIngest(MarketBatch):
    calendar: ExplicitDays


class CalendarBatch(VerifiedBatch, ExplicitDays):
    """Never mark omitted days closed, even when an entire week is a holiday."""

    def normalized(self):
        return SessionIngest(**self.model_dump(exclude={"sessions"}),
                             calendar=ExplicitDays(sessions=self.sessions))


class BackfillPlan(StrictModel):
    start_date: date
    end_date: date
    symbols: list[Symbol] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def bounded(self):
        if (self.start_date.year < 1990 or not 0 <= (self.end_date - self.start_date).days < 366
                or len(set((s.market, s.code) for s in self.symbols)) != len(self.symbols)):
            raise ValueError("invalid_plan")
        return self


def calendar_gaps(conn, start, end):
    known = set(conn.scalars(select(calendar.c.trade_date).where(
        calendar.c.trade_date.between(start.isoformat(), end.isoformat()))))
    return [key for i in range((end - start).days + 1)
            if (key := (start + timedelta(days=i)).isoformat()) not in known]


def plan(conn, q, *, include_portfolio, now=None):
    now = now or datetime.now(SH)
    missing = calendar_gaps(conn, q.start_date, q.end_date)
    symbols = []
    for s in q.symbols:
        row = coverage_gaps(conn, s, q.start_date, q.end_date, now, include_portfolio=include_portfolio)
        items = row.pop("items")
        for reason in ("close_missing", "ohlc_missing", "price_conflict", "volume_conflict"):
            row[reason] = [item["trade_date"] for item in items if item["reason"] == reason]
        symbols.append(row)
    needed = sum(len(r["close_missing"]) + len(r["ohlc_missing"]) for r in symbols)
    conflicts = sum(len(set(r["price_conflict"]).union(r["volume_conflict"])) for r in symbols)
    total = sum(r["sessions"] for r in symbols)
    complete = sum(r["complete"] for r in symbols)
    waiting = (q.end_date == now.date() and now.time() < time(15)
               and conn.scalar(select(calendar.c.is_open).where(
                   calendar.c.trade_date == now.date().isoformat())) == 1)
    return {"calendar_missing": missing, "symbols": symbols, "quotes_needed": needed,
            "total": total, "complete": complete, "waiting": waiting,
            "conflicts": conflicts, "max_bars_per_batch": 2000,
            "next_step": "sync_trading_calendar" if missing else "sync_price_history" if needed
            else "review_conflicts" if conflicts else "await_close" if waiting
            else "no_sessions" if not total else "complete"}
