"""Verified backups, retention, health and retry budget follow the current DAV settings."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.backup_scheduler import BackupManager
from backend.crypto import ConfigCrypto, generate_master_key
from backend.deployment import maintenance
from backend.monitoring import MonitorConfig, make_checks
from backend.schemas import SH
from backend.settings import SettingsStore, generate_backup_key
from backend.webdav_backup import BackupError
from test_archive import ORIGIN, engine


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
        checks = make_checks(conn, datetime.now(SH), MonitorConfig(enabled=True), restarted,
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
