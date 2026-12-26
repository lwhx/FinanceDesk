"""Bounded, credential-free OAuth activity and alert state for the single client."""
import time
from sqlalchemy import delete, insert, select, func

from .db import oauth_clients, oauth_credentials as creds, oauth_events as events
from .security import token_hash
from .mcp_permissions import normalize

MAX_EVENTS = 2000
ACCESS_LOG_INTERVAL = 60
EXPIRY_WARNING = 7 * 86400
FAILURE_LIMIT = 3


def reference(family):
    return token_hash("oauth-log:" + family)[:16]


def record(conn, event, family=None, *, error=None, expires=None, access_scope=None):
    now = int(time.time())
    ref = reference(family) if family else None
    if event == "access":
        # Throttle diagnostics only. Access validity and scopes are checked on every call.
        match = (events.c.event == "access", events.c.grant_ref == ref)
        last = conn.execute(select(events.c.occurred_at, events.c.access_scope, events.c.expires)
                            .where(*match).order_by(events.c.id.desc()).limit(1)).first()
        if (last is not None and 0 <= now - last.occurred_at < ACCESS_LOG_INTERVAL
                and last.access_scope == access_scope and last.expires == expires):
            return
        conn.execute(delete(events).where(*match))
    conn.execute(insert(events).values(event=event, occurred_at=now, grant_ref=ref,
                                      error_code=error, expires=expires, access_scope=access_scope))
    cutoff = conn.scalar(select(events.c.id).order_by(events.c.id.desc()).offset(MAX_EVENTS).limit(1))
    if cutoff is not None:
        conn.execute(delete(events).where(events.c.id <= cutoff))


def _scopes(scope):
    try:
        return normalize((scope or "").split(), oauth=True)
    except ValueError:
        return []


def activity(conn, now=None):
    now = int(time.time()) if now is None else now
    rows = conn.execute(select(events).order_by(events.c.id.desc())).mappings().all()
    current = []
    for row in rows:
        if row["event"] in ("configured", "disabled"):
            break
        current.append(row)
    grants = {}
    for family, kind, expiry in conn.execute(select(
            creds.c.family, creds.c.kind, func.max(creds.c.expires)
    ).where(creds.c.kind.in_(("refresh", "access"))).group_by(creds.c.family, creds.c.kind)):
        ref = reference(family)
        item = grants.setdefault(ref, {"ref": ref, "refresh_expires": None, "access_expires": None,
                                       "issued": None, "refreshed": None, "access": None,
                                       "last_access_scopes": None, "last_access_expires": None,
                                       "active_access": []})
        item[kind + "_expires"] = expiry
    for family, scope in conn.execute(select(creds.c.family, creds.c.scope).where(creds.c.kind == "refresh")):
        grants[reference(family)]["scopes"] = _scopes(scope)
    # Renewals may be concurrent, independently narrowed and valid at the same time.
    # Aggregate by permission set, never return any token, family ID or token hash.
    c = creds.c
    for family, scope, expiry, count in conn.execute(
        select(c.family, c.scope, func.max(c.expires), func.count())
        .where(c.kind == "access", c.expires > now)
        .group_by(c.family, c.scope).order_by(func.max(c.expires).desc(), c.scope)
    ):
        grants[reference(family)]["active_access"].append(
            {"scopes": _scopes(scope), "latest_expiry": expiry, "count": count})
    failures = 0
    counting = True
    for row in current:
        kind = row["event"]
        if kind in ("issued", "refreshed", "revoked"):
            counting = False
        if counting and kind == "refresh_failed":
            failures += 1
        grant = grants.get(row["grant_ref"])
        if grant and kind in ("issued", "refreshed", "access") and not grant[kind]:
            grant[kind] = row["occurred_at"]
            if kind == "access" and row["access_scope"]:
                grant["last_access_scopes"] = _scopes(row["access_scope"])
                grant["last_access_expires"] = row["expires"]
    last = next((r["event"] for r in current
                 if r["event"] in ("issued", "refreshed", "revoked", "expired")), None)
    deadlines = [g["refresh_expires"] or 0 for g in grants.values()]
    expiring_count = sum(0 < expiry - now <= EXPIRY_WARNING for expiry in deadlines)
    valid_until = max(deadlines, default=0)
    connected = valid_until > now
    expired = not connected and (bool(valid_until) or last == "expired")
    return {"server_time": now, "grants": list(grants.values()), "events": [
                {k: v for k, v in r.items() if k != "access_scope"} for r in rows[:30]],
            "refresh_count": sum(r["event"] == "refreshed" for r in current),
            "failure_count": sum(r["event"] == "refresh_failed" for r in current),
            "consecutive_failures": failures, "expired": expired,
            "expiring_count": expiring_count,
            "expiring": connected and valid_until - now <= EXPIRY_WARNING}


def checks(conn, now, enabled):
    configured = enabled and conn.scalar(select(oauth_clients.c.client_id).limit(1))
    state = activity(conn, int(now.timestamp())) if configured else None
    for kind, problem, message in (
        ("oauth_refresh", state and state["consecutive_failures"] >= FAILURE_LIMIT,
         "ChatGPT OAuth 连续刷新失败至少 3 次，请检查授权记录"),
        ("oauth_expiring", state and state["expiring"],
         "ChatGPT OAuth 最长可用刷新期限已不足 7 天，请检查连接"),
        ("oauth_expired", state and state["expired"],
         "ChatGPT OAuth 刷新令牌已过期，请重新授权"),
    ):
        yield kind, ("active" if problem else "resolved") if configured else "expired", message
