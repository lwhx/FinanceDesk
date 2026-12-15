import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from backend.db import make_engine, metadata, system_settings
from backend.main import create_app
from backend.security import password_hash
from backend.settings import SettingsStore, SettingsError

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}
PW = "first-password-123"
NEW = "changed-password-456"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    for key in ("ADMIN_PASSWORD_HASH", "ADMIN_USERNAME", "MCP_INTERNAL_TOKEN",
                "MONITOR_ENABLED", "WEBDAV_BACKUP_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    e = make_engine(tmp_path / "settings.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def setup(store):
    store.initialize("owner", PW, store.setup_code())


def test_setup_requires_local_code_csrf_and_is_one_time(engine):
    app = create_app(engine=engine, origin=ORIGIN)
    store = SettingsStore(engine)
    store.open_existing()
    code = store.setup_code()
    with TestClient(app) as c:
        assert c.get("/api/v1/setup/status").json() == {"initialized": False}
        assert c.get("/api/v1/settings/account").status_code == 401
        body = {"username": "owner", "password": PW, "setup_code": code}
        assert c.post("/api/v1/setup", json=body).status_code == 403
        assert c.post("/api/v1/setup", headers=HEAD, json={**body, "setup_code": "0"*32}).status_code == 403
        assert c.post("/api/v1/login", headers=HEAD, json={"username":"owner","password":PW}).status_code == 409
        assert c.post("/api/v1/setup", headers=HEAD, json=body).status_code == 200
        assert c.post("/api/v1/setup", headers=HEAD, json=body).status_code == 409
        assert c.get("/api/v1/setup/status").json() == {"initialized": True}
        assert c.post("/api/v1/login", headers=HEAD, json={"username":"owner","password":PW}).status_code == 200
        assert c.get("/api/v1/settings/account").json()["username"] == "owner"
    with pytest.raises(SettingsError, match="already_initialized"):
        store.setup_code()
    assert store.key_path.stat().st_mode & 0o777 == 0o600
    with engine.connect() as conn:
        rows = list(conn.execute(select(system_settings)).mappings())
        assert all(PW not in r["ciphertext"] and "owner" not in r["ciphertext"] for r in rows)


def test_change_admin_revokes_all_sessions_and_ignores_legacy_environment(engine, monkeypatch):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash(PW))
    with TestClient(app) as first:
        assert first.post("/api/v1/login", headers=HEAD, json={"username":"admin","password":PW}).status_code == 200
        other = TestClient(app)
        assert other.post("/api/v1/login", headers=HEAD, json={"username":"admin","password":PW}).status_code == 200
        body = {"username":"owner","current_password":PW,"new_password":NEW}
        assert first.post("/api/v1/settings/account", json=body).status_code == 403
        assert first.post("/api/v1/settings/account", headers=HEAD, json={**body,"current_password":"wrong"}).status_code == 403
        assert first.post("/api/v1/settings/account", headers=HEAD, json=body).status_code == 200
        assert first.get("/api/v1/session").status_code == 401
        assert other.get("/api/v1/session").status_code == 401
        other.close()
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", password_hash(PW))
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    with TestClient(create_app(engine=engine, origin=ORIGIN)) as c:
        assert c.post("/api/v1/login", headers=HEAD, json={"username":"admin","password":PW}).status_code == 401
        assert c.post("/api/v1/login", headers=HEAD, json={"username":"owner","password":NEW}).status_code == 200


def test_concurrent_setup_only_one_winner(engine):
    store = SettingsStore(engine)
    store.bootstrap()
    code = store.setup_code()
    def attempt(i):
        try:
            store.initialize("admin"+str(i), PW, code)
            return "ok"
        except SettingsError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt, range(2))) == ["already_initialized", "ok"]


def test_missing_or_wrong_key_does_not_reset_existing_credentials(engine):
    store = SettingsStore(engine)
    store.bootstrap()
    setup(store)
    key = store.key_path.read_bytes()
    store.key_path.unlink()
    with pytest.raises(SettingsError, match="settings_key_missing"):
        SettingsStore(engine).bootstrap()
    assert not store.key_path.exists()
    store.key_path.write_bytes(b"x"*32)
    store.key_path.chmod(0o600)
    with pytest.raises(SettingsError, match="settings_decryption_failed"):
        SettingsStore(engine).bootstrap()
    store.key_path.write_bytes(key)
    restored = SettingsStore(engine)
    restored.bootstrap()
    assert restored.read("admin")["username"] == "owner"


def test_settings_revision_and_authenticated_encryption(engine):
    store = SettingsStore(engine)
    store.bootstrap()
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        store.write(conn, "backup", {"password":"private-first"})
        store.write(conn, "backup", {"password":"private-second"})
    assert store.read("backup") == {"password":"private-second"}
    with engine.connect() as conn:
        row = conn.execute(select(system_settings).where(system_settings.c.name=="backup")).mappings().one()
        assert row["revision"] == 2 and "private" not in row["ciphertext"]
