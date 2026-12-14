from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, func
from backend.db import make_engine, metadata, calendar, versions
from backend.schemas import DailyReport, SECTION_NAMES
from backend.archive import publish
from backend.security import password_hash
from backend.main import create_app

DAY="2026-01-05"
TOKEN="test-internal-"+"a"*40
ORIGIN="http://testserver"
HEAD={"Origin":ORIGIN,"X-FinanceDesk":"1"}

def report(**kw):
    sections={s: [] for s in SECTION_NAMES}
    for s in ("market_summary","market_funds","market_sentiment","ai_analysis"):
        sections[s]={}
    base=dict(trade_date=DAY,generated_at=DAY+"T20:30:00+08:00",**sections,
        data_sources=[dict(id="example",provider="fixture",tool="fixture",data_date=DAY,
                           acquired_at=DAY+"T20:00:00+08:00",status="verified")],
        data_quality={s:{"status":"pending"} for s in SECTION_NAMES})
    base["market_summary"]={"conclusion":"test fixture only"}
    base["data_quality"]["market_summary"]={"status":"verified","source_ids":["example"]}
    base.update(kw)
    return DailyReport.model_validate(base)

@pytest.fixture
def engine(tmp_path):
    e=make_engine(tmp_path/"test.db")
    metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(calendar).values(trade_date=DAY,is_open=1))
    yield e
    e.dispose()

def test_duplicate_concurrent(engine):
    r=report()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _:publish(engine,r,ORIGIN),range(4)))
    assert sorted(x["status"] for x in results)==["created","duplicate","duplicate","duplicate"]
    with engine.connect() as c:
        assert c.execute(select(func.count()).select_from(versions)).scalar_one()==1

def test_version_protection(engine):
    assert publish(engine,report(),ORIGIN)["status"]=="created"
    changed=report(market_summary={"conclusion":"new"})
    assert publish(engine,changed,ORIGIN)["status"]=="conflict"
    new=changed.model_copy(update={"base_version":1,"generated_at":datetime.fromisoformat(DAY+"T21:00:00+08:00")})
    assert publish(engine,new,ORIGIN)["version"]==2
    data=new.model_dump(mode="json")
    data.update(base_version=2,generated_at=DAY+"T22:00:00+08:00",market_summary={})
    data["data_quality"]["market_summary"]={"status":"pending"}
    assert publish(engine,DailyReport.model_validate(data),ORIGIN)["error_code"]=="verified_section_downgrade"
    assert publish(engine,report(),ORIGIN)["status"]=="duplicate"

def test_missing_calendar(engine):
    data=report().model_dump(mode="json")
    data["trade_date"]="2026-01-06"
    data["generated_at"]="2026-01-06T20:30:00+08:00"
    assert publish(engine,DailyReport.model_validate(data),ORIGIN)["error_code"]=="calendar_missing"

def test_api_auth(engine):
    app=create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.get("/api/v1/reports").status_code==401
        assert c.get("/api/v1/backups").status_code==401
        assert c.post("/api/v1/backups/run",headers=HEAD,json={}).status_code==401
        assert c.post("/internal/v1/reports/publish",json=report().model_dump(mode="json")).status_code==401
        response=c.post("/internal/v1/reports/publish",json=report().model_dump(mode="json"),
                        headers={"Authorization":"Bearer "+TOKEN})
        assert response.json()["status"]=="created"
        assert c.get("/api/v1/reports",headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert c.post("/api/v1/login",json={"username":"admin","password":"test-password"}).status_code==403
        assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert c.get("/api/v1/reports/"+DAY).json()["version"]==1
        assert c.get("/api/v1/backups").json()["configured"] is False
        assert c.post("/api/v1/backups/run",headers=HEAD,json={}).status_code==409
        assert c.post("/api/v1/logout",headers=HEAD).status_code==200
        assert c.get("/api/v1/reports").status_code==401

def test_invalid_stock_and_missing_values():
    with pytest.raises(ValueError):
        report(stock_daily=[{"code":1234,"market":"SZ"}])
    data=report().model_dump(mode="json")
    del data["market_summary"]
    with pytest.raises(ValueError):
        DailyReport.model_validate(data)
