"""Explicit expectations for external publishers. These settings never change alarms or tasks."""
from datetime import date, datetime, timezone

from pydantic import Field, StrictBool, field_validator
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .db import app_settings
from .portfolio import LedgerError
from .report_spaces import SESSIONS
from .schemas import StrictModel

KEY = "publications.plans"


class SessionPlan(StrictModel):
    enabled: StrictBool
    start_date: str | None = Field(max_length=10)

    @field_validator("start_date")
    @classmethod
    def calendar_date(cls, value):
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid_start_date")
        return value


class Plans(StrictModel):
    pre_market: SessionPlan
    intraday: SessionPlan
    post_market: SessionPlan


class PlansUpdate(StrictModel):
    revision: str = Field(min_length=1, max_length=40)
    plans: Plans
    confirm_all_dates: StrictBool = False

    def changes_plans(self, existing):
        # Inferred schedules serialize as three unrestricted rules for older clients.
        # Saving those same rules must not opt into counting all historical slots.
        return self.plans.model_dump() != existing or (self.revision == "initial" and self.confirm_all_dates)


def read_plans(conn):
    c = app_settings.c
    row = conn.execute(select(c.value, c.updated_at).where(c.key == KEY, c.is_secret == 0)).first()
    if not row:
        # Existing installations counted all three sessions, even when alerts were off.
        return {s: {"enabled": True, "start_date": None} for s in SESSIONS}, "initial"
    return Plans.model_validate_json(row.value).model_dump(), row.updated_at


def in_plan(plans, session, day):
    rule = plans[session]
    return rule["enabled"] and (not rule["start_date"] or day >= rule["start_date"])


def update_plans(engine, body):
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        existing, revision = read_plans(conn)
        if revision != body.revision:
            raise LedgerError("publication_plans_changed")
        if not body.changes_plans(existing):
            return {"plans": existing, "plans_revision": revision}
        values = dict(value=body.plans.model_dump_json(), updated_at=datetime.now(timezone.utc).isoformat())
        conn.execute(insert(app_settings).values(key=KEY, is_secret=0, **values)
                     .on_conflict_do_update(index_elements=[app_settings.c.key], set_=values))
    return {"plans": body.plans.model_dump(), "plans_revision": values["updated_at"]}
