"""Admin-only previews and one-time publication of user-provided reports."""
from fastapi import APIRouter, Depends, Path, Query
from pydantic import Field, StrictBool
from sqlalchemy import select, update

from .. import scheduled_reports as scheduler
from ..db import scheduled_reports as jobs
from ..portfolio import LedgerError
from ..schemas import DailyReport
from ..quality_targets import Targets
from .deps import AppContext, browser_write, get_ctx, require_session

router = APIRouter(prefix="/api/v1/scheduled-reports", dependencies=[Depends(require_session)])
writes = [Depends(browser_write)]


class SchedulePreview(Targets):
    require_clean: StrictBool = False
    report: DailyReport
    run_at: str = Field(min_length=16, max_length=25)
    timezone: str = Field(min_length=1, max_length=64)


class ScheduleConfirmation(SchedulePreview):
    confirmation: str = Field(min_length=1, max_length=512)


@router.get("")
def list_reports(offset: int = Query(0, ge=0, le=2147483647), ctx: AppContext = Depends(get_ctx)):
    c = jobs.c
    fields = (c.id, c.trade_date, c.report_type, c.run_at, c.status, c.created_at,
              c.attempts, c.next_attempt, c.last_error, c.finished_at, c.version, c.result)
    stmt = select(*fields).order_by(c.status.in_(scheduler.ACTIVE).desc(), c.id.desc()).offset(offset).limit(21)
    with ctx.engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return {"items": [dict(r) for r in rows[:20]], "more": len(rows) > 20, "now": scheduler.now(),
            "timezone": ctx.settings_store.snapshot().general.timezone}


@router.post("/preview", dependencies=writes)
def preview(body: SchedulePreview, ctx: AppContext = Depends(get_ctx)):
    return scheduler.prepare(ctx, body)


@router.post("", dependencies=writes)
def create(body: ScheduleConfirmation, ctx: AppContext = Depends(get_ctx)):
    return scheduler.prepare(ctx, body, body.confirmation)


@router.post("/{job_id}/cancel", dependencies=writes)
def cancel(job_id: int = Path(ge=1, le=9223372036854775807), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        stamp = scheduler.now()
        changed = conn.execute(update(jobs).where(
            jobs.c.id == job_id, jobs.c.status == "pending", jobs.c.run_at > stamp
        ).values(status="cancelled", payload=None, finished_at=stamp)).rowcount
    if not changed:
        raise LedgerError("schedule_not_cancellable")
    return {"id": job_id, "status": "cancelled"}
