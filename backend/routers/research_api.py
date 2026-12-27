"""日报归档、内部 MCP 投递、股票索引、交易账本、观点验证、周月报与回测路由。"""
import json
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, StrictBool
from ..market_revision import mark_market_changed
from ..quality_targets import Targets
from sqlalchemy import delete, and_, case, func, select, tuple_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError

from ..archive import publish
from ..evidence_draft import EvidenceSelection, prepare
from ..backtest import (
    PortfolioRun,
    simulate_portfolio,
    CSVInput,
    DatasetInput,
    RunInput,
    dataset_list,
    import_dataset,
    parse_csv,
    run_backtest,
    run_detail,
    run_list,
)
from ..db import calendar_sources, calendar, logs, mcp_tokens, reports as all_reports, stock_refs, versions as all_versions
from ..report_quality import assess
from ..report_repairs import RepairCheck, RepairConfirmation, RepairDraft
from ..report_spaces import (LIVE, SESSIONS, formal_reports as reports, formal_versions as versions,
                             inspect_pending, migrate, preview, session_name, storage_key, test_marker)
from ..mcp_usage import bridge_profile
from ..mcp_tokens import authorize_token_hash
from ..mcp_queries import execute
from ..portfolio_sync import reconcile, PortfolioQuery, SyncInput, checked_day, read_portfolio, summary, synchronize
from ..db import portfolio_syncs, market_daily
from ..observations import verify_observations
from ..period_reports import build_period_report
from ..portfolio import (
    TradeInput,
    VoidInput,
    add_trade,
    list_trades,
    portfolio,
    snapshot_history,
    void_trade,
)
from ..schemas import DailyReport, ReportType, SH
from .deps import AppContext, browser_write, get_ctx, require_internal, require_session

router = APIRouter()


class CalendarDay(BaseModel):
    trade_date: date
    is_open: bool


class McpAuthorizeInput(BaseModel):
    supports_scopes: bool = False
    token_hash: str = Field(min_length=64, max_length=64)


def _persist_report(ctx: AppContext, body: DailyReport, source: str, token_id=None, token_name=None, dry_run=False,
                    *, backfill: str | None = None, require_clean: bool = False, targets=None, repair=None, complete_protocol=False):
    if backfill is not None and backfill != f"{body.trade_date}/{session_name(body.report_type)}":
        raise HTTPException(422, "backfill_target_mismatch")
    try:
        result = publish(
            ctx.engine,
            body,
            ctx.current_origin(),
            source=source, dry_run=dry_run, backfill=backfill is not None, require_clean=require_clean, targets=targets,
            token_id=token_id,
            token_name=token_name, repair=repair, complete_protocol=complete_protocol,
        )
        if dry_run and source == "mcp":
            ctx.note_preview(result, require_clean)
        ctx.monitor.after_publish(result)
        return result
    except OperationalError:
        return JSONResponse(
            {"success": False, "status": "error", "error_code": "database_unavailable", "retryable": True},
            503,
        )


@router.post("/internal/v1/mcp/authorize", dependencies=[Depends(require_internal)])
def internal_mcp_authorize(body: McpAuthorizeInput, ctx: AppContext = Depends(get_ctx)):
    state, info = authorize_token_hash(ctx.engine, ctx.settings_store, body.token_hash)
    if state == "disabled":
        raise HTTPException(503, "mcp_disabled")
    if state != "ok" or info is None:
        raise HTTPException(401, "unauthorized")
    # Old standalone bridges always expose publishing, so deny read-only credentials there.
    if not body.supports_scopes and "reports.write" not in info["scopes"]:
        raise HTTPException(403, "insufficient_scope")
    return {"valid": True, "token_id": info["id"], "token_name": info["name"], "scopes": info["scopes"]}


class McpCall(BaseModel):
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=64)
    arguments: dict


@router.post("/internal/v1/mcp/call", dependencies=[Depends(require_internal)])
def internal_query(body: McpCall, ctx: AppContext = Depends(get_ctx)):
    state, info = authorize_token_hash(ctx.engine, ctx.settings_store, body.token_hash)
    if state != "ok" or not info:
        raise HTTPException(401, "unauthorized")
    result = execute(ctx, info, body.name, body.arguments)
    ctx.usage.observe(ctx.engine, info, body.name, result.get("success"), preview=body.arguments.get("dry_run", body.name.startswith("sync_")) is True)
    return result


def sync_history_page(conn, day, before=None):
    # Do not read full holdings or confirmation values just to list versions.
    c = portfolio_syncs.c
    stmt = select(c.version, c.as_of, c.saved_at, c.source, c.actor, c.report_version).where(c.as_of <= day)
    if before is not None:
        stmt = stmt.where(c.version < before)
    rows = conn.execute(stmt.order_by(c.version.desc()).limit(31)).mappings().all()
    return {"history": [dict(summary(r), actor=r["actor"]) for r in rows[:30]], "history_more": len(rows) > 30}


@router.get("/api/v1/portfolio/reconcile", dependencies=[Depends(require_session)])
def check_positions(as_of: date, report_version: int | None = Query(None, ge=1, le=2147483647),
                    ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return reconcile(conn, checked_day(as_of), report_version)


@router.get("/api/v1/portfolio/sync/history", dependencies=[Depends(require_session)])
def sync_history(as_of: date | None = None, before: int | None = Query(None, ge=1, le=2147483647),
                 ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return sync_history_page(conn, checked_day(as_of), before)


@router.get("/api/v1/portfolio/sync", dependencies=[Depends(require_session)])
def sync_details(as_of: date | None = None, version: int | None = Query(None, ge=1, le=2147483647),
                 ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        view = read_portfolio(conn, PortfolioQuery(as_of=as_of, source="synced", version=version))
        view.update(sync_history_page(conn, view["requested_date"]))
        return view


@router.post("/api/v1/portfolio/sync", dependencies=[Depends(require_session), Depends(browser_write)])
def sync_positions(body: SyncInput, ctx: AppContext = Depends(get_ctx)):
    return synchronize(ctx, "web", body)


@router.post("/api/v1/report-repairs/evidence", dependencies=[Depends(require_session), Depends(browser_write)])
def evidence_draft(body: EvidenceSelection, ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        return prepare(conn, body)


@router.post("/api/v1/report-repairs/preview", dependencies=[Depends(require_session), Depends(browser_write)])
def preview_repair(body: RepairDraft, ctx: AppContext = Depends(get_ctx)):
    return _persist_report(ctx, body.report, "manual", dry_run=True, targets=body.thresholds(),
                           require_clean=body.require_clean, repair=RepairCheck(ctx.settings_store.crypto, body))


@router.post("/api/v1/report-repairs/confirm", dependencies=[Depends(require_session), Depends(browser_write)])
def confirm_repair(body: RepairConfirmation, ctx: AppContext = Depends(get_ctx)):
    return _persist_report(ctx, body.report, "manual", targets=body.thresholds(),
                           require_clean=body.require_clean, repair=RepairCheck(ctx.settings_store.crypto, body))


class TargetedReport(Targets):
    report: DailyReport
    require_clean: StrictBool = False


# A new route prevents old servers from ignoring the checks as unknown query options.
@router.post("/internal/v1/reports/preview/targets", dependencies=[Depends(require_internal)])
def target_preview(body: TargetedReport, ctx: AppContext = Depends(get_ctx)):
    return _persist_report(ctx, body.report, "mcp", dry_run=True, require_clean=body.require_clean,
                           targets=body.thresholds())


@router.post("/internal/v1/reports/publish/targets", dependencies=[Depends(require_internal)])
def target_publish(body: TargetedReport, request: Request, ctx: AppContext = Depends(get_ctx)):
    return _bridge_publish(body.report, request, ctx, require_clean=body.require_clean, targets=body.thresholds())


@router.post("/api/v1/reports/{action}/targets", dependencies=[Depends(require_session), Depends(browser_write)])
def targeted_import(action: Literal["preview", "import"], body: TargetedReport,
                    ctx: AppContext = Depends(get_ctx), backfill: str | None = Query(None, max_length=32)):
    return _persist_report(ctx, body.report, "manual", dry_run=action == "preview", backfill=backfill,
                           require_clean=body.require_clean, targets=body.thresholds())


@router.post("/internal/v1/reports/preview/strict", dependencies=[Depends(require_internal)])
def strict_preview(body: DailyReport, ctx: AppContext = Depends(get_ctx)):
    return _persist_report(ctx, body, "mcp", dry_run=True, require_clean=True)


@router.post("/internal/v1/reports/preview", dependencies=[Depends(require_internal)])
def internal_preview(body: DailyReport, ctx: AppContext = Depends(get_ctx)):
    return _persist_report(ctx, body, "mcp", dry_run=True)


@router.post("/internal/v1/reports/publish/strict", dependencies=[Depends(require_internal)])
def strict_publish(body: DailyReport, request: Request, ctx: AppContext = Depends(get_ctx)):
    return _bridge_publish(body, request, ctx, require_clean=True)


@router.post("/internal/v1/reports/publish", dependencies=[Depends(require_internal)])
def internal_publish(body: DailyReport, request: Request, ctx: AppContext = Depends(get_ctx)):
    return _bridge_publish(body, request, ctx, require_clean=False)


def _bridge_publish(body, request, ctx, *, require_clean, targets=None):
    raw_tid = request.headers.get("x-mcp-token-id", "").strip()
    tid = int(raw_tid) if raw_tid.isdigit() else None
    tname = None
    info = None
    if tid is not None:
        with ctx.engine.connect() as conn:
            row = conn.execute(select(mcp_tokens.c.name, mcp_tokens.c.scopes).where(mcp_tokens.c.id == tid)).first()
            if row:
                tname = row.name
                info = {"actor": f"bearer:{tid}", "scopes": row.scopes.split()}
    result = _persist_report(ctx, body, "mcp", token_id=tid, token_name=tname, require_clean=require_clean,
                             targets=targets, complete_protocol=request.headers.get("X-MCP-Protocol") == "explicit-v1")
    if info and isinstance(result, dict):
        ctx.usage.observe(ctx.engine, info, "publish_daily_report", result.get("success"),
                          publication=bridge_profile(request, require_clean, targets, result))
    return result


@router.post("/api/v1/reports/preview", dependencies=[Depends(require_session), Depends(browser_write)])
def check_report(body: DailyReport, ctx: AppContext = Depends(get_ctx), backfill: str | None = Query(None, max_length=32)):
    return _persist_report(ctx, body, "manual", dry_run=True, backfill=backfill)


class MigrationRequest(BaseModel):
    trade_date: date
    confirmation: str = Field(min_length=64, max_length=64)
    reviews: list[str] = Field(default_factory=list)


@router.get("/api/v1/test-migration-followup", dependencies=[Depends(require_session)])
def migration_followup(ctx: AppContext = Depends(get_ctx)):
    from .. import admin_history
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        entries = admin_history.recent(conn, "test_migrations")
        days = [item["trade_date"] for item in entries]
        r, c = reports.c, calendar.c
        live = dict(conn.execute(select(r.trade_date, r.latest_version).where(
            r.trade_date.in_(days), r.report_type == LIVE)).all())
        opened = dict(conn.execute(select(c.trade_date, c.is_open).where(c.trade_date.in_(days))).all())
        return [dict(item, latest=live.get(item["trade_date"]), is_open=opened.get(item["trade_date"]))
                for item in entries]


@router.get("/api/v1/test-migrations", dependencies=[Depends(require_session)])
def preview_tests(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return preview(conn)


@router.get("/api/v1/test-migrations/{day}/{version}", dependencies=[Depends(require_session)])
def inspect_test(day: date, version: int, review: bool = False, ctx: AppContext = Depends(get_ctx)):
    if not 1 <= version <= 2**63 - 1:
        raise HTTPException(404, "pending_test_not_found")
    try:
        with ctx.engine.connect() as conn:
            item = inspect_pending(conn, day.isoformat(), version, review=review)
    except (ValueError, RecursionError):
        raise HTTPException(409, "pending_test_unreadable") from None
    if item is None:
        raise HTTPException(404, "pending_test_not_found")
    return item


@router.post("/api/v1/test-migrations", dependencies=[Depends(require_session), Depends(browser_write)])
def move_tests(body: MigrationRequest, ctx: AppContext = Depends(get_ctx)):
    try:
        # Older clients only submitted the plan confirmation. An explicit
        # empty list from a new client must never fall back to that path.
        reviews = body.reviews if "reviews" in body.model_fields_set else None
        return migrate(ctx.engine, body.trade_date.isoformat(), body.confirmation, reviews=reviews)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/api/v1/reports/import", dependencies=[Depends(require_session), Depends(browser_write)])
def import_report(body: DailyReport, ctx: AppContext = Depends(get_ctx), backfill: str | None = Query(None, max_length=32)):
    return _persist_report(ctx, body, "manual", backfill=backfill)


def session_order(column, test=False):
    return case({storage_key(name, test): i for i, name in enumerate(SESSIONS)}, value=column).desc()


@router.get("/api/v1/reports", dependencies=[Depends(require_session)])
def list_reports(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    start_date: date | None = None,
    end_date: date | None = None,
    test: bool = False,
    report_type: ReportType | Literal["all"] = "daily_market",
    ctx: AppContext = Depends(get_ctx),
):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "invalid_date_range")
    table = all_reports if test else reports
    selected = SESSIONS if report_type == "all" else (report_type,)
    keys = [storage_key(name, test) for name in selected]
    stmt = select(table).where(table.c.report_type.in_(keys))
    if start_date:
        stmt = stmt.where(table.c.trade_date >= start_date.isoformat())
    if end_date:
        stmt = stmt.where(table.c.trade_date <= end_date.isoformat())
    stmt = stmt.order_by(table.c.trade_date.desc(), session_order(table.c.report_type, test)).limit(limit).offset(offset)
    with ctx.engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(stmt).mappings()]
    if report_type != LIVE:
        for row in rows:
            row["report_type"] = session_name(row["report_type"].removesuffix("_test"))
    return rows


@router.get("/api/v1/reports/{day}/export", dependencies=[Depends(require_session)])
def export_report(day: date, version: int = Query(ge=1), test: bool = False, draft: bool = False,
                  report_type: ReportType = "daily_market", ctx: AppContext = Depends(get_ctx)):
    """Keep arbitrary JSON integers intact. Never construct a draft from a stale or test version."""
    if draft and test:
        raise HTTPException(422, "repair_test_not_allowed")
    archive, index = (all_versions, all_reports) if test else (versions, reports)
    kind, ds = storage_key(report_type, test), day.isoformat()
    v, r = archive.c, index.c
    stmt = select(v.payload, r.latest_version).select_from(archive.join(index, and_(
        v.trade_date == r.trade_date, v.report_type == r.report_type
    ))).where(v.trade_date == ds, v.report_type == kind, v.version == version)
    with ctx.engine.connect() as conn:
        row = conn.execute(stmt).first()
    if not row:
        raise HTTPException(404, "version_not_found")
    if draft and row.latest_version != version:
        raise HTTPException(409, "base_version_mismatch")
    raw = row.payload
    if draft:
        try:
            payload = json.loads(raw)
            if (not isinstance(payload, dict) or test_marker(payload) or payload.get("trade_date") != ds
                    or session_name(payload.get("report_type", LIVE)) != session_name(report_type)):
                raise ValueError()
            payload["base_version"] = version
            raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            raise HTTPException(409, "report_unreadable") from None
    suffix = "-draft" if draft else "-test" if test else ""
    name = f"financedesk-{ds}-{session_name(report_type)}-v{version}{suffix}.json"
    return Response(raw, media_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/api/v1/reports/{day}", dependencies=[Depends(require_session)])
def report_detail(day: date, version: int | None = Query(None, ge=1), test: bool = False,
                  report_type: ReportType = "daily_market", ctx: AppContext = Depends(get_ctx)):
    index, archive = (all_reports, all_versions) if test else (reports, versions)
    kind = storage_key(report_type, test)
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        current = conn.execute(
            select(index.c.latest_version).where(
                index.c.trade_date == day.isoformat(),
                index.c.report_type == kind,
            )
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(404, "report_not_found")
        row = conn.execute(
            select(archive).where(
                archive.c.trade_date == day.isoformat(),
                archive.c.report_type == kind,
                archive.c.version == (version or current),
            )
        ).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "version_not_found")
        history = conn.execute(
            select(archive.c.version, archive.c.saved_at)
            .where(archive.c.trade_date == day.isoformat(), archive.c.report_type == kind)
            .order_by(archive.c.version.desc())
        ).mappings().all()
        payload = json.loads(row["payload"])
        return {
            "version": row["version"],
            "latest_version": current,
            "saved_at": row["saved_at"],
            "history": [dict(h) for h in history],
            "report": payload, "report_type": session_name(report_type), "is_test": test,
            "quality": assess(payload, conn, saved_at=row["saved_at"]),
        }


@router.get("/api/v1/stocks", dependencies=[Depends(require_session)])
def stocks(q: str = Query(min_length=1, max_length=50), limit: int = Query(50, ge=1, le=100), ctx: AppContext = Depends(get_ctx)):
    join = stock_refs.join(
        reports,
        and_(
            stock_refs.c.trade_date == reports.c.trade_date,
            stock_refs.c.report_type == reports.c.report_type,
            stock_refs.c.version == reports.c.latest_version,
        ),
    )
    ranked = (
        select(
            stock_refs.c.market,
            stock_refs.c.code,
            stock_refs.c.name,
            func.row_number()
            .over(
                partition_by=(stock_refs.c.market, stock_refs.c.code),
                order_by=(
                    case((stock_refs.c.name == "", 1), else_=0),
                    stock_refs.c.trade_date.desc(),
                    session_order(stock_refs.c.report_type),
                    stock_refs.c.section,
                    stock_refs.c.row_index,
                ),
            )
            .label("rank"),
        )
        .select_from(join)
        .where(stock_refs.c.code.contains(q, autoescape=True) | stock_refs.c.name.contains(q, autoescape=True))
        .subquery()
    )
    with ctx.engine.connect() as conn:
        rows = conn.execute(
            select(ranked.c.market, ranked.c.code, ranked.c.name)
            .where(ranked.c.rank == 1)
            .order_by(case((ranked.c.code == q, 0), else_=1), ranked.c.market, ranked.c.code)
            .limit(limit)
        ).mappings()
        result = [dict(r) for r in rows]
        if len(result) < limit and q.isascii() and q.isdigit():
            known = {(r["market"], r["code"]) for r in result}
            codes = conn.execute(select(market_daily.c.market, market_daily.c.code)
                .where(market_daily.c.code.contains(q, autoescape=True)).distinct()
                .order_by(market_daily.c.market, market_daily.c.code).limit(limit))
            result.extend(dict(market=m, code=c, name="") for m, c in codes if (m, c) not in known)
        return result[:limit]


@router.get("/api/v1/stocks/{market}/{code}", dependencies=[Depends(require_session)])
def stock_detail(
    market: str,
    code: str,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AppContext = Depends(get_ctx),
):
    if market not in ("SH", "SZ", "BJ") or len(code) != 6 or not code.isascii() or not code.isdigit():
        raise HTTPException(400, "invalid_symbol")
    join = stock_refs.join(
        reports,
        and_(
            stock_refs.c.trade_date == reports.c.trade_date,
            stock_refs.c.report_type == reports.c.report_type,
            stock_refs.c.version == reports.c.latest_version,
        ),
    )
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        rows = conn.execute(
            select(
                stock_refs.c.trade_date,
                stock_refs.c.report_type,
                stock_refs.c.section,
                stock_refs.c.row_index,
                stock_refs.c.version,
            )
            .select_from(join)
            .where(stock_refs.c.market == market, stock_refs.c.code == code)
            .order_by(stock_refs.c.trade_date.desc(), session_order(stock_refs.c.report_type),
                      stock_refs.c.section, stock_refs.c.row_index)
            .limit(limit)
            .offset(offset)
        ).mappings().all()
        keys = list(dict.fromkeys((r["trade_date"], r["report_type"], r["version"]) for r in rows))
        payloads = {}
        for i in range(0, len(keys), 100):
            for row in conn.execute(
                select(versions.c.trade_date, versions.c.report_type, versions.c.version, versions.c.payload).where(
                    tuple_(versions.c.trade_date, versions.c.report_type, versions.c.version).in_(keys[i : i + 100])
                )
            ).mappings():
                payloads[(row["trade_date"], row["report_type"], row["version"])] = json.loads(row["payload"])
        result = []
        for r in rows:
            payload = payloads[(r["trade_date"], r["report_type"], r["version"])]
            result.append(
                {
                    "trade_date": r["trade_date"],
                    "report_type": session_name(r["report_type"]),
                    "section": r["section"],
                    "version": r["version"],
                    "quality": payload["data_quality"][r["section"]],
                    "data": payload[r["section"]][r["row_index"]],
                }
            )
        return result


@router.get("/api/v1/publish-logs", dependencies=[Depends(require_session)])
def publish_logs(limit: int = Query(100, ge=1, le=200), report_type: ReportType | None = None,
                 test: bool | None = None, ctx: AppContext = Depends(get_ctx)):
    stmt = select(logs)
    if report_type:
        stmt = stmt.where(logs.c.report_type == session_name(report_type))
    if test is not None:
        stmt = stmt.where(logs.c.is_test == int(test))
    with ctx.engine.connect() as conn:
        return [dict(r) for r in conn.execute(stmt.order_by(logs.c.id.desc()).limit(limit)).mappings()]


@router.get("/api/v1/calendar", dependencies=[Depends(require_session)])
def read_calendar(year: int | None = Query(None, ge=1990, le=2100), ctx: AppContext = Depends(get_ctx)):
    year = year or datetime.now(SH).year
    with ctx.engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                select(calendar).where(calendar.c.trade_date.startswith(str(year))).order_by(calendar.c.trade_date)
            ).mappings()
        ]


@router.post("/api/v1/calendar", dependencies=[Depends(require_session), Depends(browser_write)])
def write_calendar(days: list[CalendarDay], ctx: AppContext = Depends(get_ctx)):
    if not days or len(days) > 2000 or len({d.trade_date for d in days}) != len(days):
        raise HTTPException(422, "invalid_calendar")
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        rows = [dict(trade_date=day.trade_date.isoformat(), is_open=int(day.is_open)) for day in days]
        # Preserve provenance for unchanged days in a mixed calendar import.
        for i in range(0, len(rows), 900):
            batch = {r["trade_date"]: r["is_open"] for r in rows[i:i + 900]}
            existing = conn.execute(select(calendar.c.trade_date, calendar.c.is_open).where(
                calendar.c.trade_date.in_(batch)))
            changed = [day for day, opened in existing if batch[day] != opened]
            if changed:
                conn.execute(delete(calendar_sources).where(calendar_sources.c.trade_date.in_(changed)))
        stmt = sqlite_insert(calendar)
        updated = conn.execute(stmt.on_conflict_do_update(index_elements=[calendar.c.trade_date],
            set_={"is_open": stmt.excluded.is_open}, where=calendar.c.is_open != stmt.excluded.is_open), rows)
        if updated.rowcount:
            mark_market_changed(conn)
    return {"success": True, "count": len(days)}


@router.get("/api/v1/trades", dependencies=[Depends(require_session)])
def trade_list(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    market: str | None = None,
    code: str | None = None,
    include_voided: bool = True,
    ctx: AppContext = Depends(get_ctx),
):
    symbol = None
    if market is not None or code is not None:
        if market not in ("SH", "SZ", "BJ") or not code or len(code) != 6 or not code.isascii() or not code.isdigit():
            raise HTTPException(422, "invalid_symbol")
        symbol = (market, code)
    return list_trades(ctx.engine, limit, offset, symbol, include_voided)


@router.post("/api/v1/trades", dependencies=[Depends(require_session), Depends(browser_write)])
def trade_create(body: TradeInput, ctx: AppContext = Depends(get_ctx)):
    return add_trade(ctx.engine, body)


@router.post("/api/v1/trades/{trade_id}/void", dependencies=[Depends(require_session), Depends(browser_write)])
def trade_void(trade_id: int, body: VoidInput, ctx: AppContext = Depends(get_ctx)):
    return void_trade(ctx.engine, trade_id, body.reason)


@router.get("/api/v1/portfolio/ledger", dependencies=[Depends(require_session)])
def ledger_view(
    as_of: date | None = None,
    report_version: int | None = Query(None, ge=1),
    ctx: AppContext = Depends(get_ctx),
):
    day = as_of or datetime.now(SH).date()
    if day > datetime.now(SH).date():
        raise HTTPException(422, "future_date")
    return portfolio(ctx.engine, day.isoformat(), report_version)


@router.get("/api/v1/portfolio/history", dependencies=[Depends(require_session)])
def portfolio_history(
    limit: int = Query(200, ge=1, le=1000),
    through: date | None = None,
    ctx: AppContext = Depends(get_ctx),
):
    return snapshot_history(ctx.engine, limit, through.isoformat() if through else None)


@router.get("/api/v1/observations/verify", dependencies=[Depends(require_session)])
def observation_verification(
    start_date: date,
    end_date: date,
    kind: str = "watch",
    report_type: ReportType = "daily_market",
    as_of: date | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0, le=50000),
    market: str | None = None,
    code: str | None = None,
    ctx: AppContext = Depends(get_ctx),
):
    symbol = None
    if market is not None or code is not None:
        if market not in ("SH", "SZ", "BJ") or not code or len(code) != 6 or not code.isascii() or not code.isdigit():
            raise HTTPException(422, "invalid_symbol")
        symbol = (market, code)
    return verify_observations(
        ctx.engine,
        start_date,
        end_date,
        as_of or datetime.now(SH).date(),
        kind,
        limit,
        offset,
        symbol,
        report_type=report_type,
    )


@router.get("/api/v1/period-reports", dependencies=[Depends(require_session)])
def period_reports(kind: str = "week", anchor: date | None = None, ctx: AppContext = Depends(get_ctx)):
    return build_period_report(ctx.engine, kind, anchor or datetime.now(SH).date())


@router.get("/api/v1/backtests/datasets", dependencies=[Depends(require_session)])
def backtest_datasets(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    ctx: AppContext = Depends(get_ctx),
):
    return dataset_list(ctx.engine, limit, offset)


@router.post("/api/v1/backtests/datasets", dependencies=[Depends(require_session), Depends(browser_write)])
def backtest_import(body: DatasetInput, ctx: AppContext = Depends(get_ctx)):
    return import_dataset(ctx.engine, body)


@router.post("/api/v1/backtests/datasets/csv", dependencies=[Depends(require_session), Depends(browser_write)])
def backtest_import_csv(body: CSVInput, ctx: AppContext = Depends(get_ctx)):
    return import_dataset(ctx.engine, parse_csv(body))


@router.get("/api/v1/backtests/runs", dependencies=[Depends(require_session)])
def backtest_history(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    ctx: AppContext = Depends(get_ctx),
):
    return run_list(ctx.engine, limit, offset)


@router.post("/api/v1/backtests/runs", dependencies=[Depends(require_session), Depends(browser_write)])
def backtest_create(body: RunInput, ctx: AppContext = Depends(get_ctx)):
    return run_backtest(ctx.engine, body)


@router.post("/api/v1/backtests/portfolio", dependencies=[Depends(require_session), Depends(browser_write)])
def backtest_portfolio(body: PortfolioRun, ctx: AppContext = Depends(get_ctx)):
    return simulate_portfolio(ctx.engine, body)


@router.get("/api/v1/backtests/runs/{identity}", dependencies=[Depends(require_session)])
def backtest_detail(identity: str, ctx: AppContext = Depends(get_ctx)):
    if len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity):
        raise HTTPException(422, "invalid_backtest_id")
    return run_detail(ctx.engine, identity)
