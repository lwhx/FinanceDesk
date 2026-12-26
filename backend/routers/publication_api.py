"""Authenticated publication timeline, plan settings and explicit notification retry."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from ..publication_center import publications
from ..publication_delivery import retry_report
from ..publication_plans import PlansUpdate, update_plans
from ..publication_wizard import Wizard, WizardCommit, configure
from ..schemas import StrictModel
from .deps import AppContext, browser_write, get_ctx, require_session

router = APIRouter()


@router.get("/api/v1/publications", dependencies=[Depends(require_session)])
def publication_overview(end_date: date | None = None, days: int = Query(14, ge=1, le=31),
                         diagnostics: bool = False, ctx: AppContext = Depends(get_ctx)):
    worker_running = bool(ctx.monitor.thread and ctx.monitor.thread.is_alive())
    result = publications(ctx.engine, ctx.settings_store.snapshot(), end_date, days,
                          diagnostics=diagnostics, worker_running=worker_running)
    result["worker_running"] = worker_running
    return result


@router.post("/api/v1/publications/plans", dependencies=[Depends(require_session), Depends(browser_write)])
def set_plans(body: PlansUpdate, ctx: AppContext = Depends(get_ctx)):
    return update_plans(ctx.engine, body)


@router.post("/api/v1/publications/wizard/preview", dependencies=[Depends(require_session), Depends(browser_write)])
def preview_wizard(body: Wizard, ctx: AppContext = Depends(get_ctx)):
    return configure(ctx.settings_store, body, preview=True)


@router.post("/api/v1/publications/wizard", dependencies=[Depends(require_session), Depends(browser_write)])
def save_wizard(body: WizardCommit, ctx: AppContext = Depends(get_ctx)):
    return configure(ctx.settings_store, body, preview=False)


class RetryNotice(StrictModel):
    id: int = Field(strict=True, gt=0, le=9223372036854775807)
    trade_date: date
    report_type: Literal["pre_market", "intraday", "post_market"]
    version: int = Field(strict=True, gt=0, le=2147483647)


@router.post("/api/v1/publications/retry", dependencies=[Depends(require_session), Depends(browser_write)])
def retry(body: RetryNotice, ctx: AppContext = Depends(get_ctx)):
    return retry_report(ctx, body)
