import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.db import make_engine, metadata, system_settings
from backend.main import create_app
from backend.security import password_hash
from backend.settings import SettingsStore

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}
PW = "test-password-123"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    for name in ("WEBDAV_BACKUP_ENABLED","WEBDAV_URL","WEBDAV_USERNAME","WEBDAV_PASSWORD",
                 "WEBDAV_BACKUP_KEY","WEBDAV_BACKUP_TIME","WEBDAV_KEEP","WEBDAV_TIMEOUT","MONITOR_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    e = make_engine(tmp_path/"archive.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def login(c):
    assert c.post("/api/v1/login", headers=HEAD, json={"username":"admin","password":PW}).status_code == 200


def payload(revision):
    return {"revision":revision,"enabled":True,"url":"https://dav.example.invalid/backups/",
            "username":"backup-user","password":"backup-password-marker","schedule":"23:59",
            "keep":0,"timeout":10}


def test_webdav_live_save_secret_masking_and_restart(engine, monkeypatch):
    monkeypatch.setattr("backend.backup_scheduler.backup_to_webdav",
                        lambda *a, **k: {"filename":"test.enc","size_bytes":1,"sha256":"a"*64,"warning_code":None})
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash(PW))
    with TestClient(app) as c:
        assert c.get("/api/v1/settings/webdav").status_code == 401
        login(c)
        initial = c.get("/api/v1/settings/webdav").json()
        assert initial["enabled"] is False and initial["revision"] == 1
        assert c.post("/api/v1/settings/webdav", json=payload(1)).status_code == 403
        response = c.post("/api/v1/settings/webdav", headers=HEAD, json=payload(1))
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["configured"] and value["key_configured"] and value["password_configured"]
        assert "password" not in value and "key" not in value
        assert c.get("/api/v1/backups").json()["configured"]
        assert c.post("/api/v1/settings/webdav", headers=HEAD, json=payload(1)).status_code == 409
        assert c.post("/api/v1/settings/webdav/key", headers=HEAD, json={"current_password":"wrong"}).status_code == 403
        key = c.post("/api/v1/settings/webdav/key", headers=HEAD, json={"current_password":PW}).json()["key"]
        assert len(base64.urlsafe_b64decode(key)) == 32
        changed = {**payload(value["revision"]), "password":None, "key":base64.urlsafe_b64encode(b"x"*32).decode()}
        assert c.post("/api/v1/settings/webdav", headers=HEAD, json=changed).status_code == 409
        changed["key"] = None
        changed["keep"] = 30
        saved = c.post("/api/v1/settings/webdav", headers=HEAD, json=changed)
        assert saved.status_code == 200 and saved.json()["keep"] == 30
        assert c.post("/api/v1/settings/webdav/key", headers=HEAD, json={"current_password":PW}).json()["key"] == key
    with engine.connect() as conn:
        row = conn.execute(select(system_settings).where(system_settings.c.name=="webdav")).mappings().one()
        assert "backup-password-marker" not in row["ciphertext"]
    monkeypatch.setenv("WEBDAV_URL","https://obsolete.example.invalid/old/")
    monkeypatch.setenv("WEBDAV_BACKUP_ENABLED","0")
    with TestClient(create_app(engine=engine, origin=ORIGIN)) as c:
        login(c)
        assert c.get("/api/v1/settings/webdav").json()["url"] == payload(1)["url"]
        assert c.get("/api/v1/backups").json()["configured"]


def test_invalid_config_and_legacy_import(engine, monkeypatch):
    old_key = base64.urlsafe_b64encode(b"a"*32).decode()
    monkeypatch.setenv("WEBDAV_BACKUP_ENABLED","1")
    monkeypatch.setenv("WEBDAV_URL","https://dav.example.invalid/old/")
    monkeypatch.setenv("WEBDAV_USERNAME","legacy-user")
    monkeypatch.setenv("WEBDAV_PASSWORD","legacy-password")
    monkeypatch.setenv("WEBDAV_BACKUP_KEY",old_key)
    monkeypatch.setenv("WEBDAV_BACKUP_TIME","23:59")
    with TestClient(create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash(PW))) as c:
        login(c)
        current = c.get("/api/v1/settings/webdav").json()
        assert current["configured"] and current["username"]=="legacy-user"
        bad = {**payload(current["revision"]),"url":"http://insecure.invalid/backups"}
        assert c.post("/api/v1/settings/webdav", headers=HEAD, json=bad).status_code == 422
        bad = {**payload(current["revision"]),"schedule":"29:99"}
        assert c.post("/api/v1/settings/webdav", headers=HEAD, json=bad).status_code == 422
        disabled = {**payload(current["revision"]),"enabled":False,"password":None}
        assert c.post("/api/v1/settings/webdav", headers=HEAD, json=disabled).status_code == 200
        assert c.get("/api/v1/backups").json()["enabled"] is False
        assert c.post("/api/v1/backups/run", headers=HEAD, json={}).status_code == 409
        assert c.post("/api/v1/settings/webdav/key", headers=HEAD, json={"current_password":PW}).json()["key"] == old_key


def test_connection_checks_saved_settings_only(engine, monkeypatch):
    class FakeDAV:
        def __init__(self, config): self.config=config
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def list_backups(self):
            assert self.config.url=="https://dav.example.invalid/backups/"
            return ["fixture"]
    monkeypatch.setattr("backend.webdav_settings.WebDAV",FakeDAV)
    with TestClient(create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash(PW))) as c:
        login(c)
        assert c.post("/api/v1/settings/webdav/test",headers=HEAD,json={}).status_code==422
        body={**payload(1),"enabled":False}
        assert c.post("/api/v1/settings/webdav",headers=HEAD,json=body).status_code==200
        assert c.post("/api/v1/settings/webdav/test",headers=HEAD,json={}).json()=={"success":True,"verified":"list_access","backup_count":1}
