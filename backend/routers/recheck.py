"""Read-only archive inventory and quality checks. Never replay a publication."""
import hashlib
import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, tuple_

from ..market_revision import market_revision
from ..db import calendar
from ..publication_center import template_targets
from ..report_quality import assess
from ..report_spaces import formal_reports, formal_versions, session_name, storage_key, test_marker
from ..schemas import ReportType
from .deps import AppContext, get_ctx, require_session
from .research_api import session_order

router = APIRouter()
SessionFilter = ReportType | Literal["all"]


def _scope(start_date: date | None = None, end_date: date | None = None, report_type: SessionFilter = "all"):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "invalid_date_range")
    r = formal_reports.c
    stmt = select(r.trade_date, r.report_type, r.latest_version)
    if report_type != "all":
        stmt = stmt.where(r.report_type == storage_key(report_type))
    if start_date:
        stmt = stmt.where(r.trade_date >= start_date.isoformat())
    if end_date:
        stmt = stmt.where(r.trade_date <= end_date.isoformat())
    return stmt.order_by(r.trade_date.desc(), session_order(r.report_type))


def _inventory(conn, scope, offset, limit):
    """Fingerprint the ordered immutable version keys, keeping only this page in memory.

    No server cursor or database lock survives between requests. New submissions,
    corrections and quarantines must invalidate an in-progress scan, even when
    they leave the count unchanged.
    """
    digest = hashlib.sha256(market_revision(conn).encode())
    keys = []
    total = 0
    # A manual calendar change alters historical eligibility without a new version.
    dated = scope.add_columns(calendar.c.is_open).outerjoin(
        calendar, calendar.c.trade_date == formal_reports.c.trade_date)
    for day, kind, version, opened in conn.execute(dated):
        digest.update(f"{day}/{kind}/{version}/{opened}\n".encode())
        if offset <= total < offset + limit:
            keys.append((day, kind, version))
        total += 1
    return keys, total, digest.hexdigest()


@router.get("/api/v1/report-recheck/index", dependencies=[Depends(require_session)])
def inventory(
    limit: int = Query(10, ge=1, le=50),
    offset: int = Query(0, ge=0, le=2147483647),
    scope=Depends(_scope),
    ctx: AppContext = Depends(get_ctx),
):
    with ctx.engine.connect() as conn:
        keys, total, snapshot = _inventory(conn, scope, offset, limit)
    return {"items": [{"trade_date": day, "report_type": session_name(kind), "version": version}
                      for day, kind, version in keys],
            "total": total, "snapshot": snapshot}


def _summary(payload, quality):
    # The per-row diagnostic arrays can be large. Retrieve these only on drill-down.
    summary = {key: quality[key] for key in ("session", "closing_archive", "counts", "modules",
                                            "statistics", "warnings")}
    summary["empty_modules"] = quality["targets"]["completeness"]["gaps"]
    return summary


@router.get("/api/v1/report-recheck", dependencies=[Depends(require_session)])
def recheck_reports(
    limit: int = Query(10, ge=1, le=20),
    offset: int = Query(0, ge=0, le=2147483647),
    snapshot: str | None = Query(None, pattern="^[a-f0-9]{64}$"),
    summary: bool = False,
    acceptance: bool = False,
    template_check: bool = False,
    scope=Depends(_scope),
    ctx: AppContext = Depends(get_ctx),
):
    v = formal_versions.c
    with ctx.engine.connect() as conn:
        # The version check and payload reads share one SQLite snapshot.
        conn.exec_driver_sql("BEGIN")
        if snapshot or acceptance:
            keys, total, current = _inventory(conn, scope, offset, limit)
            if snapshot and current != snapshot:
                raise HTTPException(409, "archive_changed")
            more = offset + limit < total
        else:
            rows = conn.execute(scope.offset(offset).limit(limit + 1)).all()
            keys = [tuple(row) for row in rows[:limit]]
            more = len(rows) > limit
        extra = {"snapshot": current} if acceptance else {}
        if not keys:
            return {"items": [], "more": False, **extra}
        reports = select(v.trade_date, v.report_type, v.version, v.payload, v.saved_at).where(
            tuple_(v.trade_date, v.report_type, v.version).in_(keys)
        )
        results = {}
        for day, kind, version, raw, saved_at in conn.execute(reports):
            try:
                payload = json.loads(raw)
                if (payload["trade_date"] != day or test_marker(payload)
                        or storage_key(payload.get("report_type", "daily_market")) != kind):
                    continue
                if acceptance or template_check:
                    check = assess(payload, conn, saved_at=saved_at, strict=True,
                                   targets=template_targets(session_name(kind)))
                else:
                    check = assess(payload, conn, saved_at=saved_at)
                if acceptance:
                    goals = check["targets"]
                    # A historical acceptance check is a current diagnosis,
                    # not a claim about which flags the original client used.
                    results[day, kind, version] = dict(
                        met=goals["met"] and not (check["warnings"] or check["exclusions"]),
                        warnings=len(check["warnings"]), exclusions=len(check["exclusions"]),
                        failed=[k for k, v in goals["rows"].items() if not v["met"]],
                        zero_usable=check["preflight"]["zero_usable"],
                        empty=len(goals["completeness"]["gaps"]),
                        verified=goals["verified"]["usable"])
                else:
                    results[day, kind, version] = _summary(payload, check) if summary else check
            except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
                # An unreadable old row must not block its neighbours or echo its content.
                continue

    items = []
    for day, kind, version in keys:
        quality = results.get((day, kind, version))
        items.append({"trade_date": day, "report_type": session_name(kind), "version": version,
                      "quality": quality, "error": None if quality else "report_unreadable"})
    return {"items": items, "more": more, **extra}
