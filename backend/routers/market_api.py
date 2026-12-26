"""Authenticated Web access to the same data used for MCP verification."""
from datetime import date, datetime, timedelta
from pydantic import Field
from ..schemas import SH

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func

from ..db import calendar_sources, market_daily
from ..market_batches import CalendarBatch, calendar_gaps
from ..market_data import Symbol, chart, coverage_gaps, MarketBatch, History, ingest, history
from .deps import AppContext, browser_write, get_ctx, require_session

router = APIRouter(prefix="/api/v1/market", dependencies=[Depends(require_session)])


@router.post("/sync", dependencies=[Depends(browser_write)])
def upload(batch: MarketBatch, ctx: AppContext = Depends(get_ctx)):
    return ingest(ctx.engine, batch, "web")


@router.post("/calendar/sync", dependencies=[Depends(browser_write)])
def upload_calendar(batch: CalendarBatch, ctx: AppContext = Depends(get_ctx)):
    try:
        normalized = batch.normalized()
    except ValueError:
        raise HTTPException(422, "validation_failed") from None
    return ingest(ctx.engine, normalized, "web")


@router.get("/calendar/gaps")
def upcoming(days: int = Query(90, ge=1, le=366), ctx: AppContext = Depends(get_ctx)):
    start = datetime.now(SH).date() + timedelta(days=1)
    end = start + timedelta(days=days - 1)
    with ctx.engine.connect() as conn:
        return {"start_date": start, "end_date": end, "missing": calendar_gaps(conn, start, end)}


@router.get("/status")
def status(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return {key: dict(conn.execute(select(func.count().label("count"),
                    func.max(table.c.trade_date).label("last_day")).select_from(table)).mappings().one())
                for key, table in (("calendar", calendar_sources), ("prices", market_daily))}


class ArchiveQuery(History):
    limit: int = Field(default=120, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=1_000_000)


@router.get("/history")
def candles(q: ArchiveQuery = Query(), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return history(conn, q)


class ChartQuery(Symbol):
    end_date: date | None = None
    limit: int = Field(default=120, ge=5, le=500)


@router.get("/chart")
def prices(q: ChartQuery = Query(), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return chart(conn, Symbol(market=q.market,code=q.code), q.limit,
                     min(q.end_date or datetime.now(SH).date(),datetime.now(SH).date()).isoformat())


class GapQuery(Symbol):
    start_date: date
    end_date: date


@router.get("/gaps")
def gap_list(q: GapQuery = Query(), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return coverage_gaps(conn, Symbol(market=q.market, code=q.code),
                             q.start_date, q.end_date, datetime.now(SH))
