from sqlalchemy import select

from backend.db import market_daily, versions
from test_archive import DAY, engine
from test_market_data import META, quote
from test_oauth import HEAD, web

PATH = "/api/v1/market/tasks"
SYMBOLS = [{"market":"SZ", "code":"000001"}, {"market":"SH", "code":"588710"}]
SCOPE = {"symbols":SYMBOLS, "start_date":DAY, "end_date":DAY}


def test_task_progress_after_independent_import_and_reopening(web, engine):
    assert web.post(PATH, json=SCOPE).status_code == 403
    def create(**kw):
        return web.post(PATH,json={**SCOPE,**kw},headers=HEAD)
    assert create().json() == {"id":1,"existing":False}
    assert create(symbols=SYMBOLS[::-1]).json() == {"id":1,"existing":True}
    assert create(symbols=SYMBOLS*2).status_code == 422
    assert create(end_date="2027-01-07").status_code == 422
    url = PATH+"/1"
    initial = web.get(url).json()
    assert initial["total"] == initial["quotes_needed"] == 2 and initial["complete"] == 0
    assert len(web.get(PATH).json()["items"]) == 1
    with engine.connect() as conn:
        assert not conn.execute(select(market_daily)).first() and not conn.execute(select(versions)).first()
    for i,symbol in enumerate(SYMBOLS, 1):
        q = quote(**symbol, open="11", high="13", low="10")
        assert web.post("/api/v1/market/sync",json={**META,"prices":[q],"dry_run":False},headers=HEAD).is_success
        assert web.get(url).json()["complete"] == i
    assert web.get(url).json()["next_step"] == "complete"
    assert web.put(url, json={"archived":True}).status_code == 403
    assert web.put(url, headers=HEAD,json={"archived":True}).is_success
    assert web.get(PATH).json()["items"] == []
    assert web.get(PATH+"?archived=true").json()["items"][0]["id"] == 1
    assert web.put(url, headers=HEAD,json={"archived":False}).is_success
    assert not web.get(url).json()["archived"]
    web.cookies.clear()
    assert web.get(PATH).status_code == web.get(url).status_code == 401


def test_missing_calendar_and_no_sessions_never_count_as_complete(web):
    day = "2026-01-04"
    url = PATH+"/1"
    assert web.get(url).status_code == 404
    assert web.post(PATH, json={**SCOPE,"start_date":day,"end_date":day},headers=HEAD).is_success
    assert web.get(url).json()["next_step"] == "sync_trading_calendar"
    assert web.post("/api/v1/calendar", headers=HEAD, json=[dict(trade_date=day,is_open=False)]).is_success
    assert web.get(url).json()["next_step"] == "no_sessions"


def test_upgrade_keeps_verified_backup_and_task_survives_restart(tmp_path):
    import sqlite3
    from backend.db import make_engine
    from backend.market_batches import BackfillPlan
    from backend.market_tasks import save_scope, progress
    from backend.webdav_backup import check_database
    from test_unified_migration import _run_alembic

    path = tmp_path / "115.db"
    _run_alembic(path, "0016_market_provenance")
    with sqlite3.connect(path) as conn:
        conn.execute("insert into trading_calendar values (?, 1)", (DAY,))
    _run_alembic(path, "head")
    backup, = list(tmp_path.glob("115.db.pre-0017-*.bak"))
    with sqlite3.connect(backup) as conn:
        assert check_database(conn) == "0016_market_provenance"
        assert conn.execute("select trade_date from trading_calendar").fetchone() == (DAY,)
    db = make_engine(path)
    with db.begin() as conn:
        save_scope(conn, BackfillPlan.model_validate(SCOPE))
    db.dispose()
    _run_alembic(path, "head")
    assert list(tmp_path.glob("115.db.pre-0017-*.bak")) == [backup]
    with sqlite3.connect(path) as conn:
        assert check_database(conn) == "0018_oauth_access_scope"
    db = make_engine(path)
    with db.connect() as conn:
        assert progress(conn, 1)["total"] == 2
    db.dispose()


def test_pending_close_cannot_report_success_before_market_close(web, monkeypatch):
    from datetime import datetime
    from backend import market_tasks
    from backend.schemas import SH

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 5, 14, 59, 59, tzinfo=SH)
    monkeypatch.setattr(market_tasks, "datetime", Clock)
    assert web.post(PATH, json=SCOPE, headers=HEAD).is_success
    data = web.get(PATH+"/1").json()
    assert data["total"] == 0 and data["waiting"] and data["next_step"] == "await_close"
    assert web.get(PATH+"/9223372036854775808").status_code == 422
    assert web.get(PATH+"/0").status_code == 422
    summary = web.get("/api/v1/runtime?details=true").json()["acceptance"]
    assert summary["open_tasks"] == 1 and not summary["schema_current"]
    assert "000001" not in str(summary)
