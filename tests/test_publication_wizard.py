"""The publication wizard cannot send, reopen or implicitly replay a report."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from backend.archive import publish
from backend.db import app_settings, notification_batches as batches
from backend.main import create_app
from backend.security import password_hash
from test_archive import DAY, HEAD, ORIGIN, TOKEN, engine, report
from test_reliable_reports import login

BASE = "/api/v1/publications"
SAVE = BASE + "/wizard"
PREVIEW = SAVE + "/preview"
KEY = "SCT" + "a" * 30


@pytest.fixture
def prepared(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    # No lifespan thread or network. An authenticated request exercises the real routers.
    client = TestClient(app)
    store = app.state.settings_store
    store.update_monitor(rules={"mcp_publish": False}, min_free_mib=42, intraday_deadline="11:03")
    store.update_notify(enabled=True, serverchan_sendkey=KEY, events=["disk_space", "report_missing"],
                        daily_limit=29, report_excerpt=True, report_updates=True, report_sessions=["post_market"])
    publish(engine, report(market_summary={"conclusion": "private text"}), ORIGIN)
    login(client)
    view = client.get(BASE).json()
    draft = dict(revision=view["plans_revision"], settings_revision=view["settings_revision"],
                 plans=view["plans"], monitor_sessions=["intraday"], alert_sessions=["intraday"],
                 report_sessions=["intraday"])
    draft["plans"]["pre_market"]["enabled"] = False
    draft["plans"]["intraday"]["start_date"] = DAY
    return client, store, draft


def state(engine):
    with engine.connect() as conn:
        return [conn.execute(select(table)).all() for table in (app_settings, batches)]


def test_preview_permission_and_validation(engine, prepared):
    client, _, body = prepared
    before = state(engine)
    for path in (PREVIEW, SAVE):
        assert client.post(path, json=body).status_code == 403
        assert client.post(path, headers={**HEAD, "Origin": "https://untrusted.invalid"}, json=body).status_code == 403
    assert client.post(SAVE, headers=HEAD, json=body).status_code == 422
    assert client.post(SAVE, headers=HEAD, json={**body, "confirmation": "fake"}).status_code == 409
    for bad in ({"monitor_sessions": ["unknown"]}, {"report_sessions": ["intraday", "intraday"]},
                {"enabled": True}, {"report_updates": False}):
        assert client.post(PREVIEW, headers=HEAD, json={**body, **bad}).status_code == 422
    client.cookies.clear()
    for path in (PREVIEW, SAVE):
        assert client.post(path, headers={**HEAD, "Authorization": "Bearer " + TOKEN}, json=body).status_code == 401
    assert state(engine) == before


def test_atomic_save_preserves_other_settings_and_cancels_only_previewed_items(engine, prepared):
    client, store, body = prepared
    before = state(engine)
    preview = client.post(PREVIEW, headers=HEAD, json=body)
    assert preview.status_code == 200
    assert KEY not in preview.text and "private text" not in preview.text
    assert preview.json()["expired"] == preview.json()["reports"] == 1 and preview.json()["sending"] == 0
    assert state(engine) == before
    request = {**body, "confirmation": preview.json()["confirmation"]}
    assert client.post(SAVE, headers=HEAD, json={**request, "monitor_sessions": []}).status_code == 409
    assert before == state(engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: client.post(SAVE, headers=HEAD, json=request).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    saved = client.get(BASE).json()
    assert saved["plans"] == body["plans"] and saved["plans_revision"] != body["revision"]
    assert saved["settings_revision"] != body["settings_revision"]
    for key in ("monitor_sessions", "report_sessions", "alert_sessions"):
        assert saved[key] == ["intraday"]
    settings = store.snapshot()
    assert settings.notify.events == ("disk_space", "intraday_missing")
    assert settings.notify.serverchan_sendkey == KEY and settings.notify.daily_limit == 29
    assert settings.notify.report_excerpt and settings.notify.report_updates
    assert not settings.monitor.rules["mcp_publish"] and settings.monitor.min_free_mib == 42
    assert settings.monitor.intraday_deadline == "11:03"
    assert [b.status for b in state(engine)[1]] == ["expired"]


@pytest.mark.parametrize("change", ["monitor", "notify", "timezone", "queue", "plans"])
def test_stale_configuration_or_queue_rejected_without_partial_changes(engine, prepared, change):
    client, store, body = prepared
    token = client.post(PREVIEW, headers=HEAD, json=body).json()["confirmation"]
    if change == "monitor":
        store.update_monitor(intraday_deadline="15:00")
    elif change == "notify":
        store.update_notify(report_updates=False)
    elif change == "timezone":
        store.update_general(timezone_name="UTC")
    elif change == "queue":
        with engine.begin() as conn:
            conn.execute(update(batches).values(status="sending"))
    else:
        assert client.post(BASE + "/plans", headers=HEAD, json=dict(plans=body["plans"], revision=body["revision"])).is_success
    before = state(engine)
    assert client.post(SAVE, headers=HEAD, json={**body, "confirmation": token}).status_code == 409
    assert before == state(engine)


def test_disabled_channels_do_not_get_implicitly_enabled(engine, prepared):
    client, store, draft = prepared
    store.update_notify(enabled=False)
    draft["settings_revision"] = client.get(BASE).json()["settings_revision"]
    before = state(engine)
    assert client.post(PREVIEW, headers=HEAD, json=draft).json()["detail"] == "publication_serverchan_required"
    draft["report_sessions"] = []
    assert client.post(PREVIEW, headers=HEAD, json=draft).json()["detail"] == "publication_channel_required"
    assert before == state(engine)


def test_old_monitor_and_backup_forms_cannot_overwrite_newer_settings(engine, prepared):
    client, store, draft = prepared
    monitor = "/api/v1/settings/monitor"
    backup = "/api/v1/settings/backup"
    old_monitor = client.get(monitor).json()
    old_backup = client.get(backup).json()
    token = client.post(PREVIEW, headers=HEAD, json=draft).json()["confirmation"]
    assert client.post(SAVE, headers=HEAD, json={**draft, "confirmation": token}).is_success
    assert client.put(monitor, headers=HEAD, json=old_monitor).status_code == 409
    assert store.snapshot().monitor.rules["intraday_missing"]
    store.update_backup(webdav_url="https://dav.example.invalid/target")
    assert client.put(backup, headers=HEAD, json=old_backup).status_code == 409
    assert store.snapshot().backup.webdav_url.rstrip("/").endswith("/target")


def test_disabling_check_trims_mixed_alert_without_modifying_subscriptions(engine, prepared):
    from test_serverchan_reports import enqueue_alert, worker
    client, store, draft = prepared
    original = store.snapshot().notify
    draft.update(monitor_sessions=[], alert_sessions=["post_market"], report_sessions=["post_market"])
    enqueue_alert(engine, worker(engine, store, lambda *_: None), "report_missing", "disk_space")
    before = state(engine)
    preview = client.post(PREVIEW, headers=HEAD, json=draft)
    assert preview.json()["trimmed"] == 1 and preview.json()["expired"] == 0
    assert "alert-disk_space" not in preview.text and state(engine) == before
    request = {**draft, "confirmation": preview.json()["confirmation"]}
    assert client.post(SAVE, headers=HEAD, json=request).is_success
    assert store.snapshot().notify == original
    report_item, alert = state(engine)[1]
    assert report_item.status == alert.status == "pending"
    assert "alert-disk_space" in alert.message and "alert-report_missing" not in alert.message
