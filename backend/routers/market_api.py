"""Authenticated Web access to the same data used for MCP verification."""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func

from ..db import calendar_sources, market_daily
from ..market_data import MarketBatch, History, ingest, history
from .deps import AppContext, browser_write, get_ctx, require_session

router = APIRouter(prefix="/api/v1/market", dependencies=[Depends(require_session)])


@router.post("/sync", dependencies=[Depends(browser_write)])
def upload(batch: MarketBatch, ctx: AppContext = Depends(get_ctx)):
    return ingest(ctx.engine, batch, "web")


@router.get("/status")
def status(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return {key: dict(conn.execute(select(func.count().label("count"),
                    func.max(table.c.trade_date).label("last_day")).select_from(table)).mappings().one())
                for key, table in (("calendar", calendar_sources), ("prices", market_daily))}


@router.get("/history")
def candles(q: History = Query(), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return history(conn, q)
