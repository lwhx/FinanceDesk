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
