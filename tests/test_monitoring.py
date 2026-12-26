from datetime import datetime,timedelta,time
from types import SimpleNamespace
import json
import pytest
from sqlalchemy import insert,select,update
from fastapi.testclient import TestClient
from backend.db import (make_engine,metadata,calendar,reports,logs,backup_runs,
    monitor_incidents,notification_batches,notification_attempts)
from backend.monitoring import Monitor,MonitorConfig
from backend.notifications import Destination,NotificationError,destinations,send_notification
from backend.schemas import SH
from backend.main import create_app
from backend.security import password_hash
from backend.portfolio import LedgerError
from test_archive import report,ORIGIN,HEAD,TOKEN

NOW=datetime(2026,1,5,22,0,tzinfo=SH)
DAY="2026-01-05"
YESTERDAY="2026-01-04"
CHANNEL=Destination("telegram","api.telegram.org","/bot123456:fake_token/sendMessage","123")
SAFE_DISK={"total_bytes":10*1024**3,"free_bytes":5*1024**3,"used_pct":50}

@pytest.fixture
def db(tmp_path,monkeypatch):
    e=make_engine(tmp_path/"monitor.db")
    metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(calendar),[dict(trade_date=YESTERDAY,is_open=0),dict(trade_date=DAY,is_open=1)])
    monkeypatch.setattr("backend.monitoring.disk_info",lambda _:SAFE_DISK)
    yield e
    e.dispose()

def build(db,notify=False,sender=None,backup=None,**kw):
    return Monitor(db,backup or SimpleNamespace(enabled=False,config=None),
        config=MonitorConfig(enabled=True,notify=notify,**kw),
        channels={"telegram":CHANNEL},sender=sender or (lambda *_:None))

def states(m,now=NOW):
    return {r["kind"]:r["state"] for r in m.status(now)["incidents"]}

def test_report_deadline_closed_and_recovery(db):
    calls=[]
    m=build(db,True,lambda *x:calls.append(x))
    m.tick(NOW.replace(hour=21,minute=29))
    assert m.status(NOW)["active_count"]==0
    m.tick(NOW)
    assert states(m)=={"report_missing":"active"}
    assert len(calls)==1
    m.tick(NOW+timedelta(minutes=1))
    assert len(calls)==1
    # Same DB, new process, no duplicate active episode or notification.
    m=build(db,True,lambda *x:calls.append(x))
    m.tick(NOW+timedelta(minutes=2))
    assert len(calls)==1
    with db.begin() as c:
        c.execute(insert(reports).values(trade_date=DAY,report_type="daily_market",latest_version=1))
    m.tick(NOW+timedelta(minutes=3))
    assert states(m)=={"report_missing":"resolved"}
    assert m.status(NOW)["active_count"]==0

def test_unknown_calendar_not_missing_and_expiry(db):
    with db.begin() as c:
        c.execute(calendar.delete().where(calendar.c.trade_date==DAY))
    m=build(db)
    m.tick(NOW)
    assert states(m)=={"calendar_missing":"active"}
    with db.begin() as c:
        c.execute(insert(calendar).values(trade_date=DAY,is_open=1))
    m.tick(NOW+timedelta(minutes=1))
    assert states(m)=={"calendar_missing":"resolved","report_missing":"active"}
    m.tick(NOW+timedelta(days=7))
    with db.connect() as c:
        old=c.execute(select(monitor_incidents.c.state).where(
            monitor_incidents.c.kind=="report_missing",monitor_incidents.c.subject==DAY)).scalar_one()
        assert old=="expired"

def test_mcp_status_and_manual_import_independent(db):
    with db.begin() as c:
        c.execute(insert(logs).values(saved_at=NOW.isoformat(),trade_date=DAY,status="conflict",source="mcp"))
        c.execute(insert(logs).values(saved_at=NOW.isoformat(),trade_date=DAY,status="created",source="manual"))
    m=build(db)
    m.tick(NOW)
    assert states(m)["mcp_publish"]=="active"
    with db.begin() as c:
        c.execute(insert(logs).values(saved_at=NOW.isoformat(),trade_date=DAY,status="updated",source="mcp"))
    m.tick(NOW+timedelta(minutes=1))
    assert states(m)["mcp_publish"]=="resolved"

def test_disk_hysteresis_and_backup(db,monkeypatch):
    backup=SimpleNamespace(enabled=True,config=SimpleNamespace(at=time(3,0)))
    m=build(db,backup=backup)
    monkeypatch.setattr("backend.monitoring.disk_info",lambda _:{**SAFE_DISK,"used_pct":92})
    with db.begin() as c:
        c.execute(insert(backup_runs).values(backup_day=DAY,trigger="scheduled",
            started_at=int(NOW.timestamp())-100,finished_at=int(NOW.timestamp())-90,status="failed"))
    m.tick(NOW)
    assert states(m)["disk_space"]=="active"
    assert states(m)["backup_failed"]=="active"
    assert states(m)["backup_overdue"]=="active"
    monkeypatch.setattr("backend.monitoring.disk_info",lambda _:{**SAFE_DISK,"used_pct":89})
    m.tick(NOW+timedelta(minutes=1))
    assert states(m)["disk_space"]=="active"
    monkeypatch.setattr("backend.monitoring.disk_info",lambda _:{**SAFE_DISK,"used_pct":86})
    with db.begin() as c:
        c.execute(insert(backup_runs).values(backup_day=DAY,trigger="manual",started_at=int(NOW.timestamp()),
            finished_at=int(NOW.timestamp())+100,status="success",warning_code="retention_failed"))
    m.tick(NOW+timedelta(minutes=3))
    assert states(m)["disk_space"]=="resolved"
    assert states(m)["backup_failed"]=="resolved"
    assert states(m)["backup_overdue"]=="resolved"
    assert states(m)["backup_retention"]=="active"

def test_notification_batch_retry_cap_and_restart(db):
    calls=[]
    def sender(*args):
        calls.append(args)
        if len(calls)==1:
            raise NotificationError("provider_transport_error",True)
    m=build(db,True,sender,backup=SimpleNamespace(enabled=True,config=None),daily_limit=2)
    m.tick(NOW)
    s=m.status(NOW)
    assert s["active_count"]==2 and len(s["notifications"])==1
    assert s["notifications"][0]["status"]=="pending"
    assert "日报" in calls[0][2] and "WebDAV" in calls[0][2]
    assert s["channels"]["telegram"]["attempts_today"]==1
    m=build(db,True,sender,backup=SimpleNamespace(enabled=True,config=None),daily_limit=2)
    m.tick(NOW+timedelta(minutes=14))
    assert len(calls)==1
    m.tick(NOW+timedelta(minutes=15))
    s=m.status(NOW)
    assert len(calls)==2 and s["notifications"][0]["status"]=="accepted"
    assert s["channels"]["telegram"]["attempts_today"]==2
    m.thread=SimpleNamespace(is_alive=lambda:True)
    with pytest.raises(LedgerError,match="notification_daily_limit"):
        m.request_test("telegram",NOW+timedelta(minutes=16))

def test_permanent_rejection_and_manual_test_rate_limit(db):
    calls=[]
    def sender(*args):
        calls.append(args)
        raise NotificationError("provider_rejected")
    m=build(db,True,sender)
    m.thread=SimpleNamespace(is_alive=lambda:True)
    test=m.request_test("telegram",NOW)
    with pytest.raises(LedgerError,match="notification_test_busy"):
        m.request_test("telegram",NOW+timedelta(seconds=10))
    m.tick(NOW)
    m.tick(NOW+timedelta(minutes=16))
    m.tick(NOW+timedelta(minutes=32))
    assert len(calls)==2
    assert all(r["status"]=="failed" and r["attempts"]==1 for r in m.status(NOW)["notifications"])
    assert any(r["id"]==test["id"] and r["kind"]=="test" for r in m.status(NOW)["notifications"])

def test_interrupted_attempt_recovery(db):
    calls=[]
    m=build(db,True,lambda *args:calls.append(args))
    m.refresh_incidents(NOW)
    assert m.reserve("telegram",NOW)
    m=build(db,True,lambda *args:calls.append(args))
    m.tick(NOW+timedelta(minutes=1))
    assert not calls
    with db.connect() as c:
        assert c.execute(select(notification_attempts.c.status)).scalar_one()=="unknown"
    m.tick(NOW+timedelta(minutes=16))
    assert len(calls)==1
    assert m.status(NOW)["notifications"][0]["status"]=="accepted"

def test_provider_contract_and_secret_free_status(db,monkeypatch):
    monkeypatch.setenv("NOTIFY_SERVERCHAN_SENDKEY","SCT"+"a"*30)
    monkeypatch.setenv("NOTIFY_TELEGRAM_BOT_TOKEN","123456:"+"b"*30)
    monkeypatch.setenv("NOTIFY_TELEGRAM_CHAT_ID","-123456")
    channels,status=destinations(True)
    assert status=={"serverchan":"configured","telegram":"configured"}
    seen=[]
    def post(host,path,body,content_type):
        seen.append((host,path,body,content_type))
        return {"code":0} if host=="sctapi.ftqq.com" else {"ok":True}
    for d in channels.values():
        send_notification(d,"test","safe status",post=post)
    assert seen[0][0]=="sctapi.ftqq.com" and seen[0][2].startswith(b"title=test&desp=")
    assert seen[1][0]=="api.telegram.org" and json.loads(seen[1][2])["chat_id"]=="-123456"
    with pytest.raises(NotificationError,match="provider_rejected"):
        send_notification(channels["serverchan"],"test","safe",post=lambda *args:{"code":123,"message":"secret"})
    monkeypatch.setenv("NOTIFY_SERVERCHAN_SENDKEY","sctp123t"+"c"*30)
    channels,_=destinations(True)
    assert channels["serverchan"].host=="123.push.ft07.com"
    m=Monitor(db,SimpleNamespace(enabled=False,config=None),config=MonitorConfig(enabled=True,notify=True))
    public=json.dumps(m.status(NOW))
    for secret in ("sctp123t","123456:","-123456"):
        assert secret not in public
    assert destinations(False)[0]=={}

def test_monitor_api_and_source_log_auth(db,monkeypatch):
    monkeypatch.setenv("MONITOR_ENABLED","0")
    app=create_app(engine=db,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.get("/healthz").json()=={"status":"ok"}
        assert c.get("/api/v1/monitor",headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert c.post("/internal/v1/reports/publish",headers={"Authorization":"Bearer "+TOKEN},json={}).status_code==422
        assert c.post("/internal/v1/reports/publish",json={}).status_code==401
        with db.connect() as conn:
            r=conn.execute(select(logs)).mappings().one()
            assert r["source"]=="mcp" and r["error_code"]=="validation_failed" and r["trade_date"]=="unknown"
        assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert c.get("/api/v1/monitor").json()["database"]=="readable"
        assert c.post("/api/v1/monitor/test/telegram",json={}).status_code==403
        assert c.post("/api/v1/monitor/test/telegram",headers=HEAD,json={}).status_code==409
        body=report().model_dump(mode="json")
        assert c.post("/api/v1/reports/import",headers=HEAD,json=body).json()["status"]=="created"
        assert c.post("/internal/v1/reports/publish",headers={"Authorization":"Bearer "+TOKEN},json=body).json()["status"]=="duplicate"
        assert [r["source"] for r in c.get("/api/v1/publish-logs").json()][:2]==["mcp","manual"]


def test_oauth_alerts_recover_and_do_not_repeat(db):
    from backend.db import oauth_clients, oauth_credentials
    from backend.oauth_activity import record
    sent = []
    monitor = build(db, True, lambda *args: sent.append(args))
    now = NOW.replace(hour=15)
    with db.begin() as conn:
        conn.execute(insert(oauth_clients).values(client_id="fixture", issuer="site",
            redirect_uri="callback", secret_hash="fixture"))
        conn.execute(insert(oauth_credentials).values(digest="fixture", family="family",
            kind="refresh", expires=int(now.timestamp()) + 2 * 86400, scope="reports.write"))
        for _ in range(3):
            record(conn, "refresh_failed", error="invalid_grant")
    monitor.tick(now)
    monitor.tick(now+timedelta(minutes=1))
    assert states(monitor) == {"oauth_expiring": "active", "oauth_refresh": "active"}
    assert len(sent) == 1
    with db.begin() as conn:
        record(conn, "refreshed", "family")
        conn.execute(update(oauth_credentials).values(expires=int(now.timestamp()) + 90*86400))
    monitor.tick(now+timedelta(minutes=2))
    assert states(monitor) == {"oauth_expiring": "resolved", "oauth_refresh": "resolved"}
    with db.begin() as conn:
        conn.execute(update(oauth_credentials).values(expires=int(now.timestamp())))
    monitor.tick(now+timedelta(minutes=3))
    assert states(monitor)["oauth_expired"] == "active" and len(sent) == 2


@pytest.mark.parametrize("keep_backup_alert", [True, False])
def test_retry_drops_resolved_incidents_even_after_restart(db, keep_backup_alert):
    calls = []
    def sender(*args):
        calls.append(args[2])
        if len(calls) == 1:
            raise NotificationError("provider_transport_error", True)

    backup = SimpleNamespace(enabled=True, config=None)
    monitor = build(db, True, sender, backup=backup)
    monitor.tick(NOW)
    assert "日报" in calls[0] and "WebDAV" in calls[0]
    with db.begin() as conn:
        conn.execute(insert(reports).values(trade_date=DAY, report_type="daily_market", latest_version=1))

    backup.enabled = keep_backup_alert
    resumed = build(db, True, sender, backup=backup)
    resumed.tick(NOW + timedelta(minutes=16))
    status = resumed.status(NOW + timedelta(minutes=16))
    if keep_backup_alert:
        assert len(calls) == 2 and "WebDAV" in calls[1] and "日报" not in calls[1]
        assert status["notifications"][0]["status"] == "accepted"
    else:
        assert len(calls) == 1
        assert status["channels"]["telegram"]["attempts_today"] == 1
        assert status["notifications"][0]["last_error"] == "incidents_cleared"


def test_active_counts_cover_every_open_incident_even_if_history_is_truncated(db):
    with db.begin() as conn:
        conn.execute(insert(monitor_incidents), [
            dict(incident_key=str(i), subject=DAY, message="test", kind="report_missing" if i < 101 else "calendar_missing",
                 state="active" if i < 102 else "resolved", first_seen=i, last_seen=i) for i in range(105)])
    status = build(db).status(NOW)
    assert len(status["incidents"]) == 100
    assert status["active_count"] == 102
    assert status["active_by_kind"] == {"report_missing": 101, "calendar_missing": 1}
