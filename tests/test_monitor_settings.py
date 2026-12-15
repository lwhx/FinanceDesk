from datetime import datetime
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
import pytest

from backend.db import make_engine, metadata, notification_batches, system_settings
from backend.main import create_app
from backend.security import password_hash
from backend.monitoring import NOTIFY_EVENTS, Monitor
from backend.schemas import SH

ORIGIN="http://testserver"
HEAD={"Origin":ORIGIN,"X-FinanceDesk":"1"}
PW="admin-password-123"
KEY="SCT"+"x"*32
NEW_KEY="SCT"+"y"*32


@pytest.fixture
def engine(tmp_path,monkeypatch):
    for k in ("MONITOR_ENABLED","NOTIFY_ENABLED","MONITOR_REPORT_DEADLINE","MONITOR_DISK_USED_PCT",
              "MONITOR_MIN_FREE_MIB","NOTIFY_DAILY_LIMIT","NOTIFY_SERVERCHAN_SENDKEY",
              "NOTIFY_TELEGRAM_BOT_TOKEN","NOTIFY_TELEGRAM_CHAT_ID","WEBDAV_BACKUP_ENABLED"):
        monkeypatch.delenv(k,raising=False)
    # No real provider calls during web config tests; runtime tick is tested separately.
    monkeypatch.setattr(Monitor,"tick",lambda self,now=None:None)
    e=make_engine(tmp_path/"test.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def login(c):
    assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":PW}).status_code==200


def payload(revision,**changes):
    value={"revision":revision,"enabled":True,"notify":True,"deadline":"21:45",
           "disk_used_pct":85,"min_free_mib":1024,"daily_limit":7,
           "events":list(NOTIFY_EVENTS),"serverchan_key":KEY}
    value.update(changes)
    return value


def test_monitor_config_live_persistence_masking_and_recipients(engine,monkeypatch):
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW))) as c:
        assert c.get("/api/v1/settings/monitor").status_code==401
        login(c)
        initial=c.get("/api/v1/settings/monitor").json()
        assert initial["revision"]==1 and initial["enabled"] is False
        assert c.post("/api/v1/settings/monitor",json=payload(1)).status_code==403
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=payload(1,serverchan_key="bad")).status_code==422
        saved=c.post("/api/v1/settings/monitor",headers=HEAD,json=payload(1))
        assert saved.status_code==200,saved.text
        result=saved.json()
        assert result["enabled"] and result["serverchan_key_configured"] and KEY not in saved.text
        status=c.get("/api/v1/monitor").json()
        assert status["enabled"] and status["notify_enabled"] and status["report_deadline"]=="21:45"
        assert status["channels"]["serverchan"]["state"]=="configured"
        assert status["channels"]["serverchan"]["daily_limit"]==7
        test=c.post("/api/v1/monitor/test/serverchan",headers=HEAD,json={})
        assert test.status_code==200,test.text
        changed=payload(result["revision"],serverchan_key=NEW_KEY)
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=changed).status_code==200
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=changed).status_code==409
        notifications=c.get("/api/v1/monitor").json()["notifications"]
        assert notifications[0]["status"]=="expired" and notifications[0]["last_error"]=="settings_changed"
    with engine.connect() as conn:
        ciphertext=conn.execute(select(system_settings.c.ciphertext).where(system_settings.c.name=="monitor")).scalar_one()
        assert KEY not in ciphertext and NEW_KEY not in ciphertext
    monkeypatch.setenv("MONITOR_ENABLED","0")
    monkeypatch.setenv("NOTIFY_SERVERCHAN_SENDKEY","obsolete-key")
    with TestClient(create_app(engine=engine,origin=ORIGIN)) as c:
        login(c)
        value=c.get("/api/v1/settings/monitor").json()
        assert value["enabled"] and value["provider_states"]["serverchan"]=="configured"
        disabled=payload(value["revision"],enabled=False,notify=False,serverchan_key=None)
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=disabled).status_code==200
        assert c.get("/api/v1/monitor").json()["enabled"] is False
        assert c.post("/api/v1/monitor/test/serverchan",headers=HEAD,json={}).status_code==409


def test_legacy_monitor_import_and_event_change_expires_alert(engine,monkeypatch):
    monkeypatch.setenv("MONITOR_ENABLED","1")
    monkeypatch.setenv("NOTIFY_ENABLED","1")
    monkeypatch.setenv("NOTIFY_SERVERCHAN_SENDKEY",KEY)
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW))) as c:
        login(c)
        value=c.get("/api/v1/settings/monitor").json()
        assert value["enabled"] and value["serverchan_key_configured"]
        now=int(datetime.now(SH).timestamp())
        with engine.begin() as conn:
            conn.execute(insert(notification_batches).values(channel="serverchan",kind="alert",incident_ids="[]",
                message="fixture",status="pending",created_at=now,next_attempt=now,attempts=0))
        saved=c.post("/api/v1/settings/monitor",headers=HEAD,json=payload(value["revision"],serverchan_key=None,events=["report_missing"]))
        assert saved.status_code==200
        assert saved.json()["events"]==["report_missing"]
        assert c.get("/api/v1/monitor").json()["notifications"][0]["status"]=="expired"


def test_config_rejects_enabled_notification_without_recipient(engine):
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW))) as c:
        login(c)
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=payload(1,serverchan_key="")).status_code==422
        assert c.post("/api/v1/settings/monitor",headers=HEAD,json=payload(1,events=["unknown"])).status_code==422
