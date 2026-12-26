"""Contract and integration tests for the three independent daily publications."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import insert, select, update

from backend.archive import canonical_hash, publish
from backend.db import calendar, logs, make_engine, versions
from backend.main import create_app
from backend.observations import verify_observations
from backend.portfolio import exact_report, snapshot_history
from backend.report_spaces import SESSIONS
from backend.schemas import DailyReport
from backend.security import password_hash
from backend.settings import default_rules
from backend.webdav_backup import check_database
from test_archive import DAY, ORIGIN, HEAD, TOKEN, engine, report
from test_monitoring import NOW, build, states, db
from test_reliable_reports import DATE, fixture_payload, login, period
from test_unified_migration import _run_alembic

TIMES = {"pre_market": "09:00", "intraday": "10:00", "post_market": "20:30"}


def sample(session, *, test=False, base=None, price=10, direction="bullish"):
    data = fixture_payload()
    if test:
        data["is_test"] = True
    at = DAY + "T" + TIMES[session] + (":30" if base else ":00") + "+08:00"
    data.update(report_type=session, base_version=base, generated_at=at)
    data["data_sources"][0]["acquired_at"] = at
    data["stock_daily"][0]["close"] = price
    data["tomorrow_watchlist"][0].update(reason=session, direction=direction, verification_mode="unconditional")
    return DailyReport.model_validate(data)


def test_concurrent_same_date_six_independent_archives(engine):
    cases = [(name, test) for name in SESSIONS for test in (True, False)]
    def run(case):
        name, test = case
        return publish(engine, sample(name, test=test), ORIGIN, source="mcp")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run, cases*2))
    assert sum(r["status"] == "created" for r in results) == 6
    assert sum(r["status"] == "duplicate" for r in results) == 6
    for name, test in cases:
        match = [r for r in results if r["report_type"] == name and r["is_test"] == test]
        assert len(match) == 2 and all(r["version"] == 1 for r in match)
        assert match[0]["quality"]["closing_archive"] == (not test and name == "post_market")
        assert match[0]["quality"]["session"] == name
        assert "report_type="+name in match[0]["report_url"]
        assert ("test=1" in match[0]["report_url"]) == test
    assert publish(engine,sample("pre_market",base=1,price=11),ORIGIN)["version"] == 2
    assert publish(engine,sample("intraday",base=2,price=12),ORIGIN)["error_code"] == "base_version_mismatch"
    assert publish(engine,sample("intraday",base=1,price=12),ORIGIN)["version"] == 2


def test_closing_alias_backwards_compatible(engine):
    old = report()
    explicit = DailyReport.model_validate({**old.model_dump(mode="json"),"report_type":"post_market"})
    assert canonical_hash(old.model_dump(mode="json")) == canonical_hash(explicit.model_dump(mode="json"))
    assert publish(engine,old,ORIGIN)["report_url"].endswith("&version=1")
    assert publish(engine,explicit,ORIGIN)["status"] == "duplicate"
    newer = sample("post_market", base=1)
    assert publish(engine,newer,ORIGIN)["status"] == "updated"
    assert publish(engine,newer.model_copy(update={"report_type":"daily_market"}),ORIGIN)["status"] == "duplicate"
    with engine.connect() as conn:
        assert exact_report(conn, DAY, 1)[0]["report_type"] == "daily_market"
        assert exact_report(conn, DAY)[0]["report_type"] == "post_market"


def test_session_api_filters_deep_links_and_audit(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    url = "/api/v1/reports"
    with TestClient(app) as c:
        assert c.get(url+"?report_type=all").status_code == 401
        login(c)
        for name in SESSIONS:
            for test in (True, False):
                payload = sample(name,test=test).model_dump(mode="json")
                preview = c.post(url+"/preview",headers=HEAD,json=payload).json()
                assert preview["report_type"] == name and preview["status"]=="preview"
                saved = c.post(url+"/import",headers=HEAD,json=payload).json()
                assert saved["status"] == "created" and saved["quality"] == preview["quality"]
                response = c.get(url+"/"+DAY, params={"report_type":name,"test":test}).json()
                assert response["report"] == payload and response["report_type"] == name
                assert len(response["history"]) == 1
            logs_response = c.get("/api/v1/publish-logs?test=false&report_type="+name).json()
            assert len(logs_response) == 1 and logs_response[0]["report_type"] == name
        assert len(c.get(url).json()) == 1 and c.get(url+"/"+DAY).json()["report_type"] == "post_market"
        assert [r["report_type"] for r in c.get(url+"?report_type=all").json()] == list(reversed(SESSIONS))
        assert c.get(url+"?report_type=all&offset=1&limit=1&test=true").json()[0]["report_type"] == "intraday"
        assert c.get(url+"?report_type=pre_market_test").status_code == 422
        assert c.get(url+"/"+DAY+"?report_type=all").status_code == 422
        assert c.get(url+"/"+DAY+"?report_type=intraday&version=2").status_code == 404
        assert len(c.get("/api/v1/publish-logs").json()) == 6
        rows = c.get("/api/v1/stocks/SZ/000001").json()
        assert {x["report_type"] for x in rows} == set(SESSIONS)
        assert len(rows) == 6
        for name in SESSIONS:
            out = c.get("/api/v1/observations/verify", params=dict(
                start_date=DAY,end_date=DAY,report_type=name)).json()
            assert out["report_type"] == name and out["total"] == 1
            assert out["items"][0]["reason"] == name
        assert c.get("/api/v1/observations/verify",params=dict(
            start_date=DAY,end_date=DAY,report_type="intraday_test")).status_code == 422


def test_only_closing_reports_price_and_verify_each_sessions_first_opinion(engine):
    for name in ("pre_market", "intraday"):
        publish(engine,sample(name,price=99),ORIGIN)
        publish(engine,sample(name,base=1,price=90,direction="bearish"),ORIGIN)
    assert period(engine)["coverage"]["archived_days"] == 0 and snapshot_history(engine) == []
    with engine.connect() as conn:
        assert exact_report(conn,DAY) == (None,None)
    publish(engine,sample("post_market",price=10,direction="bearish"),ORIGIN)
    day2 = (DATE+timedelta(days=1)).isoformat()
    with engine.begin() as conn:
        conn.execute(insert(calendar).values(trade_date=day2,is_open=1))
        conn.execute(update(versions).values(saved_at=versions.c.generated_at))
    tomorrow = sample("post_market",price=11).model_dump_json().replace(DAY, day2)
    publish(engine,DailyReport.model_validate_json(tomorrow),ORIGIN)
    assert period(engine)["coverage"]["archived_days"] == 1
    ids=set()
    for name in SESSIONS:
        row = verify_observations(engine,DATE,DATE,DATE+timedelta(days=1),"watch",
            now=NOW+timedelta(days=1),report_type=name)["items"][0]
        assert row["reason"]==name and row["origin_version"]==1 and row["timing"]=="on_time"
        assert row["results"]["1"]["return_pct"]=="10.0000"
        assert row["results"]["1"]["direction_result"] == ("opposite" if name=="post_market" else "match")
        ids.add(row["id"])
    assert len(ids)==3
    for name,cutoff in [("pre_market","09:15"),("intraday","10:15")]:
        with engine.begin() as conn:
            conn.execute(update(versions).where(versions.c.report_type==name).values(saved_at=DAY+"T"+cutoff+":00+08:00"))
        item = verify_observations(engine,DATE,DATE,DATE+timedelta(days=1),"watch",
            now=NOW+timedelta(days=1),report_type=name)["items"][0]
        assert item["timing"]=="late" and item["results"]["1"]["direction_result"] is None


def test_due_alerts_and_mcp_remain_independent(db):
    rules={**default_rules(), "pre_market_missing":True,"intraday_missing":True}
    calls=[]
    mon=build(db,True,lambda *a:calls.append(a),rules=rules)
    mon.tick(NOW.replace(hour=9,minute=14))
    assert not states(mon)
    mon.tick(NOW.replace(hour=9,minute=15))
    assert states(mon)=={"pre_market_missing":"active"}
    publish(db,sample("pre_market",test=True),ORIGIN)
    mon.tick(NOW.replace(hour=10,minute=15))
    assert states(mon)=={"pre_market_missing":"active","intraday_missing":"active"}
    assert len(calls)==2
    publish(db,sample("intraday"),ORIGIN)
    mon.tick(NOW)
    assert states(mon)=={"pre_market_missing":"active","intraday_missing":"resolved","report_missing":"active"}
    publish(db,sample("post_market"),ORIGIN)
    with db.begin() as conn:
        for name,status in (("pre_market","conflict"),("post_market","created")):
            conn.execute(insert(logs).values(report_type=name,saved_at=NOW.isoformat(),trade_date=DAY,
                                             status=status,source="mcp"))
    mon.tick(NOW)
    active = {r["incident_key"] for r in mon.status(NOW)["incidents"] if r["state"]=="active"}
    assert active == {"pre_market_missing:"+DAY, "mcp_publish:pre_market"}
    publish(db,sample("pre_market"),ORIGIN,source="mcp")
    mon.tick(NOW)
    assert mon.status(NOW)["active_count"]==0
    assert mon.status(NOW)["latest_by_session"]=={name:DAY for name in SESSIONS}


def test_settings_opt_in_and_time_validation(engine):
    app=create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    url="/api/v1/settings/monitor"
    with TestClient(app) as c:
        login(c)
        original=c.get(url).json()
        assert not original["rules"]["pre_market_missing"] and not original["rules"]["intraday_missing"]
        assert c.put(url,headers=HEAD,json={"pre_market_deadline":"25:01"}).status_code in (400,422)
        cfg=c.put(url,headers=HEAD,json={"pre_market_deadline":"09:20","intraday_deadline":"10:30",
            "rules":{"pre_market_missing":True}}).json()
        assert cfg["pre_market_deadline"]=="09:20" and cfg["intraday_deadline"]=="10:30"
        assert cfg["rules"]["pre_market_missing"] and cfg["rules"]["report_missing"]
        c.put(url,headers=HEAD,json={"report_deadline":"21:50"})
        assert c.get(url).json()["rules"]["pre_market_missing"]


def test_v021_upgrade_preserves_legacy_hash_and_pending_scope(tmp_path):
    path=tmp_path/"v021.sqlite3"
    _run_alembic(path,"0010_reliable_reports")
    raw=report().model_dump(mode="json")
    with sqlite3.connect(path) as conn:
        assert check_database(conn)=="0010_reliable_reports"
        conn.execute("INSERT INTO trading_calendar VALUES (?,1)",(DAY,))
        conn.execute("INSERT INTO reports VALUES (?, 'daily_market', 1)",(DAY,))
        conn.execute("INSERT INTO report_versions VALUES (?,'daily_market',1,?,?,?,?)",
                     (DAY,canonical_hash(raw),raw["generated_at"],NOW.isoformat(),json.dumps(raw)))
        conn.execute("INSERT INTO publish_logs(saved_at,trade_date,status,version,source) VALUES (?,?, 'created',1,'mcp')",
                      (NOW.isoformat(),DAY))
    _run_alembic(path,"head")
    _run_alembic(path,"head")
    assert len(list(tmp_path.glob("*.pre-0011-*.bak")))==1
    with sqlite3.connect(path) as conn:
        assert check_database(conn)=="0015_publication_center"
        assert conn.execute("SELECT report_type FROM publish_logs").fetchone()[0]=="post_market"
        assert conn.execute("SELECT payload FROM report_versions").fetchone()[0]==json.dumps(raw)
    e=make_engine(path)
    assert publish(e,DailyReport.model_validate({**raw,"report_type":"post_market"}),ORIGIN)["status"]=="duplicate"
    with e.begin() as conn:
        pending = fixture_payload(True)
        conn.exec_driver_sql("INSERT INTO report_versions VALUES (?,'daily_market',2,?,?,?,?)",
            (DAY,canonical_hash(pending),pending["generated_at"],NOW.isoformat(),json.dumps(pending)))
        conn.exec_driver_sql("UPDATE reports SET latest_version=2 WHERE trade_date=?", (DAY,))
        conn.exec_driver_sql("INSERT INTO legacy_tests VALUES (?,2)",(DAY,))
    assert publish(e,sample("pre_market"),ORIGIN)["status"]=="created"
    assert publish(e,sample("intraday"),ORIGIN)["status"]=="created"
    assert publish(e,sample("post_market"),ORIGIN)["error_code"]=="test_migration_pending"
    e.dispose()


def test_unavailable_close_does_not_block_early_research(engine):
    for session in ("pre_market", "intraday"):
        row=sample(session).model_dump(mode="json")
        row["stock_daily"][0].pop("close")
        result=publish(engine,DailyReport.model_validate(row),ORIGIN)
        assert result["quality"]["statistics"]["closes"]["usable"]==0
        assert "closes.missing" not in result["quality"]["warnings"]
        assert not result["quality"]["closing_archive"]
        row["generated_at"]=DAY+"T12:30:00+08:00"
        row["base_version"]=1
        row["data_quality"]["stock_daily"]["status"]="partial"
        assert publish(engine,DailyReport.model_validate(row),ORIGIN)["error_code"]=="verified_section_downgrade"


def test_documented_sample_payloads_are_test_only(engine):
    for name in SESSIONS:
        source=Path(__file__).resolve().parents[1]/"examples"/(name+".demo.json")
        value=DailyReport.model_validate_json(source.read_text(encoding="utf-8"))
        assert value.report_type==name and value.is_test
        assert publish(engine,value,ORIGIN,dry_run=True)["projected_status"]=="created"
        assert publish(engine,value,ORIGIN)["version"]==1
        assert publish(engine,value,ORIGIN)["status"]=="duplicate"
    assert period(engine)["coverage"]["archived_days"]==0
