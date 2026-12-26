"""Verified backups, retention, health and retry budget follow the current DAV settings."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.backup_scheduler import BackupManager
from backend.crypto import ConfigCrypto, generate_master_key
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
        checks = make_checks(conn, datetime.now(SH).replace(hour=12), MonitorConfig(enabled=True), restarted,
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


def test_first_plan_and_grace_across_midnight(engine, setup):
    store, _, _ = setup
    store.update_backup(webdav_url="https://dav.example.invalid/new", schedule_time="23:59")
    manager = BackupManager(engine, settings_store=store)
    first = datetime.now(SH).replace(hour=23, minute=59, second=0, microsecond=0)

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
