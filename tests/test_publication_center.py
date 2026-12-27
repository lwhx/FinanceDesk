"""Timeline regression checks use temporary archives and never contact a provider."""
import json
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from backend.archive import publish
from backend.crypto import ConfigCrypto, generate_master_key
from backend.db import calendar, logs, notification_batches, notification_attempts, publication_deliveries, versions
from backend.main import create_app
from backend.publication_center import publications
from backend.report_spaces import SESSIONS
from backend.schemas import SH
from backend.security import password_hash
from backend.settings import SettingsStore, SettingsSnapshot, GeneralSettings, MonitorSettings, NotifySettings
from test_archive import DAY, ORIGIN, TOKEN, engine, report
from test_reliable_reports import login

URL = "/api/v1/publications"
NOW = datetime(2026, 1, 5, 22, tzinfo=SH)


def test_publications_access_limits_and_no_side_effects(engine):
    report_data = report(market_summary={"conclusion": "PRIVATE REPORT TEXT"})
    publish(engine, report_data, ORIGIN, source="mcp", token_name="PRIVATE TOKEN NAME")
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as client:
        assert client.get(URL).status_code == 401
        assert client.get(URL, headers={"Authorization": "Bearer " + TOKEN}).status_code == 401
        login(client)
        for query in ("days=0", "days=32", "end_date=9999-12-31", "end_date=0001-01-01", "end_date=bad"):
            assert client.get(URL + "?" + query).status_code == 422
        assert len(client.get(URL).json()["rows"]) == 42
        with engine.connect() as conn:
            def snapshot():
                return [conn.execute(select(t)).all() for t in (logs, versions, notification_batches, notification_attempts, publication_deliveries)]
            before = snapshot()
            response = client.get(URL, params={"days": 31, "end_date": DAY})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert "PRIVATE" not in response.text and "token_" not in response.text and "payload" not in response.text
            assert len(response.json()["rows"]) == 93
            assert response.json()["rows"][2]["state"] == "archived"
            assert before == snapshot()


def test_closures_unknown_calendar_and_actual_deadlines(engine):
    with engine.begin() as conn:
        conn.execute(insert(calendar), [
            {"trade_date": "2026-01-04", "is_open": 0}, {"trade_date": "2026-01-06", "is_open": 0},
            {"trade_date": "2026-01-07", "is_open": 1}])
    settings = SettingsSnapshot(monitor=MonitorSettings(
        pre_market_deadline="08:45", intraday_deadline="11:12", report_deadline="21:55"))
    view = publications(engine, settings, days=3, now=NOW.replace(hour=11, minute=11))
    rows = view["rows"]
    assert [row["report_type"] for row in rows[:3]] == list(SESSIONS)
    assert [row["state"] for row in rows[:3]] == ["missing", "waiting", "waiting"]
    assert [row["monitor_enabled"] for row in rows[:3]] == [False, False, True]
    assert [row["planned"] for row in rows[:3]] == ["09:00", "10:00", "20:30"]
    assert [row["deadline"] for row in rows[:3]] == ["08:45", "11:12", "21:55"]
    assert all(row["state"] == "closed" and not row["overdue"] for row in rows[3:6])
    assert all(row["state"] == "calendar_unknown" and not row["overdue"] for row in rows[6:])
    assert view["future_missing"] == [(NOW.date()+timedelta(days=i)).isoformat() for i in range(3, 15)]
    due = publications(engine, settings, days=1, now=NOW.replace(hour=11, minute=12))
    assert due["rows"][1]["overdue"] and not due["rows"][2]["overdue"]
    # Browsing history must not move the upcoming calendar coverage window.
    history = publications(engine, settings, date(2026, 1, 4), days=1, now=NOW)
    assert history["future_missing"] == view["future_missing"]


def test_submission_and_latest_archive_are_independent_of_tests_duplicate_and_conflict(engine):
    publish(engine, report(report_type="pre_market", is_test=True), ORIGIN, source="mcp")
    publish(engine, report(report_type="intraday", base_version=1), ORIGIN, source="mcp")
    publish(engine, report(), ORIGIN, source="mcp")
    publish(engine, report(base_version=1, market_summary={"conclusion": "revision"},
                           generated_at=DAY+"T22:00:00+08:00"), ORIGIN, source="manual")
    publish(engine, report(), ORIGIN, source="mcp")
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.report_type == "daily_market", versions.c.version == 1)
                     .values(saved_at=NOW.isoformat()))
        conn.execute(update(logs).where(logs.c.status == "duplicate").values(saved_at=(NOW+timedelta(seconds=8)).isoformat()))
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW)
    pre, intra, post = view["rows"]
    assert pre["state"] == "test_only" and pre["last_test_at"] and pre["overdue"]
    assert pre["submission"] is None and pre["version"] is None and pre["delivery"] is None
    assert intra["state"] == "rejected" and intra["overdue"]
    assert intra["submission"]["error_code"] == "base_version_mismatch"
    assert post["state"] == "archived" and post["version"] == 2 and not post["overdue"]
    assert post["submission"]["status"] == "duplicate" and post["submission"]["version"] == 1
    assert view["latest_mcp_archive_at"] == int(NOW.timestamp())
    assert view["latest_mcp_at"] == int(NOW.timestamp()) + 8
    publish(engine, report(market_summary={"conclusion": "another"}), ORIGIN, source="scheduled")
    latest = publications(engine, SettingsSnapshot(), days=1, now=NOW)["rows"][2]
    assert latest["version"] == 2 and latest["state"] == "archived"
    assert latest["submission"]["source"] == "scheduled" and latest["submission"]["status"] == "conflict"
    assert latest["submission"]["automated_archive"] is True
    assert latest["archive_source"] == "manual"


def test_unassigned_validation_failure_and_test_do_not_forge_formal_arrival(engine):
    with engine.begin() as conn:
        conn.execute(insert(logs).values(saved_at=NOW.isoformat(), trade_date="unknown", report_type="unknown",
                                         status="rejected", source="mcp", error_code="validation_failed"))
    publish(engine, report(is_test=True), ORIGIN, source="mcp")
    view = publications(engine, SettingsSnapshot(), days=1, now=NOW)
    assert view["latest_mcp_submission"]["trade_date"] == "unknown"
    assert view["latest_mcp_submission"]["error_code"] == "validation_failed"
    assert view["latest_mcp_archive_at"] is None
    assert all(row["submission"] is None for row in view["rows"])


def test_site_day_quota_and_sensitive_configuration(engine):
    now = NOW.replace(hour=7)  # UTC 23:00 on the previous date
    key = "SCT" + "a" * 30
    settings = SettingsSnapshot(general=GeneralSettings(timezone="UTC"),
                                notify=NotifySettings(enabled=True, serverchan_sendkey=key,
                                                      report_sessions=("pre_market",), daily_limit=3))
    ts = int(now.timestamp())
    with engine.begin() as conn:
        batch = conn.execute(insert(notification_batches).values(
            channel="serverchan", kind="test", incident_ids="[]", message="PRIVATE MESSAGE",
            status="accepted", created_at=ts, next_attempt=ts, attempts=1)).inserted_primary_key[0]
        for channel, at in (("serverchan", ts), ("telegram", ts), ("serverchan", ts-86400)):
            conn.execute(insert(notification_attempts).values(batch_id=batch, channel=channel,
                                                                attempted_at=at, status="accepted"))
    view = publications(engine, settings, days=1, now=now)
    assert view["today"] == "2026-01-04" and view["resets_at"] == ts + 3600
    assert view["attempts_today"] == 1 and view["daily_limit"] == 3
    assert view["report_sessions"] == ["pre_market"] and view["serverchan_state"] == "configured"
    assert key not in json.dumps(view) and "PRIVATE MESSAGE" not in json.dumps(view)


def test_skipped_at_publication_not_reinterpreted_after_settings_change(engine):
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    store.update_notify(enabled=False)
    publish(engine, report(report_type="pre_market"), ORIGIN)
    store.update_notify(enabled=True, report_sessions=["intraday"])
    publish(engine, report(report_type="intraday"), ORIGIN)
    store.update_notify(serverchan_sendkey="SCT" + "a" * 30)
    publish(engine, report(), ORIGIN)
    store.update_notify(report_sessions=list(SESSIONS))

    def decisions():
        rows = publications(engine, store.snapshot(), days=1, now=NOW)["rows"]
        assert all(not r["delivery"]["can_retry"] for r in rows)
        return [r["delivery"]["status"] for r in rows]

    assert decisions() == ["disabled", "no_key", "unsubscribed"]
    publish(engine, report(base_version=1, market_summary={"conclusion": "revision"},
                           generated_at=DAY+"T22:00:00+08:00"), ORIGIN)
    store.update_notify(report_updates=True)
    assert decisions() == ["disabled", "no_key", "updates_disabled"]
    with engine.begin() as conn:
        # Older versions have no durable delivery decision at all.
        conn.execute(publication_deliveries.delete().where(publication_deliveries.c.version == 2))
    assert decisions() == ["disabled", "no_key", "unknown"]


def test_failed_notification_stays_with_original_day_and_version(engine):
    from backend.notifications import NotificationError
    from test_serverchan_reports import worker

    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    store.update_monitor(enabled=False)
    store.update_notify(enabled=True, serverchan_sendkey="SCT" + "x" * 30, report_sessions=["post_market"])
    assert publish(engine, report(), ORIGIN)["version"] == 1
    when = datetime.now(SH) + timedelta(seconds=2)

    def latest():
        return publications(engine, store.snapshot(), end_date=date.fromisoformat(DAY), days=1, now=when)["rows"][2]

    queued = latest()["delivery"]
    assert queued["status"] == "pending" and not queued["can_retry"] and queued["id"]

    def fail(*args):
        raise NotificationError("provider_http_403")

    worker(engine, store, fail).deliver("serverchan", when)
    assert publish(engine, report(), ORIGIN)["status"] == "duplicate"
    failed = latest()
    assert failed["submission"]["status"] == "duplicate" and failed["state"] == "archived"
    delivery = failed["delivery"]
    assert delivery["status"] == "failed" and delivery["last_error"] == "provider_http_403"
    assert delivery["id"] == queued["id"] and delivery["attempts"] == 1 and delivery["can_retry"]
    assert publish(engine, report(base_version=1, market_summary={"conclusion": "changed"},
                                  generated_at=DAY+"T22:00:00+08:00"), ORIGIN)["version"] == 2
    assert latest()["delivery"]["status"] == "updates_disabled"
    assert [(r["version"], r["status"]) for r in latest()["delivery_history"]] == [
        (2, "updates_disabled"), (1, "failed")]
    assert latest()["delivery_history"][1]["last_error"] == "provider_http_403"
    assert all("can_retry" not in r for r in latest()["delivery_history"])


def test_plan_scope_persists_and_never_changes_monitor_rules_or_schedules(engine):
    from test_archive import HEAD
    from backend.db import scheduled_reports, app_settings
    from backend.publication_plans import KEY

    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    client = TestClient(app)
    route = URL + "/plans"
    rules = {
        "pre_market": {"enabled": False, "start_date": None},
        "intraday": {"enabled": True, "start_date": "2026-01-06"},
        "post_market": {"enabled": True, "start_date": DAY},
    }
    body = {"plans": rules, "revision": "initial"}
    assert client.post(route, headers=HEAD, json=body).status_code == 401
    login(client)
    assert client.post(route, json=body).status_code == 403
    for bad in ({"enabled": 1, "start_date": None}, {"enabled": True, "start_date": "2026-02-29"},
                {"enabled": True, "start_date": 0}, {"enabled": True, "start_date": None, "other": "x"}):
        invalid = {**body, "plans": {**rules, "intraday": bad}}
        assert client.post(route, json=invalid, headers=HEAD).status_code == 422
    store = app.state.settings_store
    before = store.snapshot()
    base = publications(engine, before, days=1, now=NOW)
    assert all(r["overdue"] and not r["historical_gap"] for r in base["rows"])
    saved = client.post(route, json=body, headers=HEAD)
    assert saved.status_code == 200 and saved.json()["plans"] == rules
    assert client.post(route, json=body, headers=HEAD).status_code == 409
    with engine.connect() as conn:
        assert conn.execute(select(app_settings.c.is_secret).where(app_settings.c.key == KEY)).scalar_one() == 0
        for table in (scheduled_reports, logs, notification_batches, notification_attempts):
            assert conn.execute(select(table)).all() == []
    assert store.reload() == before
    summary = publications(engine, before, days=2, now=NOW)
    pre, intra, post = summary["rows"][:3]
    assert summary["plans_revision"] == saved.json()["plans_revision"] != "initial"
    assert summary["plans"] == rules
    for r in (pre, intra):
        assert not r["in_plan"] and r["state"] == "historical_gap" and not r["overdue"] and r["historical_gap"]
    assert post["in_plan"] and not post["historical_gap"] and post["overdue"] and post["state"] == "missing"
    assert all(not r["historical_gap"] for r in summary["rows"][3:])  # unknown day
    morning = publications(engine, before, days=1, now=NOW.replace(hour=8))
    assert morning["rows"][0]["state"] == "outside_plan"
    assert publish(engine, report(report_type="pre_market"), ORIGIN, source="manual")["success"]
    filled = publications(engine, before, days=1, now=NOW)["rows"][0]
    assert not filled["in_plan"] and not filled["historical_gap"] and filled["state"] == "archived"


def test_appointment_blocks_manual_first_archive_even_after_preview(engine):
    from backend.db import scheduled_reports as jobs
    from test_archive import HEAD
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    client = TestClient(app)
    login(client)
    draft = report().model_dump(mode="json")
    target = "?backfill=" + DAY + "%2Fpost_market"
    preview, save = "/api/v1/reports/preview" + target, "/api/v1/reports/import" + target
    for invalid in (save.replace(DAY, "2026-01-06"), preview.replace("post_market", "intraday")):
        mismatch = client.post(invalid, json=draft, headers=HEAD)
        assert mismatch.status_code == 422 and mismatch.json()["detail"] == "backfill_target_mismatch"
    assert client.post(preview, json=draft, headers=HEAD).json()["success"]
    ts = int(NOW.timestamp()) + 600
    with engine.begin() as conn:
        conn.execute(insert(jobs).values(trade_date=DAY, report_type="post_market", run_at=ts, created_at=ts-1200,
                                         next_attempt=ts, payload="PROTECTED", status="pending"))

    def check():
        return publications(engine, SettingsSnapshot(), days=1, now=NOW)["rows"][2]

    slot = check()
    assert slot["schedule"] == dict(id=1, status="pending", run_at=ts, attempts=0, retry_at=None)
    assert slot["overdue"] and "PROTECTED" not in json.dumps(slot)
    for route in (preview, save):
        assert client.post(route, json=draft, headers=HEAD).json()["error_code"] == "schedule_slot_busy"
    assert check()["submission"]["error_code"] == "schedule_slot_busy"
    assert client.post("/api/v1/reports/preview", json=draft, headers=HEAD).json()["success"]
    assert client.post(save, json={**draft, "is_test": True}, headers=HEAD).json()["error_code"] == "backfill_requires_first_version"
    assert publish(engine, report(is_test=True), ORIGIN, source="manual")["success"]
    assert publish(engine, report(), ORIGIN, source="mcp", dry_run=True)["success"]
    assert publish(engine, report(), ORIGIN, source="scheduled", dry_run=True)["success"]
    with engine.begin() as conn:
        conn.execute(update(jobs).values(status="running"))
    assert check()["schedule"]["status"] == "running"
    assert client.post(save, json=draft, headers=HEAD).json()["error_code"] == "schedule_slot_busy"
    with engine.begin() as conn:
        conn.execute(update(jobs).values(status="cancelled"))
    assert check()["schedule"] is None and check()["version"] is None
    assert client.post(save, json=draft, headers=HEAD).json()["success"]
    assert client.post(save, json=draft, headers=HEAD).json()["error_code"] == "backfill_requires_first_version"


def test_only_formal_versions_are_in_delivery_history(engine):
    from backend.db import legacy_tests
    publish(engine, report(), ORIGIN)
    publish(engine, report(base_version=1, generated_at=DAY+"T21:00:00+08:00",
                           market_summary={"conclusion":"second version"}), ORIGIN)
    with engine.begin() as conn:
        conn.execute(publication_deliveries.delete().where(publication_deliveries.c.version == 1))
        conn.execute(insert(legacy_tests).values(trade_date=DAY, version=2))
    rows = publications(engine, SettingsSnapshot(), days=1, now=NOW)["rows"]
    assert [r["migration_pending"] for r in rows] == [False, False, True]
    assert rows[-1]["version"] == 1
    assert rows[-1]["delivery_history"] == [dict(version=1, decision="unknown", status="unknown")]


def test_alert_channels_and_subscriptions_are_independent_of_plan(engine):
    from test_serverchan_reports import KEY, worker
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    store.update_notify(enabled=True, serverchan_sendkey=KEY, events=["pre_market_missing"],
                        telegram_bot_token="123456:" + "x" * 25, telegram_chat_id="9090909",
                        report_sessions=["post_market"])
    view = publications(engine, store.snapshot(), days=1, now=NOW)
    assert view["monitor_enabled"]
    assert view["alert_sessions"] == ["pre_market"] and view["report_sessions"] == ["post_market"]
    assert view["alert_channels"] == ["serverchan", "telegram"]
    assert not view["rows"][0]["monitor_enabled"] and view["rows"][2]["monitor_enabled"]
    assert "9090909" not in str(view) and KEY not in str(view) and "123456:" not in str(view)
    with engine.begin() as conn:
        conn.execute(insert(calendar), [
            {"trade_date": (NOW.date() + timedelta(days=i)).isoformat(), "is_open": i % 2}
            for i in range(1, 15) if i != 8])
    status = worker(engine, store, lambda *_: None).status(NOW)
    refresh = publications(engine, store.snapshot(), days=1, now=NOW)
    assert status["future_missing"] == refresh["future_missing"] == ["2026-01-13"]
    store.update_notify(enabled=False)
    assert publications(engine, store.snapshot(), days=1, now=NOW)["alert_channels"] == []


def test_cross_year_calendar_uses_site_date_and_known_closures(engine):
    from test_serverchan_reports import worker
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    m = worker(engine, store, lambda *_: None)
    now = datetime(2026, 12, 1, 1, tzinfo=SH)
    assert m.status(now.replace(month=9))["year_boundary"] is None
    with engine.begin() as conn:
        conn.execute(insert(calendar), [
            {"trade_date": (now.date()+timedelta(days=i)).isoformat(), "is_open": i % 2}
            for i in range(1, 15)])
        conn.execute(insert(calendar), [
            {"trade_date": f"2027-01-{i:02d}", "is_open": i % 2}
            for i in range(1, 32) if i not in (1, 31)])
    view = publications(engine, store.snapshot(), end_date=NOW.date(), days=1, now=now)
    assert view["future_missing"] == []
    assert view["year_boundary"] == m.status(now)["year_boundary"] == dict(
        year=2027, start_date="2027-01-01", end_date="2027-01-31", missing=["2027-01-01", "2027-01-31"])
    jan = datetime(2027, 1, 2, 0, 1, tzinfo=SH)
    assert m.status(jan)["year_boundary"]["missing"] == ["2027-01-31"]
    with engine.begin() as conn:
        conn.execute(insert(calendar).values(trade_date="2027-01-31", is_open=0))
    assert m.status(jan)["year_boundary"]["missing"] == []
