"""Verified backups, retention, health and retry budget follow the current DAV settings."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from filelock import FileLock

from backend.backup_scheduler import BackupManager
from backend.crypto import ConfigCrypto, generate_master_key
from backend.db import backup_runs
from backend.deployment import maintenance
from backend.main import create_app
from backend.monitoring import MonitorConfig, make_checks
from backend.schemas import SH
from backend.security import password_hash
from backend.settings import SettingsStore, generate_backup_key
from backend.webdav_backup import BackupError
from test_archive import HEAD, ORIGIN, TOKEN, engine
from test_reliable_reports import login


@pytest.fixture
def setup(engine, monkeypatch):
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    store.update_backup(enabled=True, webdav_url="https://dav.example.invalid/backup/",
                        webdav_username="test-user", webdav_password="test-password",
                        generate_key=True, schedule_time="00:00", keep=1)
    manager = BackupManager(engine, settings_store=store)
    uploads = []

    def upload(source, config, names):
        uploads.append(names)
        return {"filename": f"upload-{len(uploads)}"}

    monkeypatch.setattr("backend.backup_scheduler.backup_to_webdav", upload)
    return store, manager, uploads


@pytest.mark.parametrize("change", [
    {"webdav_url": "https://dav.example.invalid/another"},
    {"webdav_username": "other"}, {"webdav_password": "updated"},
    {"generate_key": True}, {"encryption_key": generate_backup_key()},
])
def test_verification_schedule_and_retention_follow_target(engine, setup, change):
    store, manager, uploads = setup
    ctx = SimpleNamespace(engine=engine, backup_manager=manager)
    assert manager.run_once("scheduled")["status"] == "success"
    assert maintenance(ctx)["backup"]["last_success"] is not None
    old_cfg = manager.config
    store.update_backup(enabled=False)
    store.update_backup(enabled=True, keep=2, timeout=10, webdav_url=old_cfg.url.rstrip("/"))
    assert not manager.due() and manager.status()["target_verified"]
    store.update_backup(**change)
    assert manager.due() and not manager.status()["target_verified"]
    assert not manager.status()["runs"][0]["current_target"]
    assert maintenance(ctx)["backup"]["last_success"] is None
    # Stale worker had already read its configuration before the settings update.
    assert manager._execute("scheduled", old_cfg, SH)["status"] == "skipped"
    assert manager.run_once("scheduled")["status"] == "success"
    assert uploads == [set(), set()]
    assert manager.run_once("manual")["status"] == "success"
    assert uploads[-1] == {"upload-2"}
    status = manager.status()
    assert status["target_verified"] and [r["current_target"] for r in status["runs"]] == [True, True, False]
    assert "test-password" not in str(status) and "dav.example" not in str(status)
    assert not manager.due()
    assert maintenance(ctx)["backup"]["last_success"] is not None


def test_in_flight_switch_and_return_to_older_destination(engine, setup, monkeypatch):
    store, manager, _ = setup
    first = manager.config.url

    def switch(*args):
        store.update_backup(webdav_url="https://dav.example.invalid/second")
        return {"filename": "previous", "warning_code": "retention_current_missing"}

    monkeypatch.setattr("backend.backup_scheduler.backup_to_webdav", switch)
    assert manager.run_once("scheduled")["status"] == "success"
    assert manager.due() and not manager.status()["target_verified"]
    store.update_backup(webdav_url=first)
    restarted = BackupManager(engine, settings_store=store)
    assert restarted.due() and not restarted.status()["target_verified"]
    with engine.connect() as conn:
        # Returning to a previous destination starts a fresh one-hour grace period.
        now = datetime.now(SH)
        assert make_checks(conn, now, MonitorConfig(enabled=True), restarted, None, [])["backup_overdue"][2] == "resolved"
        checks = make_checks(conn, now + timedelta(hours=1), MonitorConfig(enabled=True), restarted,
                             None, [])
    assert checks["backup_overdue"][2] == "active"
    assert checks["backup_retention"][2] == "resolved"

    def fail(*args):
        raise BackupError("remote_verification_failed")

    monkeypatch.setattr("backend.backup_scheduler.backup_to_webdav", fail)
    assert restarted.run_once("scheduled")["status"] == "failed"
    assert not restarted.status()["target_verified"] and not restarted.due()
    store.update_backup(generate_key=True)
    assert restarted.due()


def test_manual_queue_is_bound_to_revision(setup):
    store, manager, uploads = setup
    manager.thread = SimpleNamespace(is_alive=lambda: True)
    revision = manager.config.revision
    assert manager.request(revision) == (True, None)
    assert manager.status()["queued"]
    assert manager.request() == (False, "backup_busy")
    store.update_backup(webdav_url="https://dav.example.invalid/second")
    assert not manager._run_queued() and not uploads
    assert manager.request(revision) == (False, "backup_settings_changed")
    status = manager.status()
    assert status["manual_cancelled_at"] and not status["queued"] and not status["runs"]
    # Legacy requests without a revision still pin the current configuration.
    assert manager.request() == (True, None)
    assert manager._run_queued() and uploads == [set()]
    assert manager.status()["manual_cancelled_at"] is None
    assert manager.request() == (True, None)
    store.update_backup(enabled=False)
    assert not manager._run_queued() and manager.status()["manual_cancelled_at"]
    store.update_backup(enabled=True)
    assert manager.status()["target_verified"] and len(uploads) == 1


def test_manual_queue_rechecks_target_after_dequeue(setup, monkeypatch):
    store, manager, uploads = setup
    manager.thread = SimpleNamespace(is_alive=lambda: True)
    assert manager.request()[0]
    execute = manager._execute

    def change_before_claim(trigger, cfg, tz):
        store.update_backup(generate_key=True)
        return execute(trigger, cfg, tz)

    monkeypatch.setattr(manager, "_execute", change_before_claim)
    assert manager._run_queued() and not uploads
    status = manager.status()
    assert status["manual_cancelled_at"] and not status["running"] and not status["runs"]


def test_first_plan_and_grace_across_midnight(engine, setup, monkeypatch):
    store, _, _ = setup
    first = datetime(2030, 1, 1, 23, 59, tzinfo=SH)
    freeze_settings(monkeypatch, first - timedelta(hours=2))
    store.update_backup(webdav_url="https://dav.example.invalid/new", schedule_time="23:59")
    manager = BackupManager(engine, settings_store=store)

    def overdue(now):
        with engine.connect() as conn:
            return make_checks(conn, now, MonitorConfig(enabled=True), manager, None, [])["backup_overdue"][2]

    assert not manager.due(first - timedelta(hours=1))
    assert overdue(first - timedelta(hours=1)) == "resolved"
    assert manager.due(first)
    assert overdue(first + timedelta(minutes=59)) == "resolved"
    assert overdue(first + timedelta(hours=1)) == "active"
    assert overdue(first + timedelta(hours=22)) == "active"


def test_backup_run_rejects_stale_form_and_keeps_legacy_post(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    client = TestClient(app)
    login(client)
    ctx = app.state.ctx
    ctx.backup_manager.thread = SimpleNamespace(is_alive=lambda: True)
    ctx.settings_store.update_backup(enabled=True, webdav_url="https://dav.example.invalid/backup/",
                                     webdav_username="test-user", webdav_password="test-password", generate_key=True)
    path = "/api/v1/backups/run"
    previous = client.get("/api/v1/settings/backup").json()["revision"]
    assert client.post(path, headers=HEAD, json={"revision": previous}).json()["status"] == "queued"
    ctx.settings_store.update_backup(generate_key=True)
    assert client.get("/api/v1/backups").json()["manual_cancelled_at"]
    stale = client.post(path, headers=HEAD, json={"revision": previous})
    assert stale.status_code == 409 and stale.json()["detail"] == "backup_settings_changed"
    assert client.post(path, headers=HEAD).json()["status"] == "queued"


def freeze_settings(monkeypatch, now):
    monkeypatch.setattr("backend.settings._utc_now", lambda: now.astimezone(timezone.utc).isoformat())


def overdue(manager, now):
    with manager.engine.connect() as conn:
        return make_checks(conn, now, MonitorConfig(enabled=True), manager, None, [])["backup_overdue"][2]


@pytest.mark.parametrize("change", ["enable", "switch", "earlier"])
@pytest.mark.parametrize("hour", [12, 23])
def test_late_schedule_grace_uses_activation_instant(engine, setup, monkeypatch, change, hour):
    store, manager, _ = setup
    activated = datetime(2030, 1, 1, hour, 52, 39, tzinfo=SH)
    freeze_settings(monkeypatch, activated - timedelta(days=2))
    store.update_backup(enabled=change != "enable", schedule_time="23:59" if change == "earlier" else "03:00")
    freeze_settings(monkeypatch, activated)
    store.update_backup(**{"switch": {"generate_key": True}, "enable": {"enabled": True},
                           "earlier": {"schedule_time": "03:00"}}[change])
    assert manager.due(activated)
    assert overdue(manager, activated + timedelta(seconds=1)) == "resolved"
    # Restarts and unrelated edits must not extend the grace window.
    freeze_settings(monkeypatch, activated + timedelta(minutes=15))
    store.update_backup(timeout=90)
    restarted = BackupManager(engine, settings_store=store)
    assert overdue(restarted, activated + timedelta(seconds=3599)) == "resolved"
    assert overdue(restarted, activated + timedelta(hours=1)) == "active"
    assert overdue(restarted, activated + timedelta(hours=2)) == "active"


def test_later_schedule_retains_same_day_automatic_success(engine, setup, monkeypatch):
    store, manager, _ = setup
    day = datetime(2030, 1, 1, 12, tzinfo=SH)
    freeze_settings(monkeypatch, day)
    store.update_backup(schedule_time="03:00")
    assert manager.due(day)
    with engine.begin() as conn:
        conn.execute(backup_runs.insert().values(backup_day=day.date().isoformat(), trigger="scheduled",
                     started_at=int(day.timestamp()), finished_at=int(day.timestamp())+60, status="success"))
    freeze_settings(monkeypatch, day + timedelta(minutes=10))
    store.update_backup(schedule_time="14:00")
    check = day + timedelta(hours=3)
    assert not manager.due(check)
    assert overdue(manager, check) == "resolved"
    # At the next deadline the old success no longer covers the new day.
    assert manager.due(check + timedelta(days=1))
    assert overdue(manager, check + timedelta(days=1)) == "active"
    # A changed destination on the same day must be verified independently.
    freeze_settings(monkeypatch, check)
    store.update_backup(generate_key=True)
    assert manager.due(check)
    assert overdue(manager, check) == "resolved"
    assert overdue(manager, check + timedelta(hours=1)) == "active"


@pytest.mark.parametrize("switch", [True, False])
def test_file_lock_keeps_manual_request_pinned_until_claim_or_cancellation(setup, switch):
    store, manager, uploads = setup
    manager.thread = SimpleNamespace(is_alive=lambda: True)
    with FileLock(manager.file_lock.lock_file, timeout=0):
        assert manager.request(manager.config.revision)[0]
        for _ in range(2):
            assert manager._run_queued()
            status = manager.status()
            assert status["queued"] and status["waiting_for_lock"] and not status["running"]
            assert not status["runs"] and not uploads
            assert manager.request() == (False, "backup_busy")
        if switch:
            store.update_backup(webdav_url="https://dav.example.invalid/new")
    assert manager._run_queued() is (not switch)
    status = manager.status()
    assert not status["waiting_for_lock"] and not status["queued"] and not status["running"]
    assert not manager._run_queued()
    if switch:
        assert status["manual_cancelled_at"] and not uploads and not status["runs"]
    else:
        assert not status["manual_cancelled_at"] and uploads == [set()]
        assert [(r["trigger"], r["status"]) for r in status["runs"]] == [("manual", "success")]


def test_repeated_dst_hour_counts_real_grace_time(setup, monkeypatch):
    store, manager, _ = setup
    tz = ZoneInfo("America/New_York")
    store.update_general(timezone_name=tz.key)
    enabled = datetime(2030, 11, 3, 1, 30, tzinfo=tz, fold=0)
    freeze_settings(monkeypatch, enabled)
    store.update_backup(generate_key=True, schedule_time="01:00")
    twice = enabled.replace(fold=1)
    assert twice.timestamp() - enabled.timestamp() == 3600
    assert manager.due(enabled)
    assert overdue(manager, datetime.fromtimestamp(twice.timestamp()-1, tz)) == "resolved"
    assert overdue(manager, twice) == "active"


def test_switch_during_file_lock_contention_cancels_instead_of_rebinding(setup, monkeypatch):
    store, manager, uploads = setup
    manager.thread = SimpleNamespace(is_alive=lambda: True)
    original = manager.run_once

    def switch_before_requeue(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["status"] == "busy"
        store.update_backup(generate_key=True)
        return result

    monkeypatch.setattr(manager, "run_once", switch_before_requeue)
    with FileLock(manager.file_lock.lock_file, timeout=0):
        assert manager.request()[0] and manager._run_queued()
    status = manager.status()
    assert not status["waiting_for_lock"] and not status["queued"] and not status["running"]
    assert status["manual_cancelled_at"] and not manager._run_queued() and not uploads
