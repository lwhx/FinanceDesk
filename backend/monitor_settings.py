"""Persistent monitoring and notification settings, never echo recipient secrets."""
import time
from sqlalchemy import select, update
from pydantic import BaseModel, Field

from .db import notification_batches as batches, notification_attempts as attempts
from .monitoring import MonitorConfig, NOTIFY_EVENTS, legacy_monitor_values
from .notifications import CHANNELS, destinations
from .settings import SettingsError


class MonitorInput(BaseModel):
    revision: int = Field(ge=1)
    enabled: bool
    notify: bool
    deadline: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}$")
    disk_used_pct: int = Field(ge=50, le=99)
    min_free_mib: int = Field(ge=0, le=1000000)
    daily_limit: int = Field(ge=1, le=100)
    events: list[str] = Field(max_length=len(NOTIFY_EVENTS))
    serverchan_key: str | None = Field(default=None,max_length=220)
    telegram_token: str | None = Field(default=None,max_length=200)
    telegram_chat: str | None = Field(default=None,max_length=32)


def initialize_monitor(store):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if store.read("monitor",conn) is None:
            store.write(conn,"monitor",legacy_monitor_values())


def runtime_state(values):
    try:
        config=MonitorConfig.from_values(values)
        channels,states=destinations(config.enabled and config.notify,values)
        return config,channels,states,None
    except (ValueError,TypeError,AttributeError):
        return MonitorConfig(),{},{k:"disabled" for k in CHANNELS},"invalid_monitor_config"


def public_settings(store):
    values,revision=store.versioned("monitor")
    config,_,_,error=runtime_state(values)
    _,provider_states=destinations(True,values)
    return {"revision":revision,"enabled":config.enabled,"notify":config.notify,
            "deadline":config.deadline.strftime("%H:%M"),"disk_used_pct":config.disk_used_pct,
            "min_free_mib":config.min_free_mib,"daily_limit":config.daily_limit,
            "events":list(config.events),"available_events":list(NOTIFY_EVENTS),"config_error":error,
            "serverchan_key_configured":bool(values.get("serverchan_key")),
            "telegram_token_configured":bool(values.get("telegram_token")),
            "telegram_chat_configured":bool(values.get("telegram_chat")),
            "provider_states":provider_states}


def expire_old_queue(conn,old,values):
    old_config,old_channels,_,_=runtime_state(old)
    new_config,new_channels,_,_=runtime_state(values)
    recipients={k for k in CHANNELS if old_channels.get(k)!=new_channels.get(k)}
    conditions=[]
    if recipients:
        conditions.append(batches.c.channel.in_(recipients))
    # Changing selected event types invalidates previously generated alert summaries.
    if set(old_config.events)!=set(new_config.events):
        conditions.append(batches.c.kind=="alert")
    if not conditions:
        return
    from sqlalchemy import or_
    criteria=(batches.c.status.in_(("pending","sending")),or_(*conditions))
    affected=select(batches.c.id).where(*criteria)
    conn.execute(update(attempts).where(attempts.c.batch_id.in_(affected),
        attempts.c.status=="sending").values(status="unknown",error_code="settings_changed"))
    conn.execute(update(batches).where(*criteria).values(
        status="expired",last_error="settings_changed",finished_at=int(time.time())))


def save_settings(store,monitor,body):
    def save():
        with store.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            old,revision=store.versioned("monitor",conn)
            if revision!=body.revision:
                raise SettingsError("settings_conflict")
            values=body.model_dump(exclude={"revision"})
            for name in ("serverchan_key","telegram_token","telegram_chat"):
                value=values[name]
                values[name]=old.get(name,"") if value is None else value.strip()
            config,channels,states,error=runtime_state(values)
            if error:
                raise SettingsError("invalid_monitor_config",422)
            candidates,validation=destinations(True,values)
            if "invalid" in validation.values():
                raise SettingsError("invalid_notification_channel",422)
            if config.notify and not candidates:
                raise SettingsError("notification_channel_required",422)
            expire_old_queue(conn,old,values)
            store.write(conn,"monitor",values)
            return config,channels,states,None
    monitor.reconfigure(save)
    return public_settings(store)
