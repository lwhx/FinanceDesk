"""Minimal build identity and read-only maintenance signals for signed-in admins."""
import json
import os
from pathlib import Path
import re
import time

from sqlalchemy import func, inspect, select

from . import __version__
from .db import backup_runs, legacy_tests, market_tasks, monitor_incidents
from .webdav_backup import SCHEMA_REVISIONS
from .market_revision import market_revision
from .settings import backup_target_after

STALE_AFTER_DAYS = 7


def revision(value):
    # Never echo arbitrary environment values into the web response.
    if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value):
        return value
    return None


def identity(dist):
    static = None
    try:
        data = json.loads((dist / "build-info.json").read_text(encoding="utf-8"))
        if (isinstance(data, dict) and isinstance(data.get("version"), str)
                and re.fullmatch(r"[0-9]{1,10}\.[0-9]{1,10}\.[0-9]{1,10}", data["version"])):
            static = {"version": data["version"], "revision": revision(data.get("revision"))}
    except (OSError, ValueError, RecursionError):
        pass
    return {"version": __version__, "revision": revision(os.environ.get("FINANCEDESK_REVISION")),
            "static": static}


def maintenance(ctx, now=None):
    stamp = int(time.time()) if now is None else now
    enabled, cfg, _ = ctx.backup_manager.snapshot_runtime()
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        market = market_revision(conn)
        db = inspect(conn)
        schema = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalars().all() if db.has_table("alembic_version") else []
        expected = SCHEMA_REVISIONS[-1][0]
        scope_migrated = db.has_table("oauth_events") and any(
            col["name"] == "access_scope" for col in db.get_columns("oauth_events"))
        tasks = conn.scalar(select(func.count()).select_from(market_tasks).where(
            market_tasks.c.archived == 0)) if db.has_table("market_tasks") else None
        active = dict(conn.execute(select(monitor_incidents.c.kind, func.count()).where(
            monitor_incidents.c.state == "active").group_by(monitor_incidents.c.kind)).all())
        last = conn.scalar(select(func.max(backup_runs.c.finished_at)).where(
            backup_runs.c.id > backup_target_after(conn), backup_runs.c.status == "success"))
        days, records, first = conn.execute(select(
            func.count(legacy_tests.c.trade_date.distinct()), func.count(legacy_tests.c.version),
            func.min(legacy_tests.c.trade_date))).one()
    age = (stamp - last) // 86400 if last is not None else None
    return {
        "market_revision": market,
        "acceptance": {"checked_at": stamp, "schema_expected": expected,
                       "schema_current": schema == [expected] and tasks is not None and scope_migrated,
                       "active_by_kind": active, "open_tasks": tasks},
        "pending_tests": {"days": days, "versions": records, "first": first},
        "backup": {"enabled": enabled, "configured": cfg is not None, "last_success": last,
                   "age_days": age, "stale_after_days": STALE_AFTER_DAYS,
                   "stale": age is not None and age >= STALE_AFTER_DAYS},
    }


if __name__ == "__main__":
    print(json.dumps(identity(Path(os.environ.get("FINANCEDESK_STATIC", "frontend/dist")))))
