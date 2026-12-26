"""Release regression cases use temporary SQLite and an in-memory MCP bridge."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, event

from backend import archive
from backend.db import versions, notification_batches
from backend.portfolio import snapshot_history
from backend.report_quality import preflight
from backend.schemas import DailyReport
from mcp_server import main as standalone
from test_archive import DAY, TOKEN, engine
from test_backup_target import setup, freeze_settings, overdue
from test_market_data import META, CAL
from test_mcp_portfolio import bearer, rpc
from test_oauth import web, HEAD, BASE
from test_reliable_reports import period
from test_row_targets import example
from test_117_market import post
from test_118_market import timed_section
from test_119_market import BEFORE


def test_boolean_before_sdk_coercion(web, engine, monkeypatch):
    original = httpx.AsyncClient
    monkeypatch.setattr(standalone.httpx, 'AsyncClient', lambda **kw:
                        original(transport=httpx.ASGITransport(app=web.app), **kw))
    token = bearer(engine, "reports.write")
    app = standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer="")
    data = dict(example()["report"], is_test=False)
    with TestClient(app) as bridge:
        for client in (web, bridge):
            for flag in ("dry_run", "require_clean"):
                for value in ("off", "false", "true", 0, 1, None, [], {}):
                    result = rpc(client, token, "publish_daily_report", report=data, **{flag: value})
                    assert result["error_code"] == "invalid_boolean"
            assert rpc(client, token, "publish_daily_report", report=data, dry_run=True)["success"]
    with engine.connect() as conn:
        for table in (versions, notification_batches):
            assert conn.execute(select(table)).first() is None
    assert rpc(web, token, "publish_daily_report", report=data)["status"] == "created"


@pytest.mark.parametrize("session", ["pre_market", "intraday"])
def test_bad_explicit_sources_cannot_hide_late_quotes(engine, session):
    data = timed_section("stock_daily")
    data["report_type"] = session
    for refs in (["missing"], [[]], ["demo"], ["late", "late"], [], "late", None):
        data["stock_daily"][0]["source_ids"] = refs
        result = post(engine, data, dry_run=True, require_clean=True)
        assert not result["success"]
        assert "stock_daily.unverified_source" in result["quality"]["warnings"]


def test_partial_empty_list(engine):
    data = dict(example()["report"], is_test=False, dragon_tiger_list=[])
    data["data_quality"]["dragon_tiger_list"]["status"] = "partial"
    blocked = post(engine, data, require_clean=True)
    assert not blocked["success"] and "dragon_tiger_list.partial_list" in blocked["quality"]["warnings"]
    assert post(engine, data)["success"]
    assert period(engine)["dragon_tiger"]["covered_days"] == 0


def test_calendar_source_preserved_on_noop_and_mixed_import(web, engine):
    assert web.post('/api/v1/market/sync', headers=HEAD, json=dict(**META, calendar=CAL, dry_run=False)).json()['calendar_added'] == 2
    def state():
        return (web.get('/api/v1/market/status').json()['calendar'],
                web.get('/api/v1/runtime?details=true').json()['market_revision'])
    original = state()
    rows = [dict(trade_date='2026-01-06', is_open=True)]
    assert web.post('/api/v1/calendar', headers=HEAD, json=rows).is_success
    assert original == state()
    rows.append(dict(trade_date='2026-01-04', is_open=True))
    assert web.post('/api/v1/calendar', headers=HEAD, json=rows).is_success
    assert state()[0] == {"last_day": "2026-01-06", "count": 1}
    assert state()[1] != original[1]


@pytest.mark.parametrize("amount_only", [True, False])
def test_snapshot_amounts_need_close_time_even_on_retry(engine, amount_only):
    data = timed_section("portfolio_snapshot")
    row = data["portfolio_snapshot"][0]
    row.update(market_value_cny="1230", daily_pnl_cny="15", unrealized_pnl_cny="34")
    if amount_only:
        row.pop("close", None)
    data["data_sources"][-1]["acquired_at"] = BEFORE
    assert post(engine, data)["success"]
    item = snapshot_history(engine)[0]
    assert item["positions"] == 1 and item["market_value_cny"] is None
    assert period(engine)["portfolio"]["observed_snapshot_daily_pnl_cny"] is None
    normalized = DailyReport.model_validate(data).model_dump(mode="json")
    with engine.begin() as conn:
        stamp = conn.scalar(select(versions.c.saved_at))
        old = archive._evidence_hash(normalized, archive._legacy_hash(normalized), saved_at=stamp, legacy_119=True)
        conn.execute(versions.update().values(content_hash=old))
    assert post(engine, data)["status"] == "duplicate"
    data["data_sources"][-1]["acquired_at"] = DAY + "T15:30:00+08:00"
    data["base_version"] = 1
    data["generated_at"] = DAY + "T23:00:00+08:00"
    assert post(engine, data)["version"] == 2
    assert snapshot_history(engine)[0]["market_value_cny"] == "1230.00"


def test_no_rounding_across_threshold():
    assert 79.99 < preflight({"closes": {"usable": 4003, "total": 5004}})["rates_pct"]["closes"] < 80


def test_changed_site_zone_starts_grace(setup, monkeypatch):
    store, manager, uploads = setup
    start = datetime(2030, 1, 1, 14, tzinfo=timezone.utc)
    freeze_settings(monkeypatch, start - timedelta(days=2))
    store.update_general(timezone_name="UTC")
    store.update_backup(schedule_time="20:00")
    assert not manager.due(start)
    freeze_settings(monkeypatch, start)
    store.update_general(timezone_name="Asia/Shanghai")
    assert manager.due(start)
    freeze_settings(monkeypatch, start + timedelta(minutes=30))
    store.update_general(timezone_name="Asia/Shanghai")
    assert overdue(manager, start + timedelta(seconds=3599)) == "resolved"
    assert overdue(manager, start + timedelta(hours=1)) == "active"


def test_database_contention_before_upload(engine, setup):
    store, manager, uploads = setup
    manager.thread = SimpleNamespace(is_alive=lambda: True)
    assert manager.request()[0]
    def fast_timeout(conn):
        conn.connection.driver_connection.execute("PRAGMA busy_timeout=10")
    with engine.connect() as blocker:
        blocker.exec_driver_sql("BEGIN IMMEDIATE")
        event.listen(engine, "engine_connect", fast_timeout)
        try:
            assert manager._run_queued()
            assert manager.status()["waiting_for_lock"] and not uploads
        finally:
            event.remove(engine, "engine_connect", fast_timeout)
    assert manager._run_queued()
    assert uploads == [set()] and not manager.status()["queued"]
