"""Invalidate derived market views on committed calendar and daily-bar changes."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .db import app_settings

_KEY = "market.revision"


def market_revision(conn):
    value = conn.scalar(select(app_settings.c.value).where(
        app_settings.c.key == _KEY, app_settings.c.is_secret == 0))
    # The setting stores a JSON string. Do not return arbitrary setting values.
    if value and len(value) == 34 and all(c in "0123456789abcdef" for c in value[1:-1]):
        return value[1:-1]
    return "initial"


def mark_market_changed(conn):
    stamp = datetime.now(timezone.utc).isoformat()
    values = dict(value=f'"{uuid4().hex}"', is_secret=0, updated_at=stamp)
    stmt = insert(app_settings).values(key=_KEY, **values)
    conn.execute(stmt.on_conflict_do_update(index_elements=[app_settings.c.key], set_=values))
