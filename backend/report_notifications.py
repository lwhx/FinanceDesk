"""Opt-in, transactional ServerChan report notices. Queue references, never report bodies."""
import json
import re
import time
from collections import Counter
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from sqlalchemy import and_, func, insert, select, update

from .db import app_settings, calendar, notification_batches as batches, publication_deliveries as links
from .notifications import NotificationError
from .period_reports import daily_flow
from .report_values import series_readings
from .report_spaces import SESSION_NAMES, SESSIONS, formal_reports, formal_versions, storage_key


def _same_slot(status, *, newer=False):
    """Correlate by immutable delivery links, including manual retry batches."""
    other, peer = links.alias(), batches.alias()
    query = select(1).select_from(links.join(other, and_(
        other.c.trade_date == links.c.trade_date, other.c.report_type == links.c.report_type,
    )).join(peer, peer.c.id == other.c.batch_id)).where(
        links.c.batch_id == batches.c.id, peer.c.channel == batches.c.channel,
        peer.c.kind == "report", peer.c.status == status)
    if newer:
        query = query.where(other.c.version > links.c.version)
    return query.correlate(batches).exists()


def expire_superseded(conn, ts):
    # Acceptance, not merely archiving or attempting a revision, ends an old retry.
    # Keep the original provider response in notification_attempts for diagnostics.
    conn.execute(update(batches).where(
        batches.c.channel == "serverchan", batches.c.kind == "report", batches.c.status == "pending",
        _same_slot("accepted", newer=True),
    ).values(status="expired", finished_at=ts, last_error="report_superseded"))


def slot_available():
    return (batches.c.kind != "report") | ~_same_slot("sending")


def latest_report_delivery(conn, session):
    """Last formal day and exact version, even if the last 50 messages were alerts."""
    r, d, b = formal_reports.c, links.c, batches.c
    row = conn.execute(select(r.trade_date, r.latest_version, d.decision, d.batch_id,
                              b.status, b.last_error, b.attempts)
        .select_from(formal_reports.outerjoin(links, and_(d.trade_date == r.trade_date,
                     d.report_type == session, d.version == r.latest_version))
                     .outerjoin(batches, b.id == d.batch_id))
        .where(r.report_type == storage_key(session))
        .order_by(r.trade_date.desc(), d.id.desc()).limit(1)).first()
    if not row:
        return None
    superseded = conn.scalar(select(func.count()).select_from(links.join(batches, b.id == d.batch_id))
        .where(d.trade_date == row.trade_date, d.report_type == session, d.version < row.latest_version,
               b.status == "expired", b.last_error == "report_superseded"))
    return dict(trade_date=row.trade_date, version=row.latest_version, superseded_count=superseded,
                status=row.status or ("unknown" if row.batch_id else row.decision or "unknown"),
                attempts=row.attempts, last_error=row.last_error)


def queue_report(conn, day, session, version, origin, *, retry=False):
    ts = int(time.time())

    def record(reason, batch=None):
        conn.execute(insert(links).values(trade_date=day, report_type=session, version=version,
            decision=reason, batch_id=batch, created_at=ts))
        return batch

    # Called only after inserting a new formal version under BEGIN IMMEDIATE.
    # Reading preferences in that same transaction also orders opt-outs against publication.
    rows = dict(conn.execute(select(app_settings.c.key, app_settings.c.value).where(
        app_settings.c.key.in_(("notify.enabled", "notify.report_sessions", "notify.report_updates",
                                "notify.report_excerpt")), app_settings.c.is_secret == 0)).all())
    if rows.get("notify.enabled") != "true":
        return record("disabled")
    if version > 1 and rows.get("notify.report_updates") != "true":
        return record("updates_disabled")
    try:
        selected = json.loads(rows.get("notify.report_sessions", "[]"))
    except ValueError:
        return record("unsubscribed")
    if not isinstance(selected, list) or session not in selected or any(s not in SESSIONS for s in selected):
        return record("unsubscribed")
    if not conn.scalar(select(app_settings.c.is_secret).where(
            app_settings.c.key == "notify.serverchan_sendkey", app_settings.c.value != "")):
        return record("no_key")
    ref = dict(trade_date=day, report_type=session, version=version, origin=origin,
               excerpt=not retry and rows.get("notify.report_excerpt") == "true")
    identity = conn.execute(insert(batches).values(channel="serverchan", kind="report", incident_ids="[]",
        message=json.dumps(ref), status="pending", created_at=ts, next_attempt=ts, attempts=0)).inserted_primary_key[0]
    return record("retry" if retry else "queued", identity)


def report_ref(message):
    """Only validated date, session and version may appear in the admin log."""
    try:
        ref = json.loads(message)
        day, session, version = ref["trade_date"], ref["report_type"], ref["version"]
        if (date.fromisoformat(day).isoformat() == day and session in SESSIONS
                and type(version) is int and version > 0):
            return dict(trade_date=day, report_type=session, version=version)
    except (TypeError, KeyError, ValueError):
        pass
    return {}


def market_lines(payload, day, *, saved_at=None):
    lines = []
    for key, name in (("market_indices", "指数"), ("sector_rankings", "板块")):
        valid = [r.value for r in series_readings(payload, key, day, saved_at=saved_at) if r.value is not None]
        if valid:
            lines.append(f"报告所列{name} · 涨 {sum(x > 0 for x in valid)}，平 {valid.count(0)}，跌 {sum(x < 0 for x in valid)}")
    flow = daily_flow({"payload": payload, "trade_date": day, "saved_at": saved_at})
    if flow["turnover_cny"] is not None:
        amount = Decimal(flow["turnover_cny"])
        lines.append("报告成交额 · " + (f"{amount / 100000000:,.2f} 亿元" if amount >= 100000000 else f"{amount:,.2f} 元"))
    return lines


def render_report(engine, message, settings):
    ref = report_ref(message)
    if not ref:
        raise NotificationError("report_unavailable")
    session, day, version = ref["report_type"], ref["trade_date"], ref["version"]
    if session not in settings.report_sessions or (version > 1 and not settings.report_updates):
        raise NotificationError("settings_changed")
    with engine.connect() as conn:
        record = conn.execute(select(formal_versions.c.payload, formal_versions.c.saved_at).where(
            formal_versions.c.trade_date == day, formal_versions.c.report_type == storage_key(session),
            formal_versions.c.version == version)).first()
        opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == day))
    if not record:
        raise NotificationError("report_unavailable")
    return _format_report(record, opened, ref, json.loads(message), settings.report_excerpt)


def preview_latest(engine, session, origin, excerpt):
    """Read-only simulation on a pinned, formal version. Never queue or dispatch."""
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        r, v = formal_reports.c, formal_versions.c
        record = conn.execute(select(v.trade_date, v.version, v.payload, v.saved_at).select_from(
            formal_reports.join(formal_versions, and_(r.trade_date == v.trade_date, r.report_type == v.report_type,
                                                     r.latest_version == v.version))).where(
            r.report_type == storage_key(session)).order_by(v.trade_date.desc()).limit(1)).first()
        if not record:
            return {"sample": False}
        opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == record.trade_date))
    ref = dict(trade_date=record.trade_date, report_type=session, version=record.version)
    title, body = _format_report(record, opened, ref, {"origin": origin, "excerpt": excerpt}, excerpt)
    return dict(sample=True, title=title, body=body, **ref)


def _format_report(record, opened, ref, data, allow_excerpt):
    session, day, version = ref["report_type"], ref["trade_date"], ref["version"]
    payload = json.loads(record.payload)
    title = f"{day} {SESSION_NAMES[session]} V{version} 已" + ("更新" if version > 1 else "发布")
    lines = [title]
    summary = payload["market_summary"].get("conclusion")
    if (allow_excerpt and data.get("excerpt") is True and isinstance(summary, str)
            and payload["data_quality"]["market_summary"]["status"] == "verified"):
        # Never turn report-supplied markup or URLs into actions in a push client.
        excerpt = " ".join(summary.split())
        # Decimal prices can contain dots. Skip links, markup and credential-like strings.
        check = re.sub(r"(?<=\d)\.(?=\d)", "", excerpt)
        if excerpt and not re.search(r"[:/@.<>\[\]`\\]|(?:SCT|scx-|Bearer |sk-)", check, re.I):
            lines.append("市场摘要 · " + excerpt[:120] + ("…" if len(excerpt) > 120 else ""))
    if opened == 1:
        lines.extend(market_lines(payload, day, saved_at=record.saved_at))
    counts = Counter(x["status"] for x in payload["data_quality"].values())
    lines.append(f"已核实 {counts['verified']} 个模块 · 部分核实 {counts['partial']} 个 · 待补 {counts['pending']} 个")
    origin = data.get("origin", "")
    if isinstance(origin, str) and re.fullmatch(r"https?://(?:[\w.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?", origin):
        query = urlencode(dict(date=day, report_type=session, version=version, view="review"))
        lines.append(f"[登录查看报告详情]({origin}/?{query})")
    return title, "\n\n".join(lines)
