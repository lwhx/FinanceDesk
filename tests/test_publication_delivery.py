import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select, func

from backend.archive import publish
from backend.db import notification_batches, versions
from backend.main import create_app
from backend.notifications import NotificationError
from backend.schemas import SH
from backend.security import password_hash
from test_archive import DAY, HEAD, ORIGIN, TOKEN, engine, report
from test_reliable_reports import login
from test_serverchan_reports import KEY
from test_unified_migration import _run_alembic

ENDPOINT = "/api/v1/publications/retry"


def test_failed_report_only_duplicate_retries_and_disabled_subscription(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    ctx = app.state.ctx
    ctx.settings_store.update_monitor(enabled=False)
    ctx.settings_store.update_notify(enabled=True, serverchan_sendkey=KEY, report_sessions=["post_market"],
                                     report_excerpt=True)
    # TestClient without the lifespan runs no background threads.
    client = TestClient(app)
    now = datetime.now(SH) + timedelta(seconds=5)
    payload = {"trade_date": DAY, "report_type": "post_market", "version": 1, "id": 1}
    assert client.post(ENDPOINT, json=payload, headers=HEAD).status_code == 401
    login(client)
    m = ctx.monitor
    m.thread = SimpleNamespace(is_alive=lambda: True)
    def fail(*args):
        raise NotificationError("provider_http_403")
    m.sender = fail
    assert publish(engine, report(), ORIGIN)["success"]
    assert client.post(ENDPOINT, json=payload).status_code == 403
    def retry(**kw):
        return client.post(ENDPOINT, json={**payload, **kw}, headers=HEAD)
    assert retry().status_code == 409  # still pending
    m.deliver("serverchan", now)
    assert retry(version=2).status_code == 409
    assert retry(report_type="pre_market").status_code == 409
    ctx.settings_store.update_notify(report_sessions=[])
    assert retry().json()["detail"] == "settings_changed"
    ctx.settings_store.update_notify(report_sessions=["post_market"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: retry(), range(4)))
    assert sorted(r.status_code for r in responses) == [200,409,409,409]
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(versions)) == 1
        messages = conn.execute(select(notification_batches.c.message).order_by(notification_batches.c.id)).scalars().all()
        assert [json.loads(s)["excerpt"] for s in messages] == [True, False]
    seen = []
    m.sender = lambda dest,title,text: seen.append(text)
    m.deliver("serverchan", now)
    assert len(seen) == 1 and "test fixture" not in seen[0]
    slot = client.get("/api/v1/publications?days=1&end_date="+DAY).json()["rows"][2]
    latest = slot["delivery"]
    assert [(e["version"], e["id"], e["decision"], e["status"]) for e in slot["delivery_history"]] == [
        (1, 2, "retry", "accepted"), (1, 1, "queued", "failed")]
    assert "test fixture" not in json.dumps(slot["delivery_history"])
    assert (latest["status"], latest["manual_retries"], latest["total_requests"]) == ("accepted", 1, 2)
    assert retry(id=2).status_code == 409  # no replay of accepted notifications
    assert retry().status_code == 409


def test_rejected_submission_is_attributed_only_with_valid_day(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as client:
        login(client)
        for day in (DAY, "2026-02-31"):
            body = {"trade_date": day, "report_type": "intraday"}
            assert client.post("/internal/v1/reports/publish", json=body,
                               headers={"Authorization": "Bearer "+TOKEN}).status_code == 422
        summary = client.get("/api/v1/publications?days=1&end_date="+DAY).json()
        assert summary["latest_mcp_submission"]["trade_date"] == "unknown"
        assert summary["rows"][1]["state"] == "rejected"
        assert summary["rows"][1]["submission"]["error_code"] == "validation_failed"


def test_upgrade_v103_links_valid_receipts_without_replay(tmp_path):
    path = tmp_path / "previous.sqlite3"
    _run_alembic(path, "0014_asset_types")
    ref = dict(trade_date=DAY, report_type="post_market", version=1, origin=ORIGIN)
    with sqlite3.connect(path) as db:
        for msg in (json.dumps(ref), "not json", json.dumps({**ref,"version":False})):
            db.execute("""INSERT INTO notification_batches
                (channel,kind,incident_ids,message,status,created_at,next_attempt,attempts)
                VALUES ('serverchan','report','[]',?,'accepted',1,2,1)""",(msg,))
    _run_alembic(path, "head")
    _run_alembic(path, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT trade_date,report_type,version,batch_id FROM publication_deliveries").fetchall() == [(DAY,"post_market",1,1)]
        assert db.execute("SELECT status,attempts FROM notification_batches").fetchall() == [("accepted",1)]*3
        assert db.execute("SELECT count(*) FROM scheduled_reports").fetchone() == (0,)
    assert list(tmp_path.glob("*.pre-0015-*.bak"))


def test_retry_conditions_follow_live_configuration_and_preserve_history(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    ctx = app.state.ctx
    client = TestClient(app)
    login(client)
    store = ctx.settings_store
    store.update_monitor(enabled=False)
    assert publish(engine, report(), ORIGIN)["version"] == 1
    store.update_notify(enabled=True, serverchan_sendkey=KEY, report_sessions=["post_market"],
                        report_updates=True, daily_limit=1)
    assert publish(engine, report(base_version=1, market_summary={"conclusion": "changed"},
                                  generated_at=DAY+"T22:00:00+08:00"), ORIGIN)["version"] == 2

    def fail(*args):
        raise NotificationError("provider_http_403")

    ctx.monitor.sender = fail
    ctx.monitor.deliver("serverchan", datetime.now(SH) + timedelta(seconds=5))
    payload = {"trade_date": DAY, "report_type": "post_market", "version": 2, "id": 1}

    def check(reason):
        result = client.get("/api/v1/publications?days=1&end_date="+DAY).json()
        row = result["rows"][2]
        assert row["delivery"]["status"] == "failed"
        assert row["delivery"]["can_retry"] == (reason is None)
        assert row["delivery"].get("retry_blocked") == reason
        assert "retry_blocked" not in row["delivery_history"][0]
        assert KEY not in str(result)
        if reason:
            assert client.post(ENDPOINT, json=payload, headers=HEAD).status_code == 409

    check("worker_unavailable")
    ctx.monitor.thread = SimpleNamespace(is_alive=lambda: True)
    store.update_notify(enabled=False)
    check("disabled")
    store.update_notify(enabled=True, report_sessions=[])
    check("unsubscribed")
    store.update_notify(report_sessions=["post_market"], report_updates=False)
    check("updates_disabled")
    store.update_notify(report_updates=True, clear_serverchan=True)
    check("no_key")
    store.update_notify(serverchan_sendkey=KEY)
    check(None)
    assert client.post(ENDPOINT, json=payload, headers=HEAD).json()["status"] == "queued"
    result = client.get("/api/v1/publications?days=1&end_date="+DAY).json()
    pending = result["rows"][2]["delivery"]
    assert result["attempts_today"] == result["daily_limit"] == 1
    assert pending["status"] == "pending" and pending["next_attempt"] == result["resets_at"]
