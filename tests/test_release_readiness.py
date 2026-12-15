import json
import sqlite3
import subprocess
import sys
import os
from datetime import timedelta
from sqlalchemy import insert,select
from fastapi.testclient import TestClient
import pytest
from backend.archive import publish,canonical_hash
from backend.db import make_engine,metadata,calendar,versions
from backend.main import create_app
from backend.schemas import DailyReport
from backend.security import password_hash
from test_archive import report,DAY,TOKEN,ORIGIN,HEAD


@pytest.fixture
def engine(tmp_path):
    engine=make_engine(tmp_path/"test.db")
    metadata.create_all(engine)
    yield engine
    engine.dispose()


def dated_report(day, name="fixture", **updates):
    payload=report().model_dump(mode="json")
    payload.update(trade_date=day,generated_at=day+"T20:30:00+08:00")
    payload["data_sources"][0].update(data_date=day,acquired_at=day+"T20:00:00+08:00")
    payload["stock_daily"]=[{"market":"SZ","code":"000001","name":name,"close":"10.00"}]
    payload["data_quality"]["stock_daily"]={"status":"verified","source_ids":["example"]}
    payload["stock_research"]=[{"market":"SZ","code":"000001","name":name,"reason":"fixture"}]
    payload["data_quality"]["stock_research"]={"status":"unverified"}
    payload.update(updates)
    return DailyReport.model_validate(payload)


def test_report_pagination_stock_identity_and_exact_version_link(engine):
    days=["2026-01-05","2026-01-06","2026-01-07"]
    with engine.begin() as c:
        c.execute(insert(calendar),[dict(trade_date=d,is_open=1) for d in days])
    for i,day in enumerate(days):
        result=publish(engine,dated_report(day,"旧名称" if i<2 else "新名称"),ORIGIN)
        assert result["report_url"]==ORIGIN+"/?date="+day+"&version=1"
    update=dated_report(days[-1],"最新名称",base_version=1,generated_at=days[-1]+"T21:00:00+08:00")
    assert publish(engine,update,ORIGIN)["version"]==2
    duplicate=publish(engine,dated_report(days[-1],"新名称"),ORIGIN)
    assert duplicate["status"]=="duplicate" and duplicate["report_url"].endswith("&version=1")
    app=create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert [r["trade_date"] for r in c.get("/api/v1/reports?limit=1&offset=1").json()]==[days[1]]
        assert [r["trade_date"] for r in c.get("/api/v1/reports?start_date="+days[0]+"&end_date="+days[1]).json()]==days[1::-1]
        assert c.get("/api/v1/reports?start_date="+days[2]+"&end_date="+days[0]).status_code==422
        assert c.get("/api/v1/stocks?q=000001").json()==[{"market":"SZ","code":"000001","name":"最新名称"}]
        rows=c.get("/api/v1/stocks/SZ/000001?limit=3&offset=1").json()
        assert [(r["trade_date"],r["section"],r["version"]) for r in rows]==[
            (days[2],"stock_research",2),(days[1],"stock_daily",1),(days[1],"stock_research",1)]
        assert c.get("/api/v1/reports/"+days[-1]+"?version=1").json()["report"]["stock_daily"][0]["name"]=="新名称"


@pytest.mark.parametrize("bad",[float("nan"),float("inf"),float("-inf")])
def test_nonfinite_rejected_before_archiving(engine,bad):
    payload=report().model_dump(mode="json")
    payload["market_summary"]["nested"]={"x":[bad]}
    with pytest.raises(ValueError):
        DailyReport.model_validate(payload)
    app=create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as c:
        response=c.post("/internal/v1/reports/publish",content=json.dumps(payload,allow_nan=True),
            headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"})
        assert response.status_code==422
        with engine.connect() as conn:
            assert conn.execute(select(versions)).first() is None


def test_validation_does_not_echo_private_dictionary_keys(engine):
    app=create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    payload=report().model_dump(mode="json")
    payload["data_quality"]["PRIVATE-KEY-MARKER"]={"status":"bad"}
    with TestClient(app) as c:
        result=c.post("/internal/v1/reports/publish",json=payload,headers={"Authorization":"Bearer "+TOKEN})
        assert result.status_code==422
        assert "PRIVATE-KEY-MARKER" not in result.text


def test_upgrade_existing_v1_archive(tmp_path):
    db=tmp_path/"legacy.sqlite3"
    env={**os.environ,"FINANCEDESK_DB":str(db)}
    def upgrade(rev):
        subprocess.run([sys.executable,"-m","alembic","upgrade",rev],env=env,check=True,
                       capture_output=True,text=True)
    upgrade("0001_initial")
    payload=report().model_dump(mode="json")
    with sqlite3.connect(db) as c:
        c.execute("INSERT INTO reports VALUES (?,?,?)",(DAY,"daily_market",1))
        c.execute("INSERT INTO report_versions VALUES (?,?,?,?,?,?,?)",
            (DAY,"daily_market",1,canonical_hash(payload),payload["generated_at"],payload["generated_at"],json.dumps(payload)))
        c.execute("INSERT INTO trading_calendar VALUES (?,1)",(DAY,))
        c.execute("INSERT INTO publish_logs(saved_at,trade_date,status,version) VALUES (?,?,?,?)",
            (payload["generated_at"],DAY,"created",1))
    upgrade("head")
    with sqlite3.connect(db) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall()==[]
        assert c.execute("SELECT source FROM publish_logs").fetchone()[0]=="unknown"
        assert json.loads(c.execute("SELECT payload FROM report_versions").fetchone()[0])==payload
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0]=="0006_settings_and_mcp_tokens"
        assert c.execute("SELECT count(*) FROM notification_batches").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM admin_users").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM app_settings").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM mcp_tokens").fetchone()[0]==0
