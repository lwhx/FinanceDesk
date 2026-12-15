"""Single-worker, restart-safe daily backup scheduler."""
import os
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Lock, Thread
from types import SimpleNamespace

from filelock import FileLock, Timeout
from sqlalchemy import and_, insert, select, update
from .db import backup_runs
from .schemas import SH
from .webdav_backup import BackupConfig, BackupError, backup_to_webdav

MAX_ATTEMPTS = 3
RETRY_SECONDS = 900


class BackupManager:
    def __init__(self, engine, config=None, configured_state=None):
        self.engine = engine
        self.source = Path(engine.url.database).resolve()
        self.file_lock = FileLock(str(self.source)+".backup.lock", timeout=0)
        self.enabled = config is not None or os.environ.get("WEBDAV_BACKUP_ENABLED", "0") == "1"
        self.config = config
        self.config_error = None
        if self.enabled and self.config is None:
            try:
                self.config = BackupConfig.from_env()
            except BackupError as exc:
                self.config_error = exc.code
        if configured_state is not None:
            self.enabled, self.config, self.config_error = configured_state
        self.stop_event = Event()
        self.wake = Event()
        self.guard = Lock()
        self.queued = False
        self.running = False
        self.thread = None

    def start(self):
        if self.thread is None:
            self.thread = Thread(target=self.loop, name="webdav-backup", daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=3)

    def snapshot_config(self):
        with self.guard:
            return SimpleNamespace(enabled=self.enabled, config=self.config,
                                   config_error=self.config_error)

    def reconfigure(self, save):
        # Do not change the destination or encryption context of a queued/running job.
        try:
            with self.file_lock:
                with self.guard:
                    if self.queued or self.running:
                        raise BackupError("backup_busy")
                    self.enabled, self.config, self.config_error = save()
        except Timeout:
            raise BackupError("backup_busy") from None
        self.wake.set()

    def request(self):
        with self.guard:
            if not self.config or not self.thread or not self.thread.is_alive():
                return False, "backup_not_configured"
            if self.queued or self.running:
                return False, "backup_busy"
            self.queued = True
        self.wake.set()
        return True, None

    def status(self):
        with self.guard:
            queued, running = self.queued, self.running
            enabled, config, error = self.enabled, self.config, self.config_error
        with self.engine.connect() as conn:
            rows = [dict(row) for row in conn.execute(select(backup_runs).order_by(
                backup_runs.c.id.desc()).limit(50)).mappings()]
        return {"enabled":enabled,"configured":config is not None,
                "config_error":error,"schedule":config.at.strftime("%H:%M") if config else None,
                "timezone":"Asia/Shanghai","keep":config.keep if config else None,
                "queued":queued,"running":running or any(r["status"]=="running" for r in rows),
                "runs":rows}

    def recover_interrupted(self):
        try:
            with self.file_lock:
                with self.engine.begin() as conn:
                    conn.execute(update(backup_runs).where(backup_runs.c.status=="running").values(
                        status="failed",finished_at=int(time.time()),error_code="interrupted"))
        except Timeout:
            pass

    def due(self, now=None):
        config = self.config
        if config is None:
            return False
        now = now or datetime.now(SH)
        if now.time() < config.at:
            return False
        with self.engine.connect() as conn:
            rows = list(conn.execute(select(backup_runs).where(
                backup_runs.c.backup_day == now.date().isoformat(),
                backup_runs.c.trigger == "scheduled").order_by(backup_runs.c.id.desc())).mappings())
        if len(rows) >= MAX_ATTEMPTS or any(r["status"]=="success" for r in rows):
            return False
        if rows and rows[0]["status"]=="running":
            return False
        return not rows or now.timestamp() - (rows[0]["finished_at"] or rows[0]["started_at"]) >= RETRY_SECONDS

    def run_once(self, trigger):
        if trigger not in ("manual", "scheduled"):
            raise ValueError("invalid trigger")
        try:
            with self.file_lock:
                with self.guard:
                    if not self.config:
                        return {"status":"failed","error_code":"backup_not_configured"}
                    if trigger == "scheduled" and (self.queued or not self.due()):
                        return {"status":"skipped"}
                    if trigger == "manual":
                        self.queued = False
                    self.running = True
                    config = self.config
                try:
                    return self._execute(trigger, config)
                finally:
                    with self.guard:
                        self.running = False
        except Timeout:
            return {"status":"busy","error_code":"backup_busy"}

    def _execute(self, trigger, config):
        started = int(time.time())
        today = datetime.now(SH).date().isoformat()
        with self.engine.begin() as conn:
            run_id = conn.execute(insert(backup_runs).values(
                backup_day=today,trigger=trigger,started_at=started,status="running")).inserted_primary_key[0]
            names = set(conn.execute(select(backup_runs.c.filename).where(
                backup_runs.c.status=="success",backup_runs.c.filename.is_not(None))).scalars())
        try:
            info = backup_to_webdav(self.source,config,names)
            result = {"status":"success",**info}
        except BackupError as exc:
            result = {"status":"failed","error_code":exc.code}
        except Exception:
            # Do not log URL, credentials, response content or private report data.
            result = {"status":"failed","error_code":"backup_internal_error"}
        with self.engine.begin() as conn:
            conn.execute(update(backup_runs).where(backup_runs.c.id==run_id).values(
                **result,finished_at=int(time.time())))
        return result

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.recover_interrupted()
                with self.guard:
                    manual = self.queued
                if manual:
                    self.run_once("manual")
                elif self.due():
                    self.run_once("scheduled")
            except Exception:
                # Transient DB errors are retried on the next scheduler tick.
                pass
            self.wake.wait(30)
            self.wake.clear()
