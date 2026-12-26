"""One-shot, confirmed publication with a local test database and no outbound calls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError

from backend import scheduled_reports as tasks
from backend.archive import publish
from backend.db import scheduled_reports as jobs, calendar, logs, versions, notification_batches as batches
from backend.main import create_app
from backend.portfolio import LedgerError
from backend.security import password_hash
from test_archive import DAY, HEAD, ORIGIN, TOKEN, engine, report
from test_reliable_reports import login

PATH = "/api/v1/scheduled-reports"
DUE = int(datetime.fromisoformat(DAY+"T21:00:00+08:00").timestamp())


@pytest.fixture
def web(engine, monkeypatch):
    # Manual ticks simulate restarts without timing dependencies.
    monkeypatch.setattr(tasks, "now", lambda: DUE - 600)
    monkeypatch.setattr(tasks.ScheduleWorker, "start", lambda self: None)
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    app.state.settings_store.update_monitor(enabled=False)
    with TestClient(app) as client:
        yield client


def draft(**kw):
    return {"timezone": "Asia/Shanghai", "run_at": DAY+"T21:00", "report": report(**kw).model_dump(mode="json")}


def preview(web, args):
    response = web.post(PATH+"/preview", json=args, headers=HEAD)
    assert response.status_code == 200, response.text
    return {**args, "confirmation": response.json()["confirmation"]}


def queue(web, args=None):
    body = preview(web, args or draft())
    response = web.post(PATH, json=body, headers=HEAD)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def row(engine, key=1):
    with engine.connect() as conn:
        return conn.execute(select(jobs).where(jobs.c.id == key)).mappings().one()


def count(engine, table):
    with engine.connect() as conn:
        return conn.scalar(select(func.count()).select_from(table))


def test_preview_confirmation_privacy_and_cancellation(engine, web):
    args = draft(market_summary={"conclusion": "don't echo this"})
    assert web.get(PATH).status_code == 401
    assert web.post(PATH+"/preview", json=args, headers=HEAD).status_code == 401
    login(web)
    assert web.post(PATH+"/preview", json=args).status_code == 403
    assert web.post(PATH, json=args, headers=HEAD).status_code == 422
    checked = preview(web, args)
    assert not any(count(engine, table) for table in (jobs, versions, logs, batches))
    for changed in ({"run_at": DAY+"T21:02"}, {"report": draft()["report"]}, {"confirmation": "invalid"}):
        assert web.post(PATH, json={**checked, **changed}, headers=HEAD).status_code == 409
    result = web.post(PATH, json=checked, headers=HEAD)
    assert result.status_code == 200
    assert row(engine).payload.startswith("enc:v1:")
    assert "don't echo" not in row(engine).payload
    for resp in (result, web.get(PATH)):
        assert "payload" not in resp.text and "don't echo" not in resp.text and "enc:v1:" not in resp.text
    assert web.post(PATH+"/preview", json=args, headers=HEAD).status_code == 409
    assert web.post(PATH+"/1/cancel", json={}).status_code == 403
    assert web.post(PATH+"/1/cancel", headers=HEAD).status_code == 200
    assert row(engine).status == "cancelled" and row(engine).payload is None
    assert web.post(PATH, json=checked, headers=HEAD).status_code == 409
    assert not tasks.ScheduleWorker(web.app.state.ctx).tick(DUE)
    assert not count(engine, versions)
    assert queue(web, args) == 2


def test_invalid_drafts_and_time_policy(engine, web):
    login(web)
    for args, reason in [
        (draft(is_test=True), "schedule_test_not_allowed"),
        (draft(market_summary={"is_test": True}), "schedule_test_not_allowed"),
        ({**draft(), "run_at": DAY+"T18:00"}, "schedule_out_of_range"),
        ({**draft(), "run_at": "2026-01-12T21:00"}, "schedule_out_of_range"),
        ({**draft(), "run_at": DAY+"T21:00+04:00"}, "invalid_schedule_time"),
        ({**draft(), "timezone": "UTC"}, "schedule_timezone_changed"),
        (draft(generated_at=DAY+"T22:00:00+08:00"), "schedule_before_generation"),
        (draft(base_version=4), "base_version_mismatch"),
    ]:
        assert web.post(PATH+"/preview", headers=HEAD, json=args).json()["detail"] == reason
    with engine.begin() as conn:
        conn.execute(update(calendar).values(is_open=0))
    assert web.post(PATH+"/preview", headers=HEAD, json=draft()).json()["detail"] == "market_closed"
    assert not count(engine, jobs) and not count(engine, logs)


def test_site_timezone_explicit_and_dst_guard():
    assert tasks.resolve_run_at(DAY+"T21:00+08:00", "Asia/Shanghai", DUE-604800) == DUE
    zone = "America/Los_Angeles"
    for wall in ("2026-03-08T02:30", "2026-11-01T01:15"):
        with pytest.raises(LedgerError, match="invalid_schedule_time"):
            tasks.resolve_run_at(wall, zone, 0)
    early = int(datetime.fromisoformat("2026-11-01T01:15-07:00").timestamp())
    assert tasks.resolve_run_at("2026-11-01T01:15-08:00", zone, early-60) == early+3600


def test_concurrent_confirm_and_workers_preserve_subscription(engine, web, monkeypatch):
    login(web)
    ctx = web.app.state.ctx
    # No real sender and no live service. Check only the transactional outbox.
    ctx.monitor.stop()
    ctx.settings_store.update_notify(enabled=True, serverchan_sendkey="SCT"+"a"*30, report_sessions=["post_market"])
    checked = preview(web, draft())
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: web.post(PATH, headers=HEAD, json=checked), range(4)))
    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    assert not tasks.ScheduleWorker(ctx).tick(DUE-1)
    monkeypatch.setattr(tasks, "now", lambda: DUE)
    assert web.post(PATH+"/1/cancel", headers=HEAD).status_code == 409
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda _: tasks.ScheduleWorker(ctx).tick(DUE), range(5)))
    assert row(engine).status == "completed" and row(engine).version == 1 and row(engine).attempts == 1
    assert row(engine).payload is None and row(engine).result == "created"
    assert count(engine, batches) == count(engine, versions) == count(engine, logs) == 1
    with engine.connect() as conn:
        assert conn.scalar(select(logs.c.source)) == "scheduled"


@pytest.mark.parametrize("change,expected", [("close", "market_closed"), ("edit", "base_version_mismatch"),
                                              ("corrupt", "schedule_draft_invalid"), ("late", "schedule_expired")])
def test_execution_guards_and_terminal_scrubbing(engine, web, change, expected):
    login(web)
    queue(web)
    if change == "edit":
        publish(engine, report(market_summary={"conclusion": "newer evidence"}), ORIGIN)
    elif change in ("close", "corrupt"):
        with engine.begin() as conn:
            conn.execute(update(calendar).values(is_open=0) if change == "close" else update(jobs).values(payload="private"))
    tasks.ScheduleWorker(web.app.state.ctx).tick(DUE + (86400 if change == "late" else 0))
    task = row(engine)
    assert task.status == "failed" and task.last_error == expected and task.payload is None
    assert count(engine, versions) == int(change == "edit")


def test_crash_after_archive_and_lease_fencing(engine, web):
    login(web)
    queue(web)
    original = tasks.claim(engine, DUE)
    assert original and not tasks.claim(engine, DUE+1)
    publish(engine, report(), ORIGIN, source="scheduled")
    recovered = tasks.claim(engine, DUE+tasks.LEASE)
    tasks.settle(web.app.state.ctx, original, DUE, error="stale")
    assert row(engine).status == "running"
    tasks.execute(web.app.state.ctx, recovered, DUE+tasks.LEASE)
    assert row(engine).result == "duplicate" and row(engine).payload is None
    assert count(engine, versions) == 1


def test_retry_then_restart_and_max_attempts(engine, web, monkeypatch):
    login(web)
    queue(web)
    queue(web, draft(report_type="intraday"))

    def broken(*args, **kwargs):
        raise OperationalError("private", None, RuntimeError("draft contents"))

    with monkeypatch.context() as m:
        m.setattr(tasks, "publish", broken)
        worker = tasks.ScheduleWorker(web.app.state.ctx)
        assert worker.tick(DUE) and worker.tick(DUE)
        assert row(engine).next_attempt == DUE+60
        assert row(engine).payload and not worker.tick(DUE+59)
        assert worker.tick(DUE+60) and worker.tick(DUE+60)
        assert row(engine).next_attempt == DUE+180
        assert worker.tick(DUE+180)
        assert row(engine).attempts == 3 and not row(engine).payload and row(engine).status == "failed"
    assert tasks.ScheduleWorker(web.app.state.ctx).tick(DUE+640)
    assert row(engine, 2).status == "completed" and row(engine, 2).payload is None
    assert "draft contents" not in json.dumps(web.get(PATH).json())


def test_revision_guard_and_preserved_payload(engine, web):
    login(web)
    assert publish(engine, report(), ORIGIN)["status"] == "created"
    assert web.post(PATH+"/preview", headers=HEAD, json=draft()).json()["detail"] == "schedule_duplicate"
    revised = draft(base_version=1, generated_at=DAY+"T20:49:00+08:00",
                    market_summary={"source": "example", "conclusion": "amended"})
    queue(web, revised)
    assert tasks.ScheduleWorker(web.app.state.ctx).tick(DUE)
    task = row(engine)
    assert (task.status, task.version, task.result) == ("completed", 2, "updated")
    with engine.connect() as conn:
        raw = conn.scalar(select(versions.c.payload).where(versions.c.version == 2))
    assert json.loads(raw) == revised["report"]
    assert list(json.loads(raw)["market_summary"]) == ["source", "conclusion"]


def test_expired_unclaimed_job_does_not_adopt_an_unrelated_publication(engine, web):
    login(web)
    queue(web)
    publish(engine, report(), ORIGIN, source="manual")
    assert tasks.ScheduleWorker(web.app.state.ctx).tick(DUE+86400)
    assert row(engine).last_error == "schedule_expired" and row(engine).payload is None
    assert count(engine, versions) == count(engine, logs) == 1


def test_schedule_targets_are_bound_to_confirmation_and_rechecked(engine, web, monkeypatch):
    login(web)
    args = {**draft(), "min_completeness": 100}
    blocked = web.post(PATH+"/preview", json=args, headers=HEAD).json()
    assert blocked["error_code"] == "quality_target_missed" and "confirmation" not in blocked
    assert not count(engine, jobs)
    accepted = preview(web, {**draft(), "min_verified": 1})
    assert web.post(PATH, json={**accepted,"min_verified":0}, headers=HEAD).status_code == 409
    assert web.post(PATH, json=accepted, headers=HEAD).is_success
    seen = []
    def record(*args, **kwargs):
        seen.append(kwargs["targets"].min_verified)
        return publish(*args, **kwargs)
    monkeypatch.setattr(tasks,"publish",record)
    tasks.ScheduleWorker(web.app.state.ctx).tick(DUE)
    assert row(engine).status == "completed" and seen == [1]


def test_row_goals_persist_and_bind_scheduling(engine, web, monkeypatch):
    login(web)
    args = {**draft(), "min_indices": 75}
    failure = web.post(PATH+"/preview", json=args, headers=HEAD).json()
    assert failure["error_code"] == "quality_target_missed" and "confirmation" not in failure
    args["report"]["market_indices"] = [{"market": "SH", "code": "000001", "pct_change": 1.2}]
    args["report"]["data_quality"]["market_indices"] = {"status": "verified", "source_ids": ["example"]}
    checked = preview(web, args)
    assert web.post(PATH, json={**checked, "min_indices": 74}, headers=HEAD).status_code == 409
    assert web.post(PATH, json=checked, headers=HEAD).status_code == 200
    seen = []
    def capture(*args, **kw):
        seen.append(kw["targets"].min_indices)
        return publish(*args, **kw)
    monkeypatch.setattr(tasks, "publish", capture)
    assert tasks.ScheduleWorker(web.app.state.ctx).tick(DUE)
    assert seen == [75] and row(engine).status == "completed"


def test_pending_schedule_blocks_history_repair_even_after_preview(engine, web):
    login(web)
    publish(engine, report(), ORIGIN)
    proposal = draft(base_version=1, market_summary={"conclusion":"repair"}, generated_at=DAY+"T20:41:00+08:00")
    repair = {"trade_date": DAY, "report_type": "post_market", "version": 1, "report": proposal["report"]}
    path = "/api/v1/report-repairs/"
    check = web.post(path+"preview", json=repair, headers=HEAD).json()
    confirmed = {**repair, "confirmation": check["repair"]["confirmation"]}
    queue(web, proposal)
    assert web.post(path+"preview", json=repair, headers=HEAD).json()["error_code"] == "schedule_slot_busy"
    assert web.post(path+"confirm", json=confirmed, headers=HEAD).json()["error_code"] == "schedule_slot_busy"
    assert count(engine, versions) == 1 and row(engine).status == "pending"
