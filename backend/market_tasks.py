"""Saved backfill scopes. Recalculate progress against the archive on every read."""
from datetime import datetime, time
import json

from fastapi import HTTPException
from sqlalchemy import select

from .db import calendar, market_tasks
from .market_batches import BackfillPlan, plan
from .schemas import SH


def save_scope(conn, scope: BackfillPlan):
    if scope.end_date > datetime.now(SH).date():
        raise HTTPException(422, "invalid_range")
    data = scope.model_dump(mode="json")
    data["symbols"].sort(key=lambda s: (s["market"], s["code"]))
    key = json.dumps(data, sort_keys=True, separators=(",", ":"))
    task = conn.scalar(select(market_tasks.c.id).where(market_tasks.c.scope == key))
    if task is not None:
        return {"id": task, "existing": True}
    task = conn.execute(market_tasks.insert().values(
        scope=key, created_at=datetime.now(SH).isoformat())).inserted_primary_key[0]
    return {"id": task, "existing": False}


def describe(row):
    return {"id": row.id, "archived": bool(row.archived), "created_at": row.created_at,
            **json.loads(row.scope)}


def progress(conn, task_id):
    row = conn.execute(select(market_tasks).where(market_tasks.c.id == task_id)).one_or_none()
    if row is None:
        raise HTTPException(404, "task_missing")
    scope = BackfillPlan.model_validate_json(row.scope)
    now = datetime.now(SH)
    result = plan(conn, scope, include_portfolio=True, now=now)
    total = sum(r["sessions"] for r in result["symbols"])
    complete = sum(r["complete"] for r in result["symbols"])
    waiting = (scope.end_date == now.date() and now.time() < time(15)
               and conn.scalar(select(calendar.c.is_open).where(
                   calendar.c.trade_date == now.date().isoformat())) == 1)
    if result["next_step"] == "complete":
        if waiting:
            result["next_step"] = "await_close"
        elif not total:
            result["next_step"] = "no_sessions"
    return {**describe(row), **result, "total": total, "complete": complete, "waiting": waiting}
