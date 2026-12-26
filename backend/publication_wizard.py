"""Explicit, atomic plan, incident and report subscription updates for the admin console."""
import hashlib
import json
from typing import Literal

from pydantic import Field, field_validator

from .crypto import CryptoError
from .notifications import destinations_from_values
from .publication_center import PLANS, settings_revision
from .publication_plans import KEY, PlansUpdate, read_plans
from .settings import SettingsError

Session = Literal["pre_market", "intraday", "post_market"]
PURPOSE = "publication-wizard"


class Wizard(PlansUpdate):
    settings_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    monitor_sessions: list[Session] = Field(max_length=3)
    alert_sessions: list[Session] = Field(max_length=3)
    report_sessions: list[Session] = Field(max_length=3)

    @field_validator("monitor_sessions", "alert_sessions", "report_sessions")
    @classmethod
    def unique(cls, selected):
        if len(set(selected)) != len(selected):
            raise ValueError("duplicate_session")
        return selected


class WizardCommit(Wizard):
    confirmation: str = Field(min_length=1, max_length=256)


def configure(store, body: Wizard, *, preview: bool):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if preview else "BEGIN IMMEDIATE")
        plans, revision = read_plans(conn)
        snapshot = store.read_snapshot(conn)
        if revision != body.revision or settings_revision(snapshot) != body.settings_revision:
            raise SettingsError("publication_settings_changed", status=409)

        current = snapshot.notify
        channels, _ = destinations_from_values(current.enabled, current.serverchan_sendkey,
                                               current.telegram_bot_token, current.telegram_chat_id)
        if set(body.report_sessions).difference(current.report_sessions) and "serverchan" not in channels:
            raise SettingsError("publication_serverchan_required")
        rules = dict(snapshot.monitor.rules)
        events = list(current.events)
        for session, (_, _, event) in PLANS.items():
            rules[event] = session in body.monitor_sessions
            if session in body.alert_sessions and event not in events:
                if not channels:
                    raise SettingsError("publication_channel_required")
                events.append(event)
            elif session not in body.alert_sessions and event in events:
                events.remove(event)

        proposed = store._resolve_notify(current, events=events, report_sessions=body.report_sessions)
        # Disabling a missing-report check also ends its active episodes, even
        # if the user preserves the notification preference for future use.
        stopped = {key for key, active in snapshot.monitor.rules.items() if active and not rules[key]}
        affected, trimmed = store._affected_batches(conn, current, proposed, stopped_rules=stopped)
        # Bind confirmation to this specific draft, active settings and queued items.
        draft = body.model_dump(exclude={"confirmation"})
        marker = hashlib.sha256(json.dumps([draft, affected, trimmed], sort_keys=True).encode()).hexdigest()
        plans_changed = body.changes_plans(plans)
        changed = plans_changed or rules != snapshot.monitor.rules or proposed != current
        if preview:
            return {"confirmation": store.crypto.encrypt(PURPOSE, marker),
                    "plans_changed": plans_changed, "changed": changed,
                    "expired": len(affected) - len(trimmed), "trimmed": len(trimmed),
                    "reports": sum(row[2] == "report" for row in affected),
                    "sending": sum(row[1] == "sending" for row in affected)}
        try:
            confirmed = isinstance(body, WizardCommit) and store.crypto.decrypt(PURPOSE, body.confirmation) == marker
        except CryptoError:
            confirmed = False
        if not confirmed:
            raise SettingsError("publication_preview_changed", status=409)

        if not changed:
            return {"plans_revision": revision}
        writes = {KEY: body.plans.model_dump()} if plans_changed else {}
        if rules != snapshot.monitor.rules:
            writes["monitor.rules"] = rules
        store._upsert_entries(conn, writes)
        if proposed != current:
            store.apply_notify(conn, proposed, affected, trimmed)
        elif affected:
            store.apply_queue(conn, affected, trimmed)
        _, saved = read_plans(conn)
    snap = store.reload()
    if "monitor.rules" in writes:
        store._notify("monitor", snap)
    if proposed != current:
        store._notify("notify", snap)
    return {"plans_revision": saved}
