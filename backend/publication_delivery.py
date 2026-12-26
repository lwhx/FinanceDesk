"""Exact links between a formal version and its notification attempts."""
from datetime import timedelta

from sqlalchemy import select

from .db import publication_deliveries as links, notification_batches as batches
from .monitoring import day_start, QUEUE_TTL
from .notifications import destinations_from_values
from .portfolio import LedgerError
from .report_notifications import queue_report, report_ref
from .report_spaces import formal_reports, formal_versions, session_name, storage_key


def delivery_map(conn, start_iso, end_iso, now, *, blocked):
    """Keep every linked decision, including prior failures superseded by retries or revisions."""
    result, batches_by_version = {}, {}
    d, b = links.c, batches.c
    rows = conn.execute(select(d.trade_date, d.report_type, d.version, d.decision,
        d.created_at, d.batch_id, b.status, b.attempts, b.last_error, b.next_attempt, b.finished_at)
        .select_from(links.outerjoin(batches, d.batch_id == b.id))
        .where(d.trade_date.between(start_iso, end_iso)).order_by(d.id))
    reset = day_start(now + timedelta(days=1))
    for row in rows:
        key = (row.trade_date, row.report_type, row.version)
        status = row.status or (row.decision if not row.batch_id else "unknown")
        next_time = None
        if status == "pending":
            next_time = max(row.next_attempt, reset if blocked else int(now.timestamp()))
            if next_time >= row.created_at + QUEUE_TTL:
                next_time = None
        previous = result.get(key, {})
        result[key] = {
            "total_requests": previous.get("total_requests", 0) + (row.attempts or 0),
            "manual_retries": previous.get("manual_retries", 0) + int(row.decision == "retry"),
            "status": status, "id": row.batch_id, "created_at": row.created_at,
            "attempts": row.attempts or 0, "finished_at": row.finished_at,
            "next_attempt": next_time, "last_error": row.last_error,
            "can_retry": status == "failed" and bool(row.batch_id),
        }
        batches_by_version.setdefault(key, []).append(dict(
            version=row.version, id=row.batch_id, decision=row.decision, created_at=row.created_at,
            status=status, attempts=row.attempts or 0, finished_at=row.finished_at, last_error=row.last_error,
        ))

    # Enumerate the actual formal version numbers. Historical rows may have been
    # moved to a test archive and older versions may lack any recorded decision.
    history = {}
    v = formal_versions.c
    versions = select(v.trade_date, v.report_type, v.version).where(
        v.trade_date.between(start_iso, end_iso)).order_by(v.version.desc())
    for day, kind, version in conn.execute(versions):
        slot = (day, session_name(kind))
        events = batches_by_version.get((*slot, version))
        history.setdefault(slot, []).extend(reversed(events) if events else [
            dict(version=version, decision="unknown", status="unknown")
        ])
    return result, history


def retry_blocked(notify, session, version, *, worker_running):
    """Eligibility is evaluated now, independently of the historical delivery decision."""
    if not worker_running:
        return "worker_unavailable"
    if not notify.enabled:
        return "disabled"
    if session not in notify.report_sessions:
        return "unsubscribed"
    if version > 1 and not notify.report_updates:
        return "updates_disabled"
    destinations, _ = destinations_from_values(True, notify.serverchan_sendkey)
    if "serverchan" not in destinations:
        return "no_key"
    # Reaching today's limit defers dispatch; it does not prevent queuing.
    return None


def retry_report(ctx, body):
    """Retry only the most recent failed notification of the current version, once per batch."""
    if not ctx.monitor.thread or not ctx.monitor.thread.is_alive():
        raise LedgerError("notification_worker_unavailable")
    day, session, version = body.trade_date.isoformat(), body.report_type, body.version
    origin = ctx.current_origin()
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        current = conn.scalar(select(formal_reports.c.latest_version).where(
            formal_reports.c.trade_date == day, formal_reports.c.report_type == storage_key(session)))
        last = conn.scalar(select(links.c.batch_id).where(
            links.c.trade_date == day, links.c.report_type == session, links.c.version == version)
            .order_by(links.c.id.desc()).limit(1))
        ref = conn.scalar(select(batches.c.message).where(batches.c.id == body.id,
            batches.c.kind == "report", batches.c.channel == "serverchan", batches.c.status == "failed"))
        if (current != version or last != body.id or not ref
                or report_ref(ref) != dict(trade_date=day, report_type=session, version=version)):
            raise LedgerError("retry_unavailable")
        notify = ctx.settings_store.read_snapshot(conn).notify
        if retry_blocked(notify, session, version, worker_running=True):
            raise LedgerError("settings_changed")
        # queue_report re-reads subscriptions under the same write lock. Manual retries
        # use the current site origin and never add optional text to an older notice.
        identity = queue_report(conn, day, session, version, origin, retry=True)
        if not identity:
            raise LedgerError("settings_changed")
    ctx.monitor.wake.set()
    return {"status": "queued", "id": identity}
