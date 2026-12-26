"""Recompute quality from formal archive payloads without replaying publication."""
import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, tuple_

from ..report_quality import assess
from ..report_spaces import formal_reports, formal_versions, session_name, storage_key, test_marker
from ..schemas import ReportType
from .deps import AppContext, get_ctx, require_session
from .research_api import session_order

router = APIRouter()


@router.get("/api/v1/report-recheck", dependencies=[Depends(require_session)])
def recheck_reports(
    start_date: date | None = None,
    end_date: date | None = None,
    report_type: ReportType | Literal["all"] = "all",
    limit: int = Query(10, ge=1, le=20),
    offset: int = Query(0, ge=0, le=2147483647),
    ctx: AppContext = Depends(get_ctx),
):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "invalid_date_range")
    r, v = formal_reports.c, formal_versions.c
    stmt = select(r.trade_date, r.report_type, r.latest_version)
    if report_type != "all":
        stmt = stmt.where(r.report_type == storage_key(report_type))
    if start_date:
        stmt = stmt.where(r.trade_date >= start_date.isoformat())
    if end_date:
        stmt = stmt.where(r.trade_date <= end_date.isoformat())
    stmt = stmt.order_by(r.trade_date.desc(), session_order(r.report_type)).offset(offset).limit(limit + 1)

    with ctx.engine.connect() as conn:
        # Page the small index first. Keep both reads in one SQLite snapshot, and
        # process one report at a time instead of sorting or buffering large JSON.
        conn.exec_driver_sql("BEGIN")
        rows = conn.execute(stmt).all()
        keys = [tuple(row) for row in rows[:limit]]
        if not keys:
            return {"items": [], "more": False}
        reports = select(v.trade_date, v.report_type, v.version, v.payload).where(
            tuple_(v.trade_date, v.report_type, v.version).in_(keys)
        )
        results = {}
        for day, kind, version, raw in conn.execute(reports):
            try:
                payload = json.loads(raw)
                if (payload["trade_date"] != day or test_marker(payload)
                        or storage_key(payload.get("report_type", "daily_market")) != kind):
                    continue
                results[day, kind, version] = assess(payload)
            except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
                # An unreadable old row must not block its neighbours or echo its content.
                continue

    items = []
    for day, kind, version in keys:
        quality = results.get((day, kind, version))
        items.append({"trade_date": day, "report_type": session_name(kind), "version": version,
                      "quality": quality, "error": None if quality else "report_unreadable"})
    return {"items": items, "more": len(rows) > limit}
