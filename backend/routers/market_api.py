"""Authenticated Web access to the same data used for MCP verification."""
from datetime import date, datetime, timedelta
from pydantic import Field, StrictBool
from ..schemas import SH, StrictModel

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from typing import Annotated
from sqlalchemy import select, func

from .. import admin_history
from ..calendar_evidence import valid_record
from ..db import calendar, calendar_sources, market_daily, market_tasks
from ..market_tasks import describe, progress, save_scope
from ..market_batches import BackfillPlan, CalendarBatch, PriceBatch, calendar_gaps, plan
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


@router.post("/calendar/evidence", dependencies=[Depends(browser_write)])
def attach_calendar_sources(batch: CalendarBatch, correct_invalid: bool = False, ctx: AppContext = Depends(get_ctx)):
    """Attach provenance only. Never infer, create or change trading sessions."""
    import hashlib
    import json
    try:
        normalized = batch.normalized()
    except ValueError:
        raise HTTPException(422, "validation_failed") from None
    proposed = normalized.calendar.expand()
    if correct_invalid and len(proposed) > 90:
        raise HTTPException(422, "correction_batch_too_large")
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if batch.dry_run else "BEGIN IMMEDIATE")
        c, s = calendar.c, calendar_sources.c
        known = dict(conn.execute(select(c.trade_date, c.is_open).where(c.trade_date.in_(proposed.keys()))).all())
        existing = {row["trade_date"]: dict(row) for row in conn.execute(
            select(calendar_sources).where(s.trade_date.in_(proposed.keys()))).mappings()}
        conflicts = [d for d, value in proposed.items() if known.get(d) != value]
        eligible = sorted(d for d in proposed if d not in existing and d not in conflicts)
        corrections = []
        if correct_invalid:
            # Correction is intentionally separate from the additive endpoint.
            # Reject mixed batches, including races in which an administrator fixed a row.
            eligible = []
            corrections = sorted(d for d in proposed if d in existing
                                 and not valid_record(existing[d]) and d not in conflicts)
            conflicts = sorted(set(proposed).difference(corrections))
        state = [batch.model_dump(mode="json", exclude={"dry_run", "confirmation"}),
                 correct_invalid, eligible, conflicts, existing]
        token = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
        ready = bool((eligible or corrections) and not conflicts)
        before = [existing[d] for d in corrections]
        if not batch.dry_run:
            if not ready or token != batch.confirmation:
                raise HTTPException(409, "market_preview_changed")
            source = dict(provider=batch.provider.strip(), tool=batch.tool.strip(),
                          acquired_at=batch.acquired_at.isoformat(), actor="web")
            if corrections:
                conn.execute(calendar_sources.update().where(s.trade_date.in_(corrections)).values(**source))
                admin_history.append(conn, "calendar_correction", dict(before=before, after=source), limit=20)
            else:
                conn.execute(calendar_sources.insert(), [dict(trade_date=d, **source) for d in eligible])
        return {"calendar_added": 0, "sources_added": len(eligible), "calendar_conflicts": conflicts,
                "corrections": before, "confirmation": token if batch.dry_run and ready else None}


@router.get("/calendar/corrections")
def calendar_corrections(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return {"entries": admin_history.recent(conn, "calendar_correction")}


@router.get("/calendar/gaps")
def upcoming(days: int = Query(90, ge=1, le=366), year: int | None = Query(None, ge=1990, le=2100),
             evidence: bool = False, ctx: AppContext = Depends(get_ctx)):
    start = datetime.now(SH).date() + timedelta(days=1)
    end = start + timedelta(days=days - 1)
    if year is not None:
        start, end = date(year, 1, 1), date(year, 12, 31)
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        result = {"start_date": start, "end_date": end, "missing": calendar_gaps(conn, start, end)}
        if evidence:
            c, s = calendar.c, calendar_sources.c
            stmt = select(c.trade_date, c.is_open, s.provider, s.tool, s.acquired_at).select_from(
                calendar.outerjoin(calendar_sources, c.trade_date == s.trade_date)
            ).where(c.trade_date.between(start.isoformat(), end.isoformat())).order_by(c.trade_date)
            result["sources"] = [dict(row) for row in conn.execute(stmt).mappings()]
        return result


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


@router.post("/tasks/preview", dependencies=[Depends(browser_write)])
def preview_task(scope: BackfillPlan, ctx: AppContext = Depends(get_ctx)):
    now = datetime.now(SH)
    if scope.end_date > now.date():
        raise HTTPException(422, "invalid_range")
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return {"start_date": scope.start_date, "end_date": scope.end_date,
                **plan(conn, scope, include_portfolio=True, now=now)}


@router.post("/tasks", dependencies=[Depends(browser_write)])
def add_task(scope: BackfillPlan, ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        return save_scope(conn, scope)


@router.get("/tasks")
def tasks(archived: bool = False, offset: int = Query(0, ge=0, le=2147483647),
          ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        rows = conn.execute(select(market_tasks).where(market_tasks.c.archived == int(archived))
                            .order_by(market_tasks.c.id.desc()).offset(offset).limit(11)).all()
        return {"items": [describe(r) for r in rows[:10]], "more": len(rows) > 10}


TaskId = Annotated[int, Path(ge=1, le=9223372036854775807)]


@router.get("/tasks/{task_id}")
def task_status(task_id: TaskId, ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return progress(conn, task_id)


class TaskState(StrictModel):
    archived: StrictBool


@router.put("/tasks/{task_id}", dependencies=[Depends(browser_write)])
def set_task_status(task_id: TaskId, state: TaskState, ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.begin() as conn:
        result = conn.execute(market_tasks.update().where(
            market_tasks.c.id == task_id).values(archived=int(state.archived)))
        if not result.rowcount:
            raise HTTPException(404, "task_missing")
        return {"id": task_id, "archived": state.archived}


@router.post("/tasks/{task_id}/prices", dependencies=[Depends(browser_write)])
def task_prices(task_id: TaskId, batch: PriceBatch, ctx: AppContext = Depends(get_ctx)):
    try:
        payload = batch.normalized()
    except ValueError:
        raise HTTPException(422, "validation_failed") from None
    return ingest(ctx.engine, payload, "web", task_id=task_id)
