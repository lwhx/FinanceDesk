from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import __version__
from backend.archive import publish
from backend.db import notification_batches as batches
from backend.main import create_app
from backend.monitoring import day_start, QUEUE_TTL
from backend.schemas import SH
from backend.security import password_hash
from test_archive import engine, ORIGIN, TOKEN, report
from test_reliable_reports import login
from test_serverchan_reports import KEY, settings, worker


def test_runtime_session_and_cache_policy(engine):
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.get("/api/v1/runtime").status_code == 401
        assert c.get("/healthz").json() == {"status": "ok"}
        login(c)
        response = c.get("/api/v1/runtime")
        assert response.json() == {"version": __version__}
        assert response.headers["cache-control"] == "no-store"


def test_quota_diagnostics_do_not_reserve_or_disclose(engine, settings):
    settings.update_notify(report_sessions=["post_market"], report_updates=True, daily_limit=1)
    m = worker(engine, settings, lambda *a: None)
    assert publish(engine, report(), ORIGIN)["success"]
    with engine.connect() as conn:
        created = conn.scalar(select(batches.c.created_at))
    now = datetime.fromtimestamp(created, SH)
    with engine.begin() as conn:
        m.enqueue(conn, "serverchan", "test", [], "private test", created)
    m.tick(now)
    public = m.status(now)
    assert public["report_sessions"] == ["post_market"] and public["report_updates"]
    assert KEY not in str(public) and "private test" not in str(public)
    entry = next(row for row in public["notifications"] if row["kind"] == "report")
    assert entry["status"] == "pending" and entry["attempts"] == 0
    assert entry["eligible_at"] == public["channels"]["serverchan"]["resets_at"] == day_start(now + timedelta(days=1))
    assert entry["expires_at"] == created + QUEUE_TTL
    assert m.status(now)["notifications"] == public["notifications"]


def test_admin_diagnostic_build_and_quarantine_counts(engine, monkeypatch, tmp_path):
    import json
    from sqlalchemy import insert
    from backend.db import legacy_tests

    sha = "a" * 40
    monkeypatch.setenv("FINANCEDESK_REVISION", sha)
    monkeypatch.setenv("FINANCEDESK_STATIC", str(tmp_path))
    (tmp_path / "index.html").write_text("<title>Fixture</title>")
    (tmp_path / "build-info.json").write_text(json.dumps({
        "version": __version__, "revision": sha, "extra": "not in response"}))
    with engine.begin() as conn:
        conn.execute(insert(legacy_tests), [{"trade_date": "2026-01-05", "version": i} for i in (1, 2)])
    app = create_app(engine=engine, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    url = "/api/v1/runtime?details=true"
    with TestClient(app) as c:
        assert c.get("/").headers["cache-control"] == "no-store"
        assert c.get(url).status_code == 401
        assert c.get(url, headers={"Authorization": "Bearer " + TOKEN}).status_code == 401
        login(c)
        response = c.get(url)
        assert response.headers["cache-control"] == "no-store"
        status = response.json()
        assert status["version"] == __version__ and status["revision"] == sha
        assert status["static"] == {"version": __version__, "revision": sha}
        assert status["pending_tests"] == {"days": 1, "versions": 2, "first": "2026-01-05"}
        assert not status["backup"]["enabled"] and status["backup"]["last_success"] is None
        assert "not in response" not in response.text
        monkeypatch.setenv("FINANCEDESK_REVISION", "invalid extra")
        (tmp_path / "build-info.json").write_text("invalid extra")
        data = c.get(url).json()
        assert data["static"] is None and data["revision"] is None


def test_only_verified_webdav_backup_resets_age(engine):
    from types import SimpleNamespace
    from sqlalchemy import insert
    from backend.db import backup_runs
    from backend.deployment import maintenance

    backup = SimpleNamespace(snapshot_runtime=lambda: (True, object(), SH))
    ctx = SimpleNamespace(backup_manager=backup, engine=engine)
    when = 1767500000
    with engine.begin() as conn:
        for status, finished in (("success", when), ("failed", when+20)):
            conn.execute(insert(backup_runs).values(backup_day="2026-01-05", trigger="manual",
                         status=status, started_at=finished-5, finished_at=finished))
    assert not maintenance(ctx, when + 7*86400 - 1)["backup"]["stale"]
    result = maintenance(ctx, when + 7*86400)["backup"]
    assert result["enabled"] and result["configured"]
    assert result["last_success"] == when and result["stale"] and result["age_days"] == 7
