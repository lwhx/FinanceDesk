"""Rehearse restoration of the newest standalone CLI snapshot in isolation."""
import hashlib
import logging
from datetime import datetime, timezone, timedelta

from . import admin_history
import os
import shutil
import sqlite3
import stat
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from .webdav_backup import BackupError, _stage_restored_copy, check_database

ROOT = Path("/backups")
_LOCK = threading.Lock()


def candidates(directory, live):
    active = os.stat(live) if live else None
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.lower().endswith((".sqlite", ".sqlite3", ".db")):
                meta = entry.stat(follow_symlinks=False)
                if (stat.S_ISREG(meta.st_mode) and meta.st_size and
                        (active is None or not os.path.samestat(meta, active))):
                    yield entry.name, meta


def in_use(directory, name):
    """Readiness and rehearsal must agree on the newest snapshot, even when busy."""
    for tail in ("-wal", "-journal", "-shm"):
        try:
            os.stat(name + tail, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            continue
        return True
    return False


def fingerprint(meta):
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns


def snapshot_id(meta):
    return hashlib.sha256(str(fingerprint(meta)).encode()).hexdigest()


def rehearse(live):
    # No path input from HTTP. Pin the directory and file before copying.
    if not _LOCK.acquire(blocking=False):
        raise BackupError("drill_busy")
    try:
        directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            newest = max(candidates(directory, live), key=lambda pair: (pair[1].st_mtime_ns, pair[0]), default=None)
            if not newest:
                raise BackupError("snapshot_missing")
            name, meta = newest
            with tempfile.TemporaryDirectory(prefix="fd-drill-") as folder:
                if shutil.disk_usage(folder).free < meta.st_size * 3 + 16 * 1024**2:
                    raise BackupError("drill_space")
                raw, restored = Path(folder) / "input.db", Path(folder) / "restored.db"
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                       dir_fd=directory), "rb") as source:
                    def stable():
                        if (fingerprint(os.fstat(source.fileno())) != fingerprint(meta) or
                                fingerprint(os.stat(name, dir_fd=directory, follow_symlinks=False)) != fingerprint(meta)):
                            raise BackupError("snapshot_changed")
                        if in_use(directory, name):
                            raise BackupError("snapshot_in_use")
                    stable()
                    with raw.open("xb") as target:
                        shutil.copyfileobj(source, target)
                    stable()
                # The existing restore path checks schema and integrity, clears
                # sessions and prevents replay of pending tasks on the copy.
                _stage_restored_copy(raw, restored)
                with closing(sqlite3.connect(restored.as_uri() + "?mode=ro", uri=True)) as db:
                    revision = check_database(db)
                    if db.execute("PRAGMA foreign_key_check").fetchone():
                        raise BackupError("restore_database_invalid")
                    count = db.execute("SELECT COUNT(*) FROM report_versions").fetchone()[0]
                return dict(verified=True, snapshot=snapshot_id(meta), modified=int(meta.st_mtime), size=meta.st_size,
                            revision=revision, versions=count)
        finally:
            os.close(directory)
    finally:
        _LOCK.release()


def policy(conn):
    history = admin_history.recent(conn, "drill_policy")
    return history[0] if history else dict(mode="webdav", interval=0, at=None)


def record(engine, automatic=False):
    try:
        entry = rehearse(engine.url.database)
    except BackupError as exc:
        entry = dict(verified=False, code=exc.code)
    except (OSError, sqlite3.Error):
        entry = dict(verified=False, code="snapshot_unreadable")
    if entry.get("code") != "drill_busy":
        with engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin_history.append(conn, "local_restore", {**entry, "automatic": automatic}, limit=20)
    return entry


def schedule(interval, results, claims, now):
    """Use the worker clock and the same retry/claim rules in readiness and execution."""
    if not interval:
        return {"due": False, "next_at": None, "retry": False, "claimed": False}
    retry = bool(results and not results[0]["verified"])
    next_at = (datetime.fromisoformat(results[0]["at"]) + timedelta(days=1 if retry else interval)
               if results else None)
    claimed = bool(claims and now < datetime.fromisoformat(claims[0]["at"]) + timedelta(hours=1)
                   and (not results or datetime.fromisoformat(results[0]["at"]) < datetime.fromisoformat(claims[0]["at"])))
    return dict(due=next_at is None or now >= next_at, next_at=next_at.isoformat() if next_at else None,
                retry=retry, claimed=claimed)


def run_due(engine):
    with engine.connect() as conn:
        if not policy(conn)["interval"]:
            return
    # Claim a slot before releasing the transaction for potentially slow disk I/O.
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        interval = policy(conn)["interval"]
        if not interval:
            return
        now = datetime.now(timezone.utc)
        claims = admin_history.recent(conn, "local_claim")
        state = schedule(interval, admin_history.recent(conn, "local_restore"), claims, now)
        if not state["due"] or state["claimed"]:
            return
        admin_history.append(conn, "local_claim", {}, limit=1)
    return record(engine, automatic=True)


def start_scheduler(engine):
    stop = threading.Event()

    def loop():
        while not stop.wait(300):
            try:
                run_due(engine)
            except Exception:
                logging.getLogger(__name__).warning("Local restore rehearsal could not run")

    worker = threading.Thread(target=loop, name="local-rehearsal", daemon=True)
    worker.start()

    def shutdown():
        stop.set()
        worker.join(timeout=3)

    return shutdown
