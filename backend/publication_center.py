"""Read-only day/session timeline. Submission, archive and notification are separate facts."""
import hashlib
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, select

from .market_revision import market_revision
from .db import monitor_incidents, calendar, legacy_tests, logs, notification_attempts, reports, scheduled_reports
from .monitoring import day_start, future_calendar_gaps, year_boundary_coverage
from .notifications import destinations_from_values
from .portfolio import LedgerError
from .publication_plans import in_plan, read_plans
from .quality_targets import Targets
from .report_quality import assess, mcp_exclusions
from .report_spaces import LIVE, SESSIONS, formal_reports, formal_versions, session_name, storage_key, test_marker

# These are expectations for external publishers, not evidence of job execution.
PLANS = {
    "pre_market": ("09:00", "pre_market_deadline", "pre_market_missing"),
    "intraday": ("10:00", "intraday_deadline", "intraday_missing"),
    "post_market": ("20:30", "report_deadline", "report_missing"),
}
ERRORS = {"validation_failed", "calendar_missing", "market_closed", "test_migration_pending",
          "backfill_requires_first_version", "base_version_mismatch", "stale_generation", "verified_section_downgrade",
          "partial_section_downgrade", "database_unavailable", "schedule_slot_busy"}
COLUMNS = (logs.c.trade_date, logs.c.report_type, logs.c.saved_at, logs.c.source,
           logs.c.status, logs.c.version, logs.c.error_code)


def settings_revision(settings):
    # No credential material is included. Any change to notification settings
    # rotates the opaque revision, including credential changes.
    state = [settings.general.timezone, vars(settings.monitor), settings.notify.revision]
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return int(stamp.timestamp()) if stamp.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _submission(row):
    allowed = ("created", "updated", "duplicate", "rejected", "conflict")
    return {
        "at": _stamp(row.saved_at),
        "source": row.source if row.source in ("manual", "mcp", "scheduled") else "unknown",
        "status": row.status if row.status in allowed else "error",
        "version": row.version,
        "error_code": row.error_code if row.error_code in ERRORS or not row.error_code else "unknown",
    }


def _latest_external(conn):
    # Schema rejections may have no reliable day. Show them globally, never assign
    # them to the date of receipt. A duplicate submission is not a new archive.
    log, version = logs.c, formal_versions.c
    mcp = and_(log.source == "mcp", log.is_test == 0)
    last = conn.execute(select(*COLUMNS).where(mcp).order_by(log.id.desc()).limit(1)).first()
    event = None
    if last:
        try:
            day = date.fromisoformat(last.trade_date).isoformat()
        except (TypeError, ValueError):
            day = "unknown"
        event = dict(_submission(last), trade_date=day,
                     report_type=last.report_type if last.report_type in SESSIONS else "unknown")
    # Seek both ends of ix_publish_session instead of grouping all historical
    # submissions. A later backfill must not silently move the inferred start
    # date backwards. Ignore orphan log entries and legacy test versions.
    recent = {}
    last_id, archived_at = 0, None
    for session in SESSIONS:
        arrivals = select(log.id, log.trade_date, log.version, version.saved_at).select_from(logs).join(
            formal_versions, and_(version.trade_date == log.trade_date, version.report_type == storage_key(session),
                                 version.version == log.version)
        ).where(mcp, log.report_type == session, log.status.in_(("created", "updated")))
        row = conn.execute(arrivals.order_by(log.id.desc()).limit(1)).first()
        if not row:
            continue
        first_day = conn.scalar(arrivals.with_only_columns(log.trade_date).order_by(log.id.asc()).limit(1))
        recent[session] = dict(trade_date=row.trade_date, version=row.version, at=_stamp(row.saved_at),
                               first_day=first_day)
        if row.id > last_id:
            last_id, archived_at = row.id, recent[session]["at"]
    return event, archived_at, recent


def template_targets(session):
    return Targets(min_completeness=1, min_verified=1, min_indices=int(session != "pre_market"),
                   min_sectors=int(session != "pre_market"), min_closes=int(session == "post_market"))


def _latest_report(conn, session):
    # Recheck at most one formal version per session against the Dot template.
    # A passing archive is not evidence of a dry run or of the caller's settings.
    v = formal_versions.c
    row = conn.execute(select(v.trade_date, v.version, v.saved_at, v.payload)
                       .where(v.report_type == storage_key(session))
                       .order_by(v.trade_date.desc(), v.version.desc()).limit(1)).first()
    if not row:
        return None
    result = dict(trade_date=row.trade_date, version=row.version, at=_stamp(row.saved_at), quality=None)
    goals = template_targets(session)
    try:
        payload = json.loads(row.payload)
        if (test_marker(payload) or payload["trade_date"] != row.trade_date
                or session_name(payload.get("report_type", LIVE)) != session):
            return result
        check = assess(payload, conn, targets=goals, saved_at=row.saved_at, strict=True)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        return result  # One unreadable legacy report must not hide the timeline.
    targets = check["targets"]
    result["quality"] = dict(met=targets["met"] and not (check["warnings"] or check["exclusions"]),
                             warnings=len(check["warnings"]), exclusions=len(check["exclusions"]),
                             rows=targets["rows"], empty=len(targets["completeness"]["gaps"]),
                             zero_usable=check["preflight"]["zero_usable"],
                             guidance=check["preflight"]["guidance"],
                             # Only protocol fields, reasons and bounded coordinates, no user content.
                             details=mcp_exclusions(check))
    return result


def _diagnostics(conn, recent):
    c = scheduled_reports.c
    # A running job's next_attempt is the worker lease expiry, not a future
    # execution time. Show that state separately from pending appointments.
    pending = dict(conn.execute(select(c.report_type, func.min(c.next_attempt))
                   .where(c.status == "pending").group_by(c.report_type)).all())
    running = set(conn.scalars(select(c.report_type).where(c.status == "running").distinct()))
    return {session: dict(mcp=recent.get(session), appointment_at=pending.get(session),
                          running=session in running, latest=_latest_report(conn, session)) for session in SESSIONS}


def _gap_kind(plan, revision, day, expected, activity, attempted):
    if not expected:
        return "historical" if plan["enabled"] else "outside"
    # A one-off local appointment is evidence only for its own slot.
    if revision == "initial" and not attempted and (not activity or day < activity["first_day"]):
        return "unconfirmed"
    return "missing"


def _archives(conn, start, end):
    r, v = formal_reports.c, formal_versions.c
    query = select(r.trade_date, r.report_type, r.latest_version, v.saved_at).select_from(
        formal_reports).join(formal_versions, and_(
            r.trade_date == v.trade_date, r.report_type == v.report_type, r.latest_version == v.version
        )).where(r.trade_date.between(start, end))
    archives = {(day, session_name(kind)): (number, _stamp(saved))
                for day, kind, number, saved in conn.execute(query)}
    tests = {storage_key(name, True): name for name in SESSIONS}
    t = reports.c
    test_keys = {(day, tests[kind]) for day, kind in conn.execute(
        select(t.trade_date, t.report_type).where(t.trade_date.between(start, end), t.report_type.in_(tests)))}
    pending = legacy_tests.c.trade_date
    migrations = {(day, "post_market") for day in conn.scalars(
        select(pending).where(pending.between(start, end)).distinct())}
    return archives, test_keys | migrations, migrations


def _archive_sources(conn, start, end, archives):
    """Join on the actual formal version, ignoring retries, tests and later failures."""
    c = logs.c
    result = {}
    query = select(c.trade_date, c.report_type, c.version, c.source).where(
        c.trade_date.between(start, end), c.is_test == 0, c.report_type.in_(SESSIONS),
        c.status.in_(("created", "updated"))).order_by(c.id)
    for day, session, version, source in conn.execute(query):
        key = day, session
        if key in archives and archives[key][0] == version:
            result[key] = source if source in ("mcp", "scheduled", "manual") else "unknown"
    return result


def _schedules(conn, start, end):
    c = scheduled_reports.c
    rows = conn.execute(select(c.trade_date, c.report_type, c.id, c.run_at, c.status, c.attempts, c.next_attempt)
                        .where(c.trade_date.between(start, end), c.status.in_(("pending", "running"))))
    active = {(r.trade_date, r.report_type): dict(
        id=r.id, status=r.status, run_at=r.run_at, attempts=r.attempts,
        retry_at=r.next_attempt if r.attempts and r.status == "pending" else None,
    ) for r in rows}
    failed = set(conn.execute(select(c.trade_date, c.report_type)
                 .where(c.trade_date.between(start, end), c.status == "failed").distinct()).all())
    return active, failed


def _submissions(conn, start, end):
    c = logs.c
    automated = case((c.source.in_(("mcp", "scheduled")), 1), else_=0)
    accepted = case((and_(c.source.in_(("mcp", "scheduled")),
                          c.status.in_(("created", "updated"))), 1), else_=0)
    latest = select(func.max(c.id).label("last_id"), func.max(automated).label("attempted"),
                    func.max(accepted).label("accepted")).where(
        c.trade_date.between(start, end), c.report_type.in_(SESSIONS)
    ).group_by(c.trade_date, c.report_type, c.is_test).subquery()
    submissions, tests, attempts = {}, {}, set()
    for row in conn.execute(select(*COLUMNS, c.is_test, latest.c.attempted, latest.c.accepted).join(latest, c.id == latest.c.last_id)):
        key = (row.trade_date, row.report_type)
        if row.is_test:
            tests[key] = _stamp(row.saved_at)
        else:
            submissions[key] = dict(_submission(row), automated_archive=bool(row.accepted))
            if row.attempted:
                attempts.add(key)
    return submissions, tests, attempts


def _state(version, market, submission, test, late):
    if version:
        return "archived"
    if market != "open":
        return "closed" if market == "closed" else "calendar_unknown"
    if submission and submission["status"] in ("rejected", "conflict", "error"):
        return "rejected"
    if test:
        return "test_only"
    return "missing" if late else "waiting"


def publications(engine, settings, end_date=None, days=14, *, now=None, diagnostics=False, worker_running=True):
    from .publication_delivery import delivery_map, retry_blocked

    zone = ZoneInfo(settings.general.timezone)
    now = now.astimezone(zone) if now is not None else datetime.now(zone)
    today = now.date()
    end = end_date or today
    if not 1 <= days <= 31 or end > today or end.toordinal() < days:
        raise LedgerError("invalid_date_range", 422)
    start_iso, end_iso = (end - timedelta(days=days-1)).isoformat(), end.isoformat()
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        day = calendar.c.trade_date
        markets = dict(conn.execute(select(day, calendar.c.is_open).where(
            day.between(start_iso, end_iso))).all())
        future_missing = future_calendar_gaps(conn, today)
        year_boundary = year_boundary_coverage(conn, today)
        latest, latest_archive, recent = _latest_external(conn)
        comparison = _diagnostics(conn, recent) if diagnostics else None
        # Compare actual unresolved incidents to slots, independently of
        # today's rules. Do not expose messages, credentials or unrelated events.
        active = set()
        revision_market = None
        if diagnostics:
            revision_market = market_revision(conn)
            m = monitor_incidents.c
            active = set(conn.execute(select(m.kind, m.subject).where(
                m.state == "active", m.subject.between(start_iso, end_iso),
                m.kind.in_([rule for _, _, rule in PLANS.values()]))).all())
        plans, revision = read_plans(conn)
        schedules, failed = _schedules(conn, start_iso, end_iso)
        archives, test_keys, migrations = _archives(conn, start_iso, end_iso)
        origins = _archive_sources(conn, start_iso, end_iso, archives)
        submissions, test_times, attempts = _submissions(conn, start_iso, end_iso)
        used = conn.scalar(select(func.count()).select_from(notification_attempts).where(
            notification_attempts.c.channel == "serverchan", notification_attempts.c.attempted_at >= day_start(now)))

        deliveries, history = delivery_map(conn, start_iso, end_iso, now, blocked=used >= settings.notify.daily_limit)

    rows = []
    mon, notify = settings.monitor, settings.notify
    destinations, channels = destinations_from_values(notify.enabled, notify.serverchan_sendkey,
                                                      notify.telegram_bot_token, notify.telegram_chat_id)
    alert_sessions = [session for session, (_, _, event) in PLANS.items() if event in notify.events]
    for n in range(days):
        current = end - timedelta(days=n)
        ds = current.isoformat()
        market = {0: "closed", 1: "open"}.get(markets.get(ds), "unknown")
        for session, (plan, field, rule) in PLANS.items():
            deadline = getattr(mon, field)
            key = (ds, session)
            version, saved = archives.get(key, (None, None))
            submission = submissions.get(key)
            expected = in_plan(plans, session, ds)
            gap = market == "open" and not version and (current < today or now.time() >= time.fromisoformat(deadline))
            overdue = expected and gap
            attempted = key in schedules or key in failed or key in attempts
            kind = _gap_kind(plans[session], revision, ds, expected, recent.get(session), attempted) if gap else None
            state = _state(version, market, submission, key in test_keys, overdue)
            if not expected and state == "waiting":
                state = "historical_gap" if gap else "outside_plan"
            delivery = None
            if version:
                # Current preferences cannot tell us what happened to old reports.
                delivery = deliveries.get((ds, session, version), {"status": "unknown", "can_retry": False})
                if delivery["can_retry"]:
                    reason = retry_blocked(notify, session, version, worker_running=worker_running)
                    if reason:
                        delivery.update(can_retry=False, retry_blocked=reason)
            rows.append(dict(trade_date=ds, report_type=session, calendar=market, state=state, overdue=overdue,
                             planned=plan, deadline=deadline, monitor_enabled=mon.enabled and mon.rules.get(rule, False),
                             version=version, archived_at=saved, archive_source=origins.get(key), last_test_at=test_times.get(key),
                             in_plan=expected, historical_gap=gap and not expected, gap_kind=kind,
                             schedule=schedules.get(key), schedule_failed=key in failed,
                             **({"missing_alert": (rule, ds) in active} if diagnostics else {}),
                             migration_pending=key in migrations, submission=submission, delivery=delivery,
                             delivery_history=history.get(key, [])))

    return dict(start_date=start_iso, end_date=end_iso, today=today.isoformat(), now=int(now.timestamp()),
                **({"market_revision": revision_market} if diagnostics else {}),
                diagnostics=comparison, plans=plans, plans_revision=revision, settings_revision=settings_revision(settings),
                monitor_sessions=[s for s, (_, _, event) in PLANS.items() if mon.rules.get(event, False)],
                timezone=settings.general.timezone, future_missing=future_missing, year_boundary=year_boundary,
                monitor_enabled=mon.enabled, alert_sessions=alert_sessions, alert_channels=list(destinations),
                latest_mcp_submission=latest, latest_mcp_at=latest["at"] if latest else None,
                latest_mcp_archive_at=latest_archive, attempts_today=used, daily_limit=notify.daily_limit,
                serverchan_state=channels["serverchan"], resets_at=day_start(now + timedelta(days=1)),
                report_sessions=list(notify.report_sessions), report_updates=notify.report_updates, rows=rows)
