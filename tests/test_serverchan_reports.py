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
