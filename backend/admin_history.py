"""Small bounded, non-secret admin histories. Call append inside a write transaction."""
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .db import app_settings
from .settings import backup_revision


def recent(conn, key):
    raw = conn.scalar(select(app_settings.c.value).where(app_settings.c.key == "history." + key))
    return json.loads(raw) if raw else []


def append(conn, key, entry, limit=50):
    now = datetime.now(timezone.utc).isoformat()
    entries = [{"at": now, **entry}, *recent(conn, key)[:limit - 1]]
    values = dict(value=json.dumps(entries, ensure_ascii=False), updated_at=now)
    stmt = insert(app_settings).values(key="history." + key, **values)
    conn.execute(stmt.on_conflict_do_update(index_elements=["key"], set_=values))


def drills(conn, now):
    rev = backup_revision(conn)
    entries = recent(conn, "restore")
    latest = next((r["at"] for r in entries if r["verified"] and r["revision"] == rev), None)
    due = not latest or (now - datetime.fromisoformat(latest)).days >= 30
    return dict(due=due, last_verified=latest, entries=[
        dict(at=r["at"], filename=r["filename"], verified=r["verified"], current=r["revision"] == rev)
        for r in entries])


def guard_enabled(conn):
    entries = recent(conn, "mcp_guard")
    return bool(entries and entries[0]["enabled"])
