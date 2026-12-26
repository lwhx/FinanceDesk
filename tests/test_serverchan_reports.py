"""Exercise the notification worker and both report gateways without external traffic."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.archive import publish
from backend.crypto import ConfigCrypto, generate_master_key
from backend.db import notification_batches as batches, notification_attempts as attempts, versions
from backend.main import create_app
from backend.monitoring import Monitor
from backend.notifications import NotificationError, destinations_from_values, post_json, send_notification
from backend.report_spaces import SESSIONS
from backend.schemas import SH
from backend.security import password_hash
from backend.settings import SettingsError, SettingsStore, validate_serverchan_key
from test_archive import DAY, HEAD, ORIGIN, TOKEN, engine, report
from test_market_sessions import sample
from test_mcp_portfolio import bearer, rpc
from test_reliable_reports import login

KEY = "SCT" + "a" * 30
MAX_KEY = "scx-123-" + "Z3" * 12
URL = "/api/v1/settings/notifications"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbid(*_args, **_kwargs):
        raise AssertionError("unexpected outbound call")
    monkeypatch.setattr("http.client.HTTPSConnection.connect", forbid)


@pytest.fixture
def settings(engine):
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()), default_origin=ORIGIN)
    store.update_monitor(enabled=False)
    store.update_notify(enabled=True, serverchan_sendkey=KEY, daily_limit=20)
    return store


def worker(engine, settings, sender):
    return Monitor(engine, SimpleNamespace(enabled=False, config=None), sender=sender, settings_store=settings)


def notifications(engine):
    with engine.connect() as c:
        return [dict(row) for row in c.execute(select(batches).order_by(batches.c.id)).mappings()]


def test_no_implicit_subscriptions_or_replay(engine, settings):
    assert settings.get_notify_public()["report_sessions"] == []
    assert publish(engine, report(), ORIGIN)["status"] == "created"
    settings.update_notify(report_sessions=["post_market"])
    assert publish(engine, report(), ORIGIN)["status"] == "duplicate"
    assert publish(engine, sample("intraday"), ORIGIN)["success"]
    assert publish(engine, sample("post_market", test=True), ORIGIN)["success"]
    assert publish(engine, sample("post_market", base=1), ORIGIN, dry_run=True)["status"] == "preview"
    assert publish(engine, sample("post_market", base=1), ORIGIN)["status"] == "updated"
    assert publish(engine, sample("post_market", price=14), ORIGIN)["status"] == "conflict"
    assert notifications(engine) == []


def test_three_sessions_concurrent_immutable_versions_and_redaction(engine, settings):
    settings.update_notify(report_sessions=list(SESSIONS), report_updates=True,
                           telegram_bot_token="123456:"+"x"*25, telegram_chat_id="123")
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda name: publish(engine, sample(name), ORIGIN, source="mcp"), SESSIONS*3))
    assert sum(x["status"] == "created" for x in outcomes) == 3
    assert publish(engine, sample("post_market", base=1, price=12), ORIGIN)["status"] == "updated"
    assert len(notifications(engine)) == 4
    sent = []
    m = worker(engine, settings, lambda dest, title, msg: sent.append((dest.channel, title, msg)))
    for _ in range(5):
        m.tick()
    assert len(sent) == 4
    assert all(ch == "serverchan" and "已核实" in body and "板块 · 涨 1" in body for ch, _, body in sent)
    assert all("private" not in body and "000001" not in body and "test fixture" not in body for _, _, body in sent)
    for session in SESSIONS:
        assert sum(f"/?date={DAY}&report_type={session}&version=1&view=review" in r[2] for r in sent) == 1
    assert "V2 已更新" in sent[-1][1] and "version=2" in sent[-1][2]
    rows = m.status()["notifications"]
    assert all(r["status"] == "accepted" and r["kind"] == "report" for r in rows)
    assert rows[0]["report_type"] == "post_market" and rows[0]["version"] == 2
    assert ORIGIN not in json.dumps(rows) and KEY not in json.dumps(m.status())
    assert not any("message" in r or "reference" in r for r in rows)


@pytest.mark.parametrize("text,expected", [
    ("大盘回升 0.56%，关注成交变化", True), ("[外部](https://site.invalid)", False), ("SCTprivate", False),
])
def test_excerpt_only_when_opted_in_and_safe(engine, settings, text, expected):
    settings.update_notify(report_sessions=["post_market"], report_excerpt=True)
    publish(engine, report(market_summary={"conclusion": text}), ORIGIN)
    sent = []
    worker(engine, settings, lambda d, t, msg: sent.append(msg)).tick()
    assert (text in sent[0]) == expected
    assert text not in notifications(engine)[0]["message"]


def test_unsubscribe_rotate_and_update_while_in_flight(engine, settings):
    settings.update_notify(report_sessions=list(SESSIONS), report_updates=True)
    for session in SESSIONS:
        publish(engine, sample(session), ORIGIN)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    settings.update_notify(report_sessions=["pre_market", "post_market"], report_updates=False)
    assert [b["status"] for b in notifications(engine)] == ["pending", "expired", "pending", "expired"]
    def change_destination(*_):
        settings.update_notify(serverchan_sendkey=MAX_KEY)
        raise NotificationError("provider_transport_error", True)
    m = worker(engine, settings, change_destination)
    m.tick()
    m.tick()
    assert all(row["status"] == "expired" and row["last_error"] == "settings_changed"
               for row in notifications(engine))
    with engine.connect() as c:
        assert list(c.scalars(select(attempts.c.status))) == ["unknown"]


def test_report_retry_after_restart_cancel_excerpt_and_quota(engine, settings):
    settings.update_notify(report_sessions=["post_market"], report_excerpt=True, daily_limit=1)
    publish(engine, report(), ORIGIN)
    now = datetime.now(SH).replace(microsecond=0)
    def rate_limit(*_):
        raise NotificationError("provider_http_429", True, 1800)
    worker(engine, settings, rate_limit).tick(now)
    [row] = notifications(engine)
    assert row["status"] == "pending" and row["next_attempt"] == int(now.timestamp()) + 1800
    settings.update_notify(report_excerpt=False, events=[], daily_limit=2)
    sent = []
    m = worker(engine, settings, lambda d,t,msg: sent.append(msg))
    m.tick(now + timedelta(minutes=20))
    assert sent == []
    m.tick(now + timedelta(minutes=30))
    assert len(sent) == 1 and "test fixture" not in sent[0]
    assert notifications(engine)[0]["attempts"] == 2


def test_publication_and_notification_commit_together(engine, settings, monkeypatch):
    settings.update_notify(report_sessions=["post_market"])
    from backend import archive
    original = archive.queue_report
    def abort(*args):
        original(*args)
        raise RuntimeError("rollback")
    monkeypatch.setattr(archive, "queue_report", abort)
    with pytest.raises(RuntimeError, match="rollback"):
        publish(engine, report(), ORIGIN)
    with engine.connect() as c:
        assert not c.scalar(select(versions.c.version))
    assert not notifications(engine)


@pytest.mark.parametrize("key,host", [(KEY, "sctapi.ftqq.com"), ("sctp77t"+"a"*15, "77.push.ft07.com"),
                                     (MAX_KEY, "123.max.ft07.com")])
def test_native_protocols_without_secret_echo(key,host):
    assert validate_serverchan_key(key) == key
    dest = destinations_from_values(True, key)[0]["serverchan"]
    assert key not in repr(dest)
    def accept(domain, path, body, kind):
        assert domain == host
        if key == MAX_KEY:
            assert path == "/v1/send" and kind == "application/json"
            assert json.loads(body) == dict(key=key,title="标题",desp="内容 & 正文")
            return {"pushid":"124", "message_id":"124"}
        assert path.endswith("/"+key+".send") and kind == "application/x-www-form-urlencoded"
        assert parse_qs(body.decode()) == dict(title=["标题"],desp=["内容 & 正文"])
        return {"code":0}
    send_notification(dest,"标题","内容 & 正文",post=accept)
    with pytest.raises(NotificationError, match="provider_invalid_response"):
        send_notification(dest,"t","m",post=lambda *_: {"message":key})


def test_diagnostics_and_key_validation():
    dest = destinations_from_values(True, KEY)[0]["serverchan"]
    with pytest.raises(NotificationError, match="provider_rejected_quota_123") as err:
        send_notification(dest,"t","m",post=lambda *_: {"code":123,"message":"额度已用完 "+KEY})
    assert KEY not in str(err.value)
    for key in ("scx-12-short",MAX_KEY+"/other","scx-foo-"+"Z"*24):
        with pytest.raises(SettingsError):
            validate_serverchan_key(key)


def test_http_throttle_does_not_log_response_or_shorten_retry(monkeypatch):
    class Response:
        status = 429
        def getheader(self, key):
            return "3600"
    conn = SimpleNamespace(request=lambda *a,**kw:None, getresponse=Response, close=lambda:None)
    monkeypatch.setattr("http.client.HTTPSConnection", lambda *a,**kw:conn)
    with pytest.raises(NotificationError) as error:
        post_json("example.invalid","/"+KEY,b"", "application/json")
    assert error.value.retryable and error.value.code == "provider_http_429"
    assert error.value.retry_after == 3600 and KEY not in str(error.value)


@pytest.mark.parametrize("entry", ["mcp", "manual", "bridge", "test"])
def test_live_worker_wakes_without_incident_monitor(engine, entry):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"),internal_token=TOKEN)
    monitor = app.state.ctx.monitor
    sent, done = [], Event()
    def mock(dest, title, message):
        sent.append((dest.channel,title,message))
        done.set()
    monitor.sender = mock
    with TestClient(app) as c:
        assert c.get(URL).status_code == 401
        login(c)
        assert c.put(URL, json={"enabled":True}).status_code == 403
        assert c.put(URL, headers=HEAD, json={"report_sessions":["bad"]}).status_code == 422
        assert c.put("/api/v1/settings/monitor", headers=HEAD, json={"enabled":False}).is_success
        prefs = c.put(URL, headers=HEAD,json=dict(enabled=True,serverchan_sendkey=KEY,events=[],
                      report_sessions=["post_market"])).json()
        assert prefs["report_sessions"] == ["post_market"] and KEY not in str(prefs)
        body = report().model_dump(mode="json")
        if entry == "mcp":
            token = bearer(engine,"reports.write")
            assert rpc(c, token, "publish_daily_report", report=body)["status"] == "created"
        elif entry == "manual":
            assert c.post("/api/v1/reports/import", headers=HEAD, json=body).json()["status"] == "created"
        elif entry == "bridge":
            assert c.post("/internal/v1/reports/publish", headers={"Authorization":"Bearer "+TOKEN},
                          json=body).json()["status"] == "created"
        else:
            path = "/api/v1/monitor/test/serverchan"
            assert c.post(path,headers=HEAD,json={}).json()["status"] == "queued"
            assert c.post(path,headers=HEAD,json={}).json()["detail"] == "notification_test_busy"
        assert done.wait(4)
        assert len(sent)==1 and sent[0][0]=="serverchan"
        if entry == "test":
            assert "测试通知" in sent[0][1]
        else:
            assert "登录查看报告详情" in sent[0][2] and "V1" in sent[0][1]
        data = c.get("/api/v1/monitor").json()
        assert data["worker_running"] and not data["enabled"]
        assert data["channels"]["serverchan"]["attempts_today"] == 1


def test_broken_monitor_skips_old_alert_but_delivers_report(engine, settings, monkeypatch):
    settings.update_notify(report_sessions=["post_market"])
    settings.update_monitor(enabled=True)
    sent = []
    m = worker(engine, settings, lambda d,t,msg: sent.append(t))
    with engine.begin() as conn:
        m.enqueue(conn, "serverchan", "alert", [1], "stale alert", int(datetime.now(SH).timestamp()))
    publish(engine, report(), ORIGIN)
    def broken(_):
        raise RuntimeError("unrelated monitoring failure")
    monkeypatch.setattr(m, "refresh_incidents", broken)
    m.tick()
    assert m.status()["last_error"] == "monitor_check_failed"
    assert len(sent) == 1 and "V1" in sent[0]
    assert [r["status"] for r in notifications(engine)] == ["pending", "accepted"]


def test_no_queue_for_disabled_or_missing_channel(engine, settings):
    settings.update_notify(enabled=False,report_sessions=list(SESSIONS))
    publish(engine, sample("pre_market"), ORIGIN)
    settings.update_notify(enabled=True, clear_serverchan=True)
    publish(engine, sample("intraday"), ORIGIN)
    assert notifications(engine) == []


def test_channel_quota_shared_by_reports_and_tests(engine, settings):
    settings.update_notify(report_sessions=list(SESSIONS),daily_limit=1)
    sent = []
    m = worker(engine, settings, lambda d,t,msg: sent.append(t))
    now = datetime.now(SH).replace(microsecond=0)
    with engine.begin() as conn:
        m.enqueue(conn,"serverchan","test",[],"test",int(now.timestamp()))
    publish(engine, report(), ORIGIN)
    m.tick(now)
    m.tick(now+timedelta(seconds=1))
    assert len(sent) == 1 and "测试通知" in sent[0]
    assert [row["status"] for row in notifications(engine)] == ["accepted","pending"]


def test_notify_two_tabs_cannot_overwrite_subscriptions_or_expire_queue(engine, settings):
    initial = settings.get_notify_public()
    second = SettingsStore(engine, settings.crypto, default_origin=ORIGIN)
    first = settings.update_notify(revision=initial["revision"], report_sessions=["post_market"])
    assert first["revision"] != initial["revision"]
    assert publish(engine, report(), ORIGIN)["success"]
    for preview in (True, False):
        with pytest.raises(SettingsError, match="notification_settings_changed") as exc:
            second.update_notify(revision=initial["revision"], report_sessions=[], daily_limit=6, preview=preview)
        assert exc.value.status == 409
    assert second.get_notify_public() == first
    # A legacy partial update with a stale in-memory cache still starts with persisted settings.
    legacy = second.update_notify(daily_limit=6)
    assert legacy["report_sessions"] == ["post_market"] and legacy["daily_limit"] == 6
    assert settings.get_notify_public() == legacy
    assert notifications(engine)[0]["status"] == "pending"


def test_concurrent_settings_saves_use_one_revision_once(engine, settings):
    revision = settings.get_notify_public()["revision"]

    def write(limit):
        try:
            return settings.update_notify(revision=revision, daily_limit=limit)["daily_limit"]
        except SettingsError as exc:
            assert exc.status == 409 and exc.code == "notification_settings_changed"
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(write, [11, 12]))
    assert values.count(None) == 1
    assert settings.get_notify_public()["daily_limit"] in values


def test_notify_queue_preview_is_read_only_and_validated_on_commit(engine, settings):
    from sqlalchemy import update
    current = settings.update_notify(report_sessions=list(SESSIONS), report_updates=True)
    for name in SESSIONS:
        publish(engine, sample(name), ORIGIN)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    before = notifications(engine)
    change = dict(report_sessions=["pre_market", "post_market"], report_updates=False, revision=current["revision"])
    preview = settings.update_notify(preview=True, **change)
    assert preview["affected"] == preview["reports"] == 2 and preview["sending"] == 0
    assert "message" not in preview and KEY not in str(preview)
    assert before == notifications(engine)
    assert current == settings.get_notify_public()
    # Even with the same batch count, delivery may have started during confirmation.
    with engine.begin() as conn:
        conn.execute(update(batches).where(batches.c.id == before[1]["id"]).values(status="sending"))
    with pytest.raises(SettingsError, match="notification_queue_changed") as exc:
        settings.update_notify(impact_revision=preview["impact_revision"], **change)
    assert exc.value.status == 409
    assert settings.get_notify_public() == current
    assert [b["status"] for b in notifications(engine)] == ["pending", "sending", "pending", "pending"]
    fresh = settings.update_notify(preview=True, **change)
    assert fresh["sending"] == 1
    settings.update_notify(impact_revision=fresh["impact_revision"], **change)
    assert [b["status"] for b in notifications(engine)] == ["pending", "expired", "pending", "expired"]


def test_notification_preview_requires_admin_and_protects_secrets(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as c:
        endpoint = URL + "/preview"
        assert c.post(endpoint, headers=HEAD, json={}).status_code == 401
        login(c)
        assert c.post(endpoint, json={}).status_code == 403
        initial = c.get(URL).json()
        change = {"serverchan_sendkey": KEY, "revision": initial["revision"], "report_sessions": ["post_market"]}
        preview = c.post(endpoint, json=change, headers=HEAD)
        assert preview.is_success and KEY not in preview.text and preview.json()["affected"] == 0
        assert c.get(URL).json() == initial
        put = c.put(URL, headers=HEAD, json={**change, "impact_revision": preview.json()["impact_revision"]})
        assert put.is_success and KEY not in put.text
        assert c.get("/api/v1/monitor").json()["notify_revision"] == put.json()["revision"]
        assert c.post(endpoint, json=change, headers=HEAD).status_code == 409
        stale = c.put(URL, json=change, headers=HEAD)
        assert stale.status_code == 409 and stale.json()["detail"] == "notification_settings_changed"
        assert KEY not in stale.text


def enqueue_alert(engine, monitor, *kinds):
    from backend.db import monitor_incidents
    ts = int(datetime.now(SH).timestamp())
    with engine.begin() as conn:
        ids = [conn.execute(monitor_incidents.insert().values(
            incident_key=kind, kind=kind, subject="demo", message="alert-" + kind,
            state="active", first_seen=ts, last_seen=ts)).inserted_primary_key[0] for kind in kinds]
        monitor.enqueue(conn, "serverchan", "alert", ids, "old body", ts)
    return ids


def test_adding_or_reordering_events_preserves_alerts(engine, settings):
    settings.update_notify(events=["report_missing"])
    m = worker(engine, settings, lambda *_: None)
    enqueue_alert(engine, m, "report_missing")
    before = notifications(engine)
    for events in (["report_missing", "disk_space"], ["disk_space", "report_missing"], ["report_missing"]):
        proposal = settings.update_notify(preview=True, events=events)
        assert proposal["affected"] == proposal["trimmed"] == 0
        settings.update_notify(events=events, impact_revision=proposal["impact_revision"])
        assert before == notifications(engine)


def test_removed_alerts_trim_batches_and_bind_preview_to_survivors(engine, settings):
    m = worker(engine, settings, lambda *_: None)
    ids = enqueue_alert(engine, m, "report_missing", "disk_space")
    before = notifications(engine)
    preview = settings.update_notify(preview=True, events=["report_missing"])
    assert preview["trimmed"] == 1 and not preview["affected"]
    assert notifications(engine) == before and "alert-" not in str(preview)
    with pytest.raises(SettingsError, match="notification_queue_changed"):
        settings.update_notify(events=["disk_space"], impact_revision=preview["impact_revision"])
    settings.update_notify(events=["report_missing"], impact_revision=preview["impact_revision"])
    [after] = notifications(engine)
    assert json.loads(after["incident_ids"]) == ids[:1]
    assert "alert-report_missing" in after["message"] and "disk_space" not in after["message"]
    for key in ("status", "created_at", "id", "attempts", "next_attempt"):
        assert after[key] == before[0][key]
    drop = settings.update_notify(preview=True, events=[])
    assert drop["affected"] == 1 and drop["trimmed"] == 0
    settings.update_notify(events=[], impact_revision=drop["impact_revision"])
    assert notifications(engine)[0]["status"] == "expired"


def test_sending_alert_trims_only_unsubscribed_incident_before_request(engine, settings, monkeypatch):
    settings.update_monitor(enabled=True)
    sent = []
    m = worker(engine, settings, lambda _, __, text: sent.append(text))
    enqueue_alert(engine, m, "report_missing", "disk_space")
    reserve = m.reserve

    def change(*args):
        reservation = reserve(*args)
        preview = settings.update_notify(events=["disk_space"], preview=True)
        assert preview["sending"] == preview["trimmed"] == 1 and not preview["affected"]
        settings.update_notify(events=["disk_space"], impact_revision=preview["impact_revision"])
        return reservation

    monkeypatch.setattr(m, "reserve", change)
    m.deliver("serverchan", datetime.now(SH))
    assert len(sent) == 1 and "disk_space" in sent[0] and "report_missing" not in sent[0]
    assert notifications(engine)[0]["status"] == "accepted"


def test_adding_report_session_during_render_does_not_cancel_original(engine, settings, monkeypatch):
    from backend import monitoring
    settings.update_notify(report_sessions=["post_market"])
    sent = []
    m = worker(engine, settings, lambda *args: sent.append(args))
    publish(engine, report(), ORIGIN)
    original = monitoring.render_report

    def subscribe(*args):
        rendered = original(*args)
        settings.update_notify(report_sessions=list(SESSIONS))
        return rendered

    monkeypatch.setattr(monitoring, "render_report", subscribe)
    m.tick()
    assert len(sent) == 1 and notifications(engine)[0]["status"] == "accepted"


def test_latest_diagnostics_separate_historical_result_from_current_subscriptions(engine, settings):
    m = worker(engine, settings, lambda *_: None)
    publish(engine, report(), ORIGIN)
    settings.update_notify(report_sessions=list(SESSIONS))
    publish(engine, sample("pre_market"), ORIGIN)
    m.tick()
    ts = int(datetime.now(SH).timestamp())
    with engine.begin() as conn:
        for _ in range(51):
            m.enqueue(conn, "telegram", "test", [], "never expose", ts)
    status = m.status()
    assert len(status["notifications"]) == 50 and all(n["kind"] == "test" for n in status["notifications"])
    diagnostics = status["report_diagnostics"]
    assert diagnostics["intraday"] is None
    assert diagnostics["post_market"]["status"] == "unsubscribed"
    assert diagnostics["pre_market"]["status"] == "accepted"
    assert diagnostics["pre_market"]["trade_date"] == DAY
    assert "never expose" not in str(status) and KEY not in str(status)


def test_delayed_retry_does_not_follow_accepted_revision(engine, settings):
    settings.update_notify(report_sessions=list(SESSIONS), report_updates=True)
    sent = []

    def sender(_dest, title, _message):
        sent.append(title)
        if len(sent) == 1:
            raise NotificationError("provider_http_429", True, 900)

    publish(engine, sample("post_market"), ORIGIN)
    now = datetime.now(SH) + timedelta(seconds=1)
    m = worker(engine, settings, sender)
    m.tick(now)
    assert notifications(engine)[0]["status"] == "pending"
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    publish(engine, sample("intraday"), ORIGIN)
    m.tick(now + timedelta(minutes=1))
    assert "V2" in sent[-1]
    worker(engine, settings, sender).tick(now + timedelta(seconds=901))
    assert len(sent) == 3 and "开盘" in sent[-1]
    stale, revised, other = notifications(engine)
    assert stale["status"] == "expired" and stale["last_error"] == "report_superseded"
    assert stale["attempts"] == 1 and stale["finished_at"] is not None
    assert revised["status"] == other["status"] == "accepted"
    diag = m.status()["report_diagnostics"]
    assert diag["post_market"]["superseded_count"] == 1 and diag["intraday"]["superseded_count"] == 0
    with engine.connect() as c:
        assert list(c.scalars(select(attempts.c.status).order_by(attempts.c.id))) == ["failed", "accepted", "accepted"]


def test_in_flight_slot_blocks_only_competing_versions(engine, settings):
    settings.update_notify(report_sessions=list(SESSIONS), report_updates=True)
    publish(engine, sample("post_market"), ORIGIN)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    publish(engine, sample("intraday"), ORIGIN)
    now = datetime.now(SH) + timedelta(seconds=1)
    m = worker(engine, settings, lambda *_: None)
    first, revised, other = notifications(engine)
    assert m.reserve("serverchan", now)[0]["id"] == first["id"]
    assert m.reserve("serverchan", now)[0]["id"] == other["id"]
    assert m.reserve("serverchan", now) is None
    assert notifications(engine)[1]["attempts"] == revised["attempts"] == 0


def test_failed_revision_does_not_suppress_a_delayed_first_edition(engine, settings):
    settings.update_notify(report_sessions=["post_market"], report_updates=True)
    sent = []

    def sender(_dest, title, _message):
        sent.append(title)
        if len(sent) == 1:
            raise NotificationError("provider_http_429", True)
        if len(sent) == 2:
            raise NotificationError("provider_http_403", False)

    publish(engine, sample("post_market"), ORIGIN)
    now = datetime.now(SH) + timedelta(seconds=1)
    m = worker(engine, settings, sender)
    m.tick(now)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    m.tick(now + timedelta(minutes=1))
    m.tick(now + timedelta(minutes=16))
    assert "V1" in sent[-1] and len(sent) == 3
    assert [b["status"] for b in notifications(engine)] == ["accepted", "failed"]


def test_upgrade_retires_stale_queued_report_before_quota_check_without_touching_alerts(engine, settings):
    settings.update_notify(report_sessions=["post_market"], report_updates=True, daily_limit=1)
    publish(engine, sample("post_market"), ORIGIN)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    old, revised = notifications(engine)
    now = datetime.now(SH) + timedelta(seconds=1)
    ts = int(now.timestamp())
    m = worker(engine, settings, lambda *_: pytest.fail("no remaining quota"))
    with engine.begin() as conn:
        conn.execute(batches.update().where(batches.c.id == revised["id"]).values(
            status="accepted", attempts=1, finished_at=ts))
        conn.execute(attempts.insert().values(batch_id=revised["id"], channel="serverchan",
                     attempted_at=ts, status="accepted"))
        m.enqueue(conn, "serverchan", "alert", [1], "incident", ts)
        m.enqueue(conn, "serverchan", "test", [], "test", ts)
    assert m.reserve("serverchan", now) is None
    after = notifications(engine)
    assert [r["status"] for r in after] == ["expired", "accepted", "pending", "pending"]
    assert after[0]["attempts"] == old["attempts"] == 0
    assert after[0]["last_error"] == "report_superseded"


def test_due_old_retry_waits_during_revision_send_then_expires(engine, settings):
    settings.update_notify(report_sessions=["post_market"], report_updates=True)
    started, release = Event(), Event()
    calls = []

    def send(_dest, title, _message):
        calls.append(title)
        if len(calls) == 1:
            raise NotificationError("provider_http_429", True)
        started.set()
        assert release.wait(5)

    m = worker(engine, settings, send)
    publish(engine, sample("post_market"), ORIGIN)
    now = datetime.now(SH) + timedelta(seconds=1)
    m.tick(now)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(m.tick, now + timedelta(minutes=1))
        try:
            assert started.wait(5)
            assert m.reserve("serverchan", now + timedelta(minutes=16)) is None
            assert [b["status"] for b in notifications(engine)] == ["pending", "sending"]
        finally:
            release.set()
        job.result(timeout=5)
    assert [b["status"] for b in notifications(engine)] == ["expired", "accepted"]
    assert len(calls) == 2


@pytest.mark.parametrize("accepted", [True, False])
def test_revision_reply_after_opt_out_preserves_actual_acceptance(engine, settings, accepted):
    settings.update_notify(report_sessions=["post_market"], report_updates=True)
    sent = []

    def sender(_dest, title, _message):
        sent.append(title)
        if len(sent) == 1:
            raise NotificationError("provider_http_429", True, 900)
        if len(sent) == 2:
            settings.update_notify(report_updates=False)
            if not accepted:
                raise NotificationError("provider_transport_error", True)

    publish(engine, sample("post_market"), ORIGIN)
    now = datetime.now(SH) + timedelta(seconds=1)
    m = worker(engine, settings, sender)
    m.tick(now)
    publish(engine, sample("post_market", base=1, price=12), ORIGIN)
    m.tick(now + timedelta(minutes=1))
    assert "V2" in sent[-1] and not settings.snapshot().notify.report_updates
    worker(engine, settings, sender).tick(now + timedelta(minutes=16))
    first, revision = notifications(engine)
    with engine.connect() as conn:
        log = list(conn.execute(select(attempts.c.status, attempts.c.error_code).order_by(attempts.c.id)))
    assert log[0] == ("failed", "provider_http_429")
    if accepted:
        assert len(sent) == 2 and log[1] == ("accepted", None)
        assert first["status"] == "expired" and first["last_error"] == "report_superseded"
        assert revision["status"] == "accepted" and revision["last_error"] is None
        assert m.status()["report_diagnostics"]["post_market"]["superseded_count"] == 1
    else:
        assert len(sent) == 3 and "V1" in sent[-1] and first["status"] == "accepted"
        assert log[1] == ("unknown", "settings_changed")
        assert revision["status"] == "expired" and revision["last_error"] == "settings_changed"
