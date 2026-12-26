"""单工作线程、支持动态配置热重载与重启恢复的每日 WebDAV 备份调度器。"""
import os
import sqlite3
from sqlalchemy.exc import OperationalError
import time
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from zoneinfo import ZoneInfo

from filelock import FileLock, Timeout
from sqlalchemy import insert, select, update

from .db import backup_runs
from .schemas import SH
from .settings import backup_revision, backup_schedule_start, backup_target_after
from .webdav_backup import BackupConfig, BackupError, backup_to_webdav

MAX_ATTEMPTS = 3
RETRY_SECONDS = 900
GRACE_SECONDS = 3600


def _pending_schedule(conn, now, at, cutoff, *, monitor=False, managed=True):
    """One automatic success per target and local day, even if its clock time changes."""
    # Count real elapsed seconds across midnight and timezone transitions.
    reference = now.timestamp() - (GRACE_SECONDS if monitor else 0)
    day = datetime.fromtimestamp(reference, now.tzinfo).date()
    due = datetime.combine(day, at, tzinfo=now.tzinfo)
    if reference < due.timestamp():
        if not monitor:
            return None  # The worker only catches up today's job.
        day -= timedelta(days=1)
        due = datetime.combine(day, at, tzinfo=now.tzinfo)
    activated = backup_schedule_start(conn, now.tzinfo) if managed else None
    if activated:
        if day < activated.date() or reference < activated.timestamp():
            return None
        if activated.timestamp() > due.timestamp():
            due = activated
    c = backup_runs.c
    rows = conn.execute(select(c.status, c.started_at, c.finished_at).where(
        c.id > cutoff, c.backup_day == day.isoformat(), c.trigger == "scheduled"
    ).order_by(c.id.desc())).mappings().all()
    if any(row["status"] == "success" for row in rows):
        return None
    return due, rows


def backup_overdue(conn, now, at, cutoff):
    window = _pending_schedule(conn, now, at, cutoff, monitor=True)
    if window is None:
        return False
    due, _ = window
    # A later verified backup (including a manual one) resolves an alert but
    # does not use today's automatic retry budget.
    return conn.scalar(select(backup_runs.c.id).where(
        backup_runs.c.id > cutoff, backup_runs.c.status == "success",
        backup_runs.c.finished_at >= int(due.timestamp())).limit(1)) is None


class BackupManager:
    def __init__(self, engine, config=None, settings_store=None):
        self.engine = engine
        self.source = Path(engine.url.database).resolve()
        self.file_lock = FileLock(str(self.source) + ".backup.lock", timeout=0)
        self.settings_store = settings_store
        self.stop_event = Event()
        self.wake = Event()
        self.guard = Lock()
        self._queued_revision = None
        self.manual_cancelled_at = None
        self.manual_error = None
        self.waiting_for_lock = False
        self.running = False
        self.thread = None
        self.tz_name = "Asia/Shanghai"
        self.tz = SH
        self.enabled = False
        self.config = None
        self.config_error = None

        if settings_store is not None:
            snap = settings_store.snapshot()
            self.reload(snap.backup, snap.general.timezone)
            settings_store.subscribe(self._on_settings_change)
        else:
            self.enabled = config is not None or os.environ.get("WEBDAV_BACKUP_ENABLED", "0") == "1"
            self.config = config
            if self.enabled and self.config is None:
                try:
                    self.config = BackupConfig.from_env()
                except BackupError as exc:
                    self.config_error = exc.code

    def _on_settings_change(self, section, snap):
        if section in ("backup", "system"):
            self.reload(snap.backup, snap.general.timezone)

    def reload(self, backup_settings, tz_name="Asia/Shanghai"):
        """线程安全地应用新配置并立即唤醒后台调度线程。"""
        new_enabled = bool(backup_settings.enabled)
        new_config = None
        new_error = None
        if new_enabled:
            try:
                new_config = BackupConfig.from_settings(backup_settings)
            except BackupError as exc:
                new_error = exc.code
        try:
            new_tz = ZoneInfo(tz_name)
        except Exception:
            tz_name = "Asia/Shanghai"
            new_tz = SH
        with self.guard:
            # Never redirect a queued upload when the administrator changes the
            # saved settings. In-flight runs already claimed their original target.
            if self._queued_revision is not None and (
                    not new_config or new_config.revision != self._queued_revision):
                self._queued_revision = None
                self.waiting_for_lock = False
                self.manual_cancelled_at = int(time.time())
            self.enabled = new_enabled
            self.config = new_config
            self.config_error = new_error
            self.tz_name = tz_name
            self.tz = new_tz
        self.wake.set()

    def _snapshot_config(self):
        with self.guard:
            return self.enabled, self.config, self.config_error, self.tz_name, self.tz

    def snapshot_runtime(self):
        """线程安全地向监控模块提供只读运行期状态快照。"""
        with self.guard:
            return self.enabled, self.config, self.tz

    def start(self):
        # 接入配置中心时常驻后台线程，确保网页动态启用备份后无需重启容器
        if (self.settings_store is not None or self.config is not None) and self.thread is None:
            self.thread = Thread(target=self.loop, name="webdav-backup", daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=3)

    def request(self, revision=None):
        with self.guard:
            cfg = self.config
            if not cfg or not self.thread or not self.thread.is_alive():
                return False, "backup_not_configured"
            if revision is not None and revision != cfg.revision:
                return False, "backup_settings_changed"
            if self._queued_revision is not None or self.running:
                return False, "backup_busy"
            self._queued_revision = cfg.revision
            self.manual_cancelled_at = None
            self.manual_error = None
        self.wake.set()
        return True, None

    def status(self):
        with self.guard:
            queued, running = self._queued_revision is not None, self.running
            cancelled_at = self.manual_cancelled_at
            manual_error = self.manual_error
            waiting_for_lock = self.waiting_for_lock
            enabled, cfg, config_error, tz_name = self.enabled, self.config, self.config_error, self.tz_name
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            cutoff = backup_target_after(conn) if self.settings_store is not None else 0
            verified = conn.scalar(select(backup_runs.c.id).where(
                backup_runs.c.id > cutoff, backup_runs.c.status == "success").limit(1))
            rows = [dict(row, current_target=row.id > cutoff) for row in conn.execute(
                select(backup_runs).order_by(backup_runs.c.id.desc()).limit(50)).mappings()]
        return {
            "enabled": enabled,
            "configured": cfg is not None,
            "target_verified": verified is not None,
            "config_error": config_error,
            "schedule": cfg.at.strftime("%H:%M") if cfg else None,
            "timezone": tz_name,
            "keep": cfg.keep if cfg else None,
            "queued": queued,
            "waiting_for_lock": waiting_for_lock,
            "manual_cancelled_at": cancelled_at,
            "manual_error": manual_error,
            "running": running or any(r["status"] == "running" for r in rows),
            "runs": rows,
        }

    def recover_interrupted(self):
        try:
            with self.file_lock:
                with self.engine.begin() as conn:
                    conn.execute(update(backup_runs).where(backup_runs.c.status == "running").values(
                        status="failed", finished_at=int(time.time()), error_code="interrupted"))
        except Timeout:
            pass

    def due(self, now=None):
        _, cfg, _, _, tz = self._snapshot_config()
        if cfg is None:
            return False
        now = now or datetime.now(tz)
        now = now.astimezone(tz) if now.tzinfo else now.replace(tzinfo=tz)
        with self.engine.connect() as conn:
            managed = self.settings_store is not None
            cutoff = backup_target_after(conn) if managed else 0
            window = _pending_schedule(conn, now, cfg.at, cutoff, managed=managed)
        if window is None:
            return False
        _, rows = window
        if len(rows) >= MAX_ATTEMPTS:
            return False
        if rows and rows[0]["status"] == "running":
            return False
        return not rows or now.timestamp() - (rows[0]["finished_at"] or rows[0]["started_at"]) >= RETRY_SECONDS

    def run_once(self, trigger, *, expected_revision=None):
        if trigger not in ("manual", "scheduled"):
            raise ValueError("invalid trigger")
        _, cfg, _, _, tz = self._snapshot_config()
        if expected_revision is not None and (not cfg or cfg.revision != expected_revision):
            return {"status": "skipped"}
        if not cfg:
            return {"status": "failed", "error_code": "backup_not_configured"}
        try:
            with self.file_lock:
                if trigger == "scheduled" and not self.due():
                    return {"status": "skipped"}
                # The queue already holds the running flag until cancellation
                # or the final upload result has been accounted for.
                if expected_revision is not None:
                    return self._execute(trigger, cfg, tz)
                with self.guard:
                    self.running = True
                try:
                    return self._execute(trigger, cfg, tz)
                finally:
                    with self.guard:
                        self.running = False
        except Timeout:
            return {"status": "busy", "error_code": "backup_busy"}

    def _execute(self, trigger, cfg, tz):
        started = int(time.time())
        today = datetime.now(tz).date().isoformat()
        with self.engine.begin() as conn:
            # Only retry before the claim. Never repeat a possibly completed upload.
            try:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            except OperationalError as exc:
                if (getattr(exc.orig, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    return {"status": "busy", "error_code": "database_busy"}
                raise
            if self.settings_store is not None and backup_revision(conn) != cfg.revision:
                return {"status": "skipped"}
            cutoff = backup_target_after(conn) if self.settings_store is not None else 0
            run_id = conn.execute(insert(backup_runs).values(
                backup_day=today, trigger=trigger, started_at=started, status="running")).inserted_primary_key[0]
            names = set(conn.execute(select(backup_runs.c.filename).where(
                backup_runs.c.id > cutoff, backup_runs.c.status == "success", backup_runs.c.filename.is_not(None))).scalars())
        try:
            info = backup_to_webdav(self.source, cfg, names)
            result = {"status": "success", **info}
        except BackupError as exc:
            result = {"status": "failed", "error_code": exc.code}
        except Exception:
            # 绝不记录 URL、凭据、响应体或私有投研数据
            result = {"status": "failed", "error_code": "backup_internal_error"}
        with self.engine.begin() as conn:
            conn.execute(update(backup_runs).where(backup_runs.c.id == run_id).values(
                **result, finished_at=int(time.time())))
        return result

    def _run_queued(self):
        with self.guard:
            revision = self._queued_revision
            if revision is None:
                return False
            self._queued_revision = None
            self.waiting_for_lock = False
            self.running = True
        outcome = None
        try:
            # The configuration can also change between dequeue and BEGIN IMMEDIATE.
            outcome = self.run_once("manual", expected_revision=revision)["status"]
        finally:
            with self.guard:
                self.running = False
                if outcome == "busy" and self.config and self.config.revision == revision:
                    # Retry on the next worker tick without spinning or accepting
                    # a second request. Never rebind to a replacement target.
                    self._queued_revision = revision
                    self.waiting_for_lock = True
                elif outcome is None:
                    self.manual_error = "manual_result_unknown"
                elif outcome in ("busy", "skipped"):
                    self.manual_cancelled_at = int(time.time())
        return True

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.recover_interrupted()
                if not self._run_queued() and self.due():
                    self.run_once("scheduled")
            except Exception:
                pass
            self.wake.wait(30)
            self.wake.clear()
