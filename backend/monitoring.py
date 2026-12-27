"""Local system monitor with durable incident episodes and bounded notification queue."""
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import date,datetime,time as clock,timedelta,timezone
from pathlib import Path
from threading import Event,Thread,Lock
from zoneinfo import ZoneInfo
from sqlalchemy import select,insert,update,func,case
from filelock import FileLock,Timeout
from .report_spaces import SESSION_NAMES, SESSIONS, formal_reports as reports, storage_key
from .db import (calendar,logs,backup_runs,monitor_incidents as incidents,
                 notification_batches as batches,notification_attempts as attempts)
from .schemas import SH
from . import admin_history
from .db import mcp_tokens
from .oauth_activity import activity
from .notifications import CHANNELS,alert_text,destinations,destinations_from_values,send_notification,NotificationError
from .portfolio import LedgerError
from .backup_scheduler import backup_overdue
from .settings import MONITOR_RULE_KEYS, backup_target_after, default_rules
from .oauth_activity import checks as oauth_checks
from .report_notifications import expire_superseded, latest_report_delivery, render_report, report_ref, slot_available

RETRY_SECONDS=900
MAX_ATTEMPTS=3
QUEUE_TTL=86400
LOOKBACK_DAYS=7
SUCCESS=("created","duplicate","updated")
MIB=1024**2


def _calendar_gaps(conn, start, end):
    known = set(conn.scalars(select(calendar.c.trade_date).where(
        calendar.c.trade_date.between(start.isoformat(), end.isoformat()), calendar.c.is_open.in_((0, 1)))))
    dates = ((start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1))
    return [day for day in dates if day not in known]


def future_calendar_gaps(conn, today):
    """The next 14 site dates must have a known open or closed state, independent of the view range."""
    return _calendar_gaps(conn, today + timedelta(days=1), today + timedelta(days=14))


def year_boundary_coverage(conn, today):
    """In Q4 preflight January even before it enters the 14-day window. Never infer holidays."""
    if 1 < today.month < 10:
        return None
    year = today.year if today.month == 1 else today.year + 1
    start, end = max(today, date(year, 1, 1)), date(year, 1, 31)
    return dict(year=year, start_date=start.isoformat(), end_date=end.isoformat(),
                missing=_calendar_gaps(conn, start, end))


@dataclass(frozen=True)
class MonitorConfig:
    enabled: bool=False
    notify: bool=False
    deadline: clock=clock(21,30)
    disk_used_pct: int=90
    min_free_mib: int=512
    daily_limit: int=5
    rules: dict[str,bool]=field(default_factory=default_rules)
    notify_events: tuple[str,...]=MONITOR_RULE_KEYS
    report_sessions: tuple[str,...]=()
    report_updates: bool=False
    report_excerpt: bool=False
    timezone: str="Asia/Shanghai"
    mcp_enabled: bool=True
    pre_market_deadline: clock=clock(9,15)
    intraday_deadline: clock=clock(10,15)
    notify_revision: str="initial"

    @classmethod
    def from_settings(cls, snap):
        mon=snap.monitor
        noti=snap.notify
        tz=snap.general.timezone
        return cls(
            enabled=mon.enabled,
            notify=noti.enabled,
            deadline=clock.fromisoformat(mon.report_deadline),
            pre_market_deadline=clock.fromisoformat(mon.pre_market_deadline),
            intraday_deadline=clock.fromisoformat(mon.intraday_deadline),
            disk_used_pct=mon.disk_used_pct,
            min_free_mib=mon.min_free_mib,
            daily_limit=noti.daily_limit,
            rules=dict(mon.rules),
            notify_events=tuple(noti.events),
            notify_revision=noti.revision,
            report_sessions=noti.report_sessions,
            report_updates=noti.report_updates,
            report_excerpt=noti.report_excerpt,
            timezone=tz,
            mcp_enabled=snap.mcp.enabled,
        )

    @classmethod
    def from_env(cls):
        values=[os.environ.get("MONITOR_ENABLED","0"),os.environ.get("NOTIFY_ENABLED","0")]
        if any(v not in ("0","1") for v in values):
            raise ValueError("invalid flag")
        deadline=clock.fromisoformat(os.environ.get("MONITOR_REPORT_DEADLINE","21:30"))
        disk=int(os.environ.get("MONITOR_DISK_USED_PCT","90"))
        free=int(os.environ.get("MONITOR_MIN_FREE_MIB","512"))
        limit=int(os.environ.get("NOTIFY_DAILY_LIMIT","5"))
        if deadline.tzinfo or deadline.second or deadline.microsecond or not 50<=disk<=99 or not 0<=free<=1000000 or not 1<=limit<=100:
            raise ValueError("invalid monitor config")
        return cls(values[0]=="1",values[1]=="1",deadline,disk,free,limit)


def day_start(now):
    tz=now.tzinfo or SH
    return int(datetime.combine(now.date(),clock(0),tzinfo=tz).timestamp())


def stamp(tz=SH):
    return datetime.now(tz)


def disk_info(directory):
    d=shutil.disk_usage(directory)
    return {"total_bytes":d.total,"free_bytes":d.free,"used_pct":round(d.used/d.total*100,2) if d.total else None}


def filter_pending_alerts(conn, now, cfg, site):
    """Do not retry resolved episodes, including batches queued before a restart."""
    pending = conn.execute(select(batches.c.id, batches.c.incident_ids).where(
        batches.c.status == "pending", batches.c.kind == "alert")).all()
    if not pending:
        return
    active = {row.id: row.message for row in conn.execute(
        select(incidents.c.id, incidents.c.kind, incidents.c.message).where(incidents.c.state == "active"))
        if row.kind not in MONITOR_RULE_KEYS or row.kind in cfg.notify_events}
    for batch_id, encoded in pending:
        ids = json.loads(encoded)
        remaining = [(i, active[i]) for i in ids if i in active]
        stmt = update(batches).where(batches.c.id == batch_id)
        if not remaining:
            conn.execute(stmt.values(status="expired", finished_at=int(now.timestamp()),
                                     last_error="incidents_cleared"))
        elif len(remaining) < len(ids):
            conn.execute(stmt.values(incident_ids=json.dumps([i for i, _ in remaining]),
                                     message=alert_text(now, cfg.timezone, site, remaining)))


def credential_deadlines(conn, now):
    for ident, end in conn.execute(select(mcp_tokens.c.id, mcp_tokens.c.expires_at)
                                  .where(mcp_tokens.c.status == "active", mcp_tokens.c.expires_at.is_not(None))):
        try:
            delta = (datetime.fromisoformat(end) - now).total_seconds()
        except (ValueError, TypeError):
            continue
        yield f"Bearer #{ident}", delta
    for grant in activity(conn, int(now.timestamp()))["grants"]:
        if grant["refresh_expires"]:
            yield "OAuth " + grant["ref"][:8], grant["refresh_expires"] - now.timestamp()


def make_checks(conn,now,config,backup,disk,active):
    """Returns explicit states: active, resolved, expired, or None (unknown)."""
    checks={}
    def check(key,kind,subject,state,message):
        if kind in config.rules and not config.rules[kind]:
            checks[key]=(kind,subject,"expired","规则已停用")
            return
        checks[key]=(kind,subject,state,message)
    due = {}
    for session, rule, deadline in (
        ("pre_market", "pre_market_missing", config.pre_market_deadline),
        ("intraday", "intraday_missing", config.intraday_deadline),
        ("post_market", "report_missing", config.deadline),
    ):
        # Retain the existing calendar check even if the closing alert is off.
        if session == "post_market" or config.rules.get(rule, False):
            cutoff = now.date() if now.time() >= deadline else now.date() - timedelta(days=1)
            due[rule] = (session, cutoff)
    days = {day for _, day in due.values()}
    for row in active:
        kind = row["kind"]
        if kind in ("report_missing", "pre_market_missing", "intraday_missing", "calendar_missing"):
            if kind != "calendar_missing" and kind not in due:
                check(row["incident_key"], kind, row["subject"], "expired", "规则已停用")
                continue
            try:
                days.add(date.fromisoformat(row["subject"]))
            except ValueError:
                pass
    active_keys = {row["incident_key"] for row in active}
    last_due = max(day for _, day in due.values())
    for day in sorted(days):
        ds = day.isoformat()
        calendar_key = "calendar_missing:" + ds
        is_open = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == ds))
        valid = 0 <= (last_due - day).days < LOOKBACK_DAYS
        calendar_state = "active" if is_open not in (0, 1) else "resolved"
        check(calendar_key, "calendar_missing", ds, calendar_state if valid else "expired",
              ds + " 缺少已确认的开闭市日历")
        for rule, (session, cutoff) in due.items():
            key = rule + ":" + ds
            # Revisit an unresolved calendar when its status becomes known.
            if day != cutoff and key not in active_keys and calendar_key not in active_keys:
                continue
            if not 0 <= (cutoff - day).days < LOOKBACK_DAYS:
                check(key, rule, ds, "expired", "超出监控窗口")
                continue
            archived = conn.scalar(select(reports.c.latest_version).where(
                reports.c.trade_date == ds, reports.c.report_type == storage_key(session)))
            missing = "resolved" if archived or is_open == 0 else "active" if is_open == 1 else None
            check(key, rule, ds, missing, ds + " " + SESSION_NAMES[session] + "超过截止时间仍未归档")

    # A successful delivery in another session must not mask an outstanding failure.
    for session in (*SESSIONS, "unknown"):
        last = conn.execute(select(logs.c.saved_at, logs.c.status).where(
            logs.c.source == "mcp", logs.c.is_test == 0, logs.c.report_type == session
        ).order_by(logs.c.id.desc()).limit(1)).mappings().first()
        state = "expired"
        if last:
            try:
                age = now.timestamp() - datetime.fromisoformat(last["saved_at"]).timestamp()
                if last["status"] in SUCCESS:
                    state = "resolved"
                elif 0 <= age < 86400:
                    state = "active"
            except (ValueError, TypeError):
                pass
        key = "mcp_publish" if session == "post_market" else "mcp_publish:" + session
        check(key, "mcp_publish", session, state,
              SESSION_NAMES.get(session, "未知时段") + "最近一次 MCP 投递失败，请检查投递记录")
    for kind, status, message in oauth_checks(conn, now, config.mcp_enabled):
        check(kind, kind, "chatgpt", status, message)
    if config.mcp_enabled and config.rules.get("credential_deadline"):
        for subject, seconds in credential_deadlines(conn, now):
            level = next((d for d in (1, 7, 30) if 0 < seconds <= d * 86400), None)
            if level:
                check(f"deadline:{subject}:{level}", "credential_deadline", subject, "active",
                      f"{subject} 将在 {level} 天内到期，请核对授权或续期")
    for incident in active:
        if incident["kind"] == "credential_deadline" and incident["incident_key"] not in checks:
            check(incident["incident_key"], "credential_deadline", incident["subject"], "resolved", "")
    if disk is not None:
        low=(disk["used_pct"] is not None and disk["used_pct"]>=config.disk_used_pct) or disk["free_bytes"]<config.min_free_mib*MIB
        # Hysteresis prevents repeated notifications near the threshold.
        if any(r["incident_key"]=="disk_space" for r in active):
            low=low or (disk["used_pct"] is not None and disk["used_pct"]>config.disk_used_pct-3) or (
                config.min_free_mib>0 and disk["free_bytes"]<(config.min_free_mib+128)*MIB)
        check("disk_space","disk_space","archive","active" if low else "resolved","数据库所在磁盘剩余空间不足")
        check("disk_probe","disk_probe","archive","resolved","磁盘容量检测失败")
    else:
        check("disk_probe","disk_probe","archive","active","磁盘容量检测失败")
    if hasattr(backup, "snapshot_runtime"):
        backup_enabled, backup_cfg, backup_tz = backup.snapshot_runtime()
    else:
        backup_enabled, backup_cfg, backup_tz = backup.enabled, backup.config, (now.tzinfo or SH)
    drill_due = backup_enabled and backup_cfg and config.rules.get("backup_drill") and admin_history.drills(conn, now)["due"]
    check("backup_drill", "backup_drill", "webdav", "active" if drill_due else "resolved",
          "当前备份配置近 30 天无成功恢复校验，请核对最新备份")
    if not backup_enabled:
        for kind in ("backup_config","backup_failed","backup_overdue","backup_retention"):
            check(kind,kind,"webdav","expired","备份未启用")
    elif backup_cfg is None:
        check("backup_config","backup_config","webdav","active","WebDAV 自动备份配置无效")
        for kind in ("backup_failed","backup_overdue","backup_retention"):
            check(kind,kind,"webdav",None,"备份配置未知")
    else:
        check("backup_config","backup_config","webdav","resolved","WebDAV 自动备份配置无效")
        cutoff = backup_target_after(conn)
        current_target = backup_runs.c.id > cutoff
        latest=conn.execute(select(backup_runs).where(current_target, backup_runs.c.status.in_(("success","failed")))
            .order_by(backup_runs.c.id.desc()).limit(1)).mappings().one_or_none()
        check("backup_failed","backup_failed","webdav","active" if latest and latest["status"]=="failed" else "resolved",
              "最近一次已结束的 WebDAV 备份失败")
        check("backup_retention","backup_retention","webdav","active" if latest and latest["status"]=="success" and latest["warning_code"] else
              "resolved" if not latest or latest["status"]=="success" else None,"WebDAV 备份已验证，但远端保留策略执行异常")
        due_tz = backup_tz or now.tzinfo or SH
        overdue = backup_overdue(conn, now.astimezone(due_tz), backup_cfg.at, cutoff)
        check("backup_overdue","backup_overdue","webdav","active" if overdue else "resolved","最近一次应完成的 WebDAV 备份尚无成功记录")
    return checks


class Monitor:
    def __init__(self,engine,backup,config=None,channels=None,sender=None,settings_store=None):
        self.engine,self.backup=engine,backup
        self.settings_store=settings_store
        self.config_error=None
        self.site_name="FinanceDesk"
        self.tz=SH
        self.guard=Lock()
        self._explicit_channels=channels
        if settings_store is not None:
            self.config=MonitorConfig()
            self.channels={}
            self.channel_states={k:"disabled" for k in CHANNELS}
            self.reload(settings_store.snapshot())
            settings_store.subscribe(self._on_settings_change)
        else:
            try:
                self.config=config or MonitorConfig.from_env()
            except (ValueError,TypeError):
                self.config=MonitorConfig()
                self.config_error="invalid_monitor_config"
            if channels is None:
                self.channels,self.channel_states=destinations(self.config.notify)
            else:
                self.channels=channels if self.config.notify else {}
                self.channel_states={k:"configured" if k in self.channels else "disabled" for k in CHANNELS}
        self.sender=sender or send_notification
        self.directory=Path(engine.url.database).resolve().parent
        self.file_lock=FileLock(str(Path(engine.url.database).resolve())+".monitor.lock",timeout=0)
        self.stop_event=Event()
        self.wake=Event()
        self.thread=None
        self.last_check=None
        self.last_error=None
        self.last_disk=None

    def _on_settings_change(self,section,snap):
        if section in ("monitor","notify","system","mcp"):
            self.reload(snap)

    def reload(self,snap):
        new_cfg=MonitorConfig.from_settings(snap)
        if self._explicit_channels is None:
            new_channels,new_states=destinations_from_values(
                new_cfg.notify,
                snap.notify.serverchan_sendkey,
                snap.notify.telegram_bot_token,
                snap.notify.telegram_chat_id,
            )
        else:
            new_channels=self._explicit_channels if new_cfg.notify else {}
            new_states={k:"configured" if k in new_channels else "disabled" for k in CHANNELS}
        try:
            new_tz=ZoneInfo(new_cfg.timezone)
        except Exception:
            new_tz=SH
        with self.guard:
            self.config=new_cfg
            self.config_error=None
            self.channels=new_channels
            self.channel_states=new_states
            self.site_name=snap.general.site_name
            self.tz=new_tz
        if hasattr(self,"wake"):
            self.wake.set()

    def _runtime(self):
        with self.guard:
            return self.config,dict(self.channels),dict(self.channel_states),self.site_name,self.tz

    def start(self):
        if (self.settings_store is not None or self.config.enabled or self.config.notify) and self.thread is None:
            self.thread=Thread(target=self.loop,daemon=True,name="system-monitor")
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=2)

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Timeout:
                pass
            except Exception:
                with self.guard:
                    self.last_error="monitor_check_failed"
            self.wake.wait(60)
            self.wake.clear()

    def after_publish(self, result):
        # Wake only after the archive transaction has committed. The durable queue
        # also drains on the next regular check after a process restart.
        if (result.get("status") in ("created", "updated") and not result.get("is_test")
                and result.get("report_type") in self.config.report_sessions):
            self.wake.set()

    def enqueue(self,conn,channel,kind,ids,message,ts):
        return conn.execute(insert(batches).values(channel=channel,kind=kind,
            incident_ids=json.dumps(ids),message=message,status="pending",created_at=ts,
            next_attempt=ts,attempts=0)).inserted_primary_key[0]

    def refresh_incidents(self,now):
        cfg,channels,_,site_name,_=self._runtime()
        ts=int(now.timestamp())
        try:
            disk=disk_info(self.directory)
        except OSError:
            disk=None
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            active=[dict(x) for x in conn.execute(select(incidents).where(incidents.c.state=="active")).mappings()]
            # Keep one active episode per rule key, even after importing an
            # archive with duplicate episodes. Do not record a false recovery.
            by_key = {}
            for row in sorted(active, key=lambda x: (x["first_seen"], x["id"])):
                if row["incident_key"] in by_key:
                    conn.execute(update(incidents).where(incidents.c.id == row["id"]).values(
                        state="expired", finished_at=ts, last_seen=ts))
                else:
                    by_key[row["incident_key"]] = row
            active = list(by_key.values())
            new=[]
            for key,(kind,subject,state,message) in make_checks(conn,now,cfg,self.backup,disk,active).items():
                existing=by_key.get(key)
                if state=="active":
                    if existing:
                        conn.execute(update(incidents).where(incidents.c.id==existing["id"]).values(last_seen=ts))
                    else:
                        identity=conn.execute(insert(incidents).values(incident_key=key,kind=kind,subject=subject,
                            message=message,state="active",first_seen=ts,last_seen=ts)).inserted_primary_key[0]
                        if kind not in MONITOR_RULE_KEYS or kind in cfg.notify_events:
                            new.append((identity,message))
                elif state in ("resolved","expired") and existing:
                    conn.execute(update(incidents).where(incidents.c.id==existing["id"]).values(
                        state=state,finished_at=ts,last_seen=ts))
            filter_pending_alerts(conn, now, cfg, site_name)
            # Combine each check's new episodes into one message per enabled provider.
            if new:
                for channel in channels:
                    for index in range(0,len(new),12):
                        chunk=new[index:index+12]
                        text = alert_text(now, cfg.timezone, site_name, chunk)
                        self.enqueue(conn,channel,"alert",[i for i,_ in chunk],text,ts)
        with self.guard:
            self.last_check=ts
            self.last_error=None
            self.last_disk=disk

    def recover(self,conn,ts):
        # File lock guarantees there is no concurrent sender from this installation.
        for row in conn.execute(select(batches).where(batches.c.status=="sending")).mappings().all():
            terminal=row["attempts"]>=MAX_ATTEMPTS or ts-row["created_at"]>=QUEUE_TTL
            conn.execute(update(attempts).where(attempts.c.batch_id==row["id"],attempts.c.status=="sending")
                .values(status="unknown",error_code="interrupted"))
            conn.execute(update(batches).where(batches.c.id==row["id"]).values(
                status="failed" if terminal else "pending",last_error="interrupted",
                next_attempt=ts+RETRY_SECONDS,finished_at=ts if terminal else None))
        conn.execute(update(batches).where(batches.c.status=="pending",batches.c.created_at<=ts-QUEUE_TTL)
                     .values(status="expired",finished_at=ts,last_error="queue_expired"))

    def used_today(self,conn,channel,now):
        return conn.execute(select(func.count()).select_from(attempts).where(
            attempts.c.channel==channel,attempts.c.attempted_at>=day_start(now))).scalar_one()

    def reserve(self,channel,now,allow_alerts=True):
        ts=int(now.timestamp())
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            # Also handle queues inherited from earlier releases or interrupted sends.
            if channel == "serverchan":
                expire_superseded(conn, ts)
            if self.used_today(conn,channel,now)>=self.config.daily_limit:
                return None
            kinds=("test","report","alert") if self.config.enabled and allow_alerts else ("test","report")
            row=conn.execute(select(batches).where(batches.c.channel==channel,batches.c.status=="pending",
                batches.c.kind.in_(kinds), slot_available(), batches.c.next_attempt<=ts,batches.c.attempts<MAX_ATTEMPTS,
                batches.c.created_at>ts-QUEUE_TTL).order_by(
                    # An explicit user test should not wait behind old automatic messages.
                    (batches.c.kind=="test").desc(),batches.c.id).limit(1)).mappings().one_or_none()
            if row is None:
                return None
            row=dict(row)
            row["attempts"]+=1
            conn.execute(update(batches).where(batches.c.id==row["id"]).values(status="sending",attempts=row["attempts"]))
            attempt_id=conn.execute(insert(attempts).values(batch_id=row["id"],channel=channel,attempted_at=ts,
                status="sending")).inserted_primary_key[0]
            return row,attempt_id

    def deliver(self,channel,now,allow_alerts=True):
        cfg,channels,_,site_name,_=self._runtime()
        dest=channels.get(channel)
        if dest is None:
            return
        reservation=self.reserve(channel,now,allow_alerts)
        if reservation is None:
            return
        row,attempt_id=reservation
        delay=RETRY_SECONDS
        try:
            if row["kind"] == "report":
                if channel != "serverchan":
                    raise NotificationError("unknown_notification_channel")
                title, message = render_report(self.engine, row["message"], cfg)
            else:
                title = "测试通知" if row["kind"] == "test" else "异常提醒"
                message = row["message"]
            # A settings update can invalidate a reservation while a report is being read.
            current, routes, _, _, _ = self._runtime()
            if routes.get(channel) != dest:
                raise NotificationError("settings_changed")
            if row["kind"] == "report" and cfg.report_excerpt and not current.report_excerpt:
                title, message = render_report(self.engine, row["message"], current)
            # Recheck this reservation, not the entire set of subscriptions. Adding
            # other sessions must not discard it. A mixed alert can be narrowed
            # between reserve() and the network request, including during a retry.
            with self.engine.connect() as conn:
                queued = conn.scalar(select(batches.c.message).where(
                    batches.c.id == row["id"], batches.c.status == "sending"))
            if queued is None:
                raise NotificationError("settings_changed")
            if row["kind"] == "alert":
                message = queued
            self.sender(dest, site_name + " " + title, message)
            code,retryable=None,False
        except NotificationError as exc:
            code,retryable=exc.code,exc.retryable
            delay=max(delay,exc.retry_after)
        except Exception:
            code,retryable="notification_internal_error",False
        ts=int(now.timestamp())
        retry=bool(code and retryable and row["attempts"]<MAX_ATTEMPTS and ts-row["created_at"]+delay<QUEUE_TTL)
        with self.engine.begin() as conn:
            # An opt-out may have expired this reservation after the request left
            # the process. A real provider acknowledgement still applies to that
            # exact attempt. Failed or cancelled requests stay cancelled.
            attempt_open = attempts.c.status == "sending"
            batch_open = batches.c.status == "sending"
            if row["kind"] == "report" and code is None:
                attempt_open |= (attempts.c.status == "unknown") & (attempts.c.error_code == "settings_changed")
                batch_open |= (batches.c.status == "expired") & (batches.c.last_error == "settings_changed")
            recorded = conn.execute(update(attempts).where(attempts.c.id == attempt_id,
                attempts.c.batch_id == row["id"], attempt_open)
                .values(status="accepted" if code is None else "failed",error_code=code))
            completed = conn.execute(update(batches).where(batches.c.id == row["id"], batch_open,
                batches.c.attempts == row["attempts"], recorded.rowcount == 1).values(
                status="pending" if retry else "accepted" if code is None else "failed",
                last_error=code,next_attempt=ts+delay,finished_at=None if retry else ts))

            if completed.rowcount and row["kind"] == "report" and code is None:
                expire_superseded(conn, ts)

        # Multiple simultaneous publications may have shared one wake-up.
        # Recheck immediately after a send, still respecting daily limits and retry times.
        self.wake.set()

    def tick(self,now=None):
        cfg,channels,_,_,tz=self._runtime()
        if not cfg.enabled and not channels:
            return
        now=now or stamp(tz)
        with self.file_lock:
            with self.engine.begin() as conn:
                self.recover(conn,int(now.timestamp()))
            allow_alerts = cfg.enabled
            if cfg.enabled:
                try:
                    self.refresh_incidents(now)
                except Exception:
                    # A failed health check must neither send stale alerts nor block
                    # an independent test or a committed report notification.
                    with self.guard:
                        self.last_error="monitor_check_failed"
                    allow_alerts = False
            for channel in channels:
                if self.stop_event.is_set():
                    break
                self.deliver(channel,now,allow_alerts)

    def request_test(self,channel,now=None):
        cfg,channels,_,site_name,tz=self._runtime()
        if channel not in CHANNELS:
            raise LedgerError("unknown_notification_channel",422)
        if not cfg.notify:
            raise LedgerError("notifications_disabled")
        if channel not in channels:
            raise LedgerError("notification_not_configured")
        if not self.thread or not self.thread.is_alive():
            raise LedgerError("notification_worker_unavailable")
        now=now or stamp(tz)
        ts=int(now.timestamp())
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if self.used_today(conn,channel,now)>=cfg.daily_limit:
                raise LedgerError("notification_daily_limit")
            if conn.execute(select(batches.c.id).where(batches.c.channel==channel,batches.c.kind=="test",
                (batches.c.created_at>ts-300)|(batches.c.status.in_(("pending","sending")))).limit(1)).first():
                raise LedgerError("notification_test_busy")
            identity=self.enqueue(conn,channel,"test",[],"这是一条 "+site_name+" 通知通道测试消息，不包含任何投研数据。",ts)
        self.wake.set()
        return {"status":"queued","id":identity}

    def status(self,now=None):
        cfg,_,channel_states,_,tz=self._runtime()
        now=now or stamp(tz)
        with self.guard:
            checked,error,disk=self.last_check,self.last_error,self.last_disk
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            today = now.astimezone(tz).date()
            future_missing = future_calendar_gaps(conn, today)
            year_boundary = year_boundary_coverage(conn, today)
            active_by_kind = dict(conn.execute(select(incidents.c.kind, func.count())
                .where(incidents.c.state == "active").group_by(incidents.c.kind)).all())
            active_count = sum(active_by_kind.values())
            incident_rows=[dict(r) for r in conn.execute(select(incidents).order_by(
                (incidents.c.state=="active").desc(),incidents.c.id.desc()).limit(100)).mappings()]
            # Explicit projection excludes queue contents and recipient credentials.
            notification_rows=[dict(r) for r in conn.execute(select(batches.c.id,batches.c.channel,batches.c.kind,
                batches.c.status,batches.c.created_at,batches.c.attempts,batches.c.next_attempt,batches.c.last_error,
                batches.c.finished_at,case((batches.c.kind=="report", batches.c.message)).label("reference")
                ).order_by(batches.c.id.desc()).limit(50)).mappings()]
            for row in notification_rows:
                reference = row.pop("reference")
                if reference:
                    row.update(report_ref(reference))
            channels={}
            ts=int(now.timestamp())
            reset_at=day_start(now+timedelta(days=1))
            for k in CHANNELS:
                last_test=conn.execute(select(batches.c.created_at,batches.c.status).where(
                    batches.c.channel==k,batches.c.kind=="test").order_by(batches.c.id.desc()).limit(1)).first()
                channels[k]={"state":channel_states[k],"attempts_today":self.used_today(conn,k,now),
                    "daily_limit":cfg.daily_limit,"resets_at":reset_at,
                    "test_pending":bool(last_test and last_test.status in ("pending","sending")),
                    "test_available_at":last_test.created_at+300 if last_test and last_test.created_at+300>ts else None}
            deliveries = {name:latest_report_delivery(conn, name) for name in SESSIONS}
            latest = {name:entry and entry["trade_date"] for name, entry in deliveries.items()}
        for row in notification_rows:
            if row["status"] == "pending":
                channel = channels.get(row["channel"])
                blocked = channel and channel["attempts_today"] >= channel["daily_limit"]
                row["eligible_at"] = max(row["next_attempt"], reset_at if blocked else ts)
                row["expires_at"] = row["created_at"] + QUEUE_TTL
        return {"enabled":cfg.enabled,"notify_enabled":cfg.notify,"config_error":self.config_error,
                "future_missing":future_missing,"year_boundary":year_boundary,"notify_revision":cfg.notify_revision,
                "report_sessions":list(cfg.report_sessions),"report_updates":cfg.report_updates,
                "worker_running":bool(self.thread and self.thread.is_alive()),
                "pre_market_deadline":cfg.pre_market_deadline.strftime("%H:%M"),
                "intraday_deadline":cfg.intraday_deadline.strftime("%H:%M"),
                "report_deadline":cfg.deadline.strftime("%H:%M"),"timezone":cfg.timezone,
                "disk_used_threshold_pct":cfg.disk_used_pct,"min_free_mib":cfg.min_free_mib,
                "rules":dict(cfg.rules),"notify_events":list(cfg.notify_events),
                "last_check":checked,"last_error":error,"disk":disk,"database":"readable","latest_report_date":latest["post_market"],
                "latest_by_session":latest,"report_diagnostics":deliveries,
                "active_count":active_count,"active_by_kind":active_by_kind,"incidents":incident_rows,"notifications":notification_rows,"channels":channels}
