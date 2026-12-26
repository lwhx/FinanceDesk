"""Market sessions with separate test archives and a legacy closing-report alias."""
import hashlib
from datetime import date as calendar_date

from sqlalchemy import and_, case, delete, exists, func, insert, literal, select, update

from .db import legacy_tests as pending, reports, stock_refs, versions

LIVE = "daily_market"
TEST = "daily_market_test"


SESSIONS = ("pre_market", "intraday", "post_market")
SESSION_NAMES = {"pre_market": "盘前简报", "intraday": "开盘分析", "post_market": "盘后复盘日报"}


def session_name(kind):
    return "post_market" if kind == LIVE else kind


def storage_key(kind, test=False):
    # The legacy key also keeps existing foreign keys and historical hashes valid.
    key = LIVE if kind == "post_market" else kind
    return key + "_test" if test else key


def log_day(payload):
    """Only associate a rejected submission with an unambiguous calendar date."""
    value = payload.get("trade_date") if isinstance(payload, dict) else None
    if isinstance(value, str) and len(value) == 10:
        try:
            if calendar_date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return "unknown"


def log_session(payload):
    if not isinstance(payload, dict):
        return "unknown"
    kind = session_name(payload.get("report_type", LIVE))
    return kind if kind in SESSIONS else "unknown"


def test_marker(payload):
    if not isinstance(payload, dict):
        return False
    summary = payload.get("market_summary")
    return payload.get("is_test") is True or (
        isinstance(summary, dict) and summary.get("is_test") is True
    )


def flagged(day, number):
    return exists(select(1).select_from(pending).where(
        pending.c.trade_date == day, pending.c.version == number))


# Keep the old immutable records in place until an administrator confirms.
# On mixed dates, pick the latest non-test version, never fall back to another day.
live_versions = select(versions).where(
    versions.c.report_type == LIVE, ~flagged(versions.c.trade_date, versions.c.version)
).subquery("live_versions")
last_live = select(func.max(live_versions.c.version)).where(
    live_versions.c.trade_date == reports.c.trade_date).correlate(reports).scalar_subquery()
current = case((flagged(reports.c.trade_date, reports.c.latest_version), last_live),
               else_=reports.c.latest_version)
live_reports = select(reports.c.trade_date, reports.c.report_type,
                      current.label("latest_version")).where(
    reports.c.report_type == LIVE, current.is_not(None)).subquery("live_reports")


# Closing-only readers (valuation, prices, period reports) keep using live_reports
# and live_versions. Only browsing and opinion selection span multiple sessions.
formal_reports = select(live_reports).union_all(
    select(reports).where(reports.c.report_type.in_(("pre_market", "intraday")))
).subquery("formal_reports")
formal_versions = select(versions).where(
    versions.c.report_type.in_(("pre_market", "intraday")) |
    ((versions.c.report_type == LIVE) & ~flagged(versions.c.trade_date, versions.c.version))
).subquery("formal_versions")


def preview(conn, day=None):
    stmt = select(pending.c.trade_date, pending.c.version, versions.c.content_hash).join(
        versions, and_(versions.c.trade_date == pending.c.trade_date,
                       versions.c.version == pending.c.version, versions.c.report_type == LIVE))
    if day:
        stmt = stmt.where(pending.c.trade_date == day)
    grouped = {}
    for date, version, digest in conn.execute(stmt.order_by(pending.c.trade_date.desc(), pending.c.version)):
        grouped.setdefault(date, []).append((version, digest))
    return [{"trade_date": date, "versions": [v for v, _ in rows],
             "confirmation": hashlib.sha256(str((date, rows)).encode()).hexdigest()}
            for date, rows in grouped.items()]


def migrate(engine, day, confirmation):
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        plans = preview(conn, day)
        if not plans or plans[0]["confirmation"] != confirmation:
            raise ValueError("preview_changed")
        if conn.scalar(select(reports.c.latest_version).where(
                reports.c.trade_date == day, reports.c.report_type == TEST)):
            raise ValueError("test_archive_exists")
        match = and_(versions.c.trade_date == day, versions.c.report_type == LIVE,
                     flagged(versions.c.trade_date, versions.c.version))
        conn.execute(insert(reports).values(trade_date=day, report_type=TEST,
                                           latest_version=max(plans[0]["versions"])))
        # Copy rows verbatim with the new storage key before repointing foreign keys.
        cols = [literal(TEST) if c.name == "report_type" else c for c in versions.c]
        conn.execute(insert(versions).from_select(versions.c.keys(), select(*cols).where(match)))
        conn.execute(update(stock_refs).where(stock_refs.c.trade_date == day,
            stock_refs.c.report_type == LIVE, flagged(stock_refs.c.trade_date, stock_refs.c.version))
            .values(report_type=TEST))
        conn.execute(delete(versions).where(match))
        remaining = conn.scalar(select(func.max(versions.c.version)).where(
            versions.c.trade_date == day, versions.c.report_type == LIVE))
        key = and_(reports.c.trade_date == day, reports.c.report_type == LIVE)
        if remaining:
            conn.execute(update(reports).where(key).values(latest_version=remaining))
        else:
            conn.execute(delete(reports).where(key))
        conn.execute(delete(pending).where(pending.c.trade_date == day))
        return {"success": True, "moved": len(plans[0]["versions"]), "latest_live": remaining}
