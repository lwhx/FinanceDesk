"""Cross-check the admin UI against legacy data in an isolated archive."""
from pathlib import Path

import pytest
from sqlalchemy import insert, select, update

from backend import local_drill
from backend.db import calendar, calendar_sources
from backend.webdav_backup import snapshot
from test_archive import DAY, engine
from test_oauth import HEAD, web
from test_mcp_portfolio import bearer, rpc

EVIDENCE = "/api/v1/market/calendar/evidence"
FIX = EVIDENCE + "?correct_invalid=true"
HISTORY = "/api/v1/market/calendar/corrections"
SOURCE = dict(provider="Exchange bulletin", tool="official", acquired_at=DAY+"T16:00:00+08:00", status="verified")
BATCH = dict(**SOURCE, sessions=[{"trade_date": DAY, "is_open": True}])


def test_placeholder_rejected_by_web_and_mcp(web, engine):
    day = "2026-01-02"
    args = dict(BATCH, provider=" 未知 ", tool="n/a", sessions=[dict(trade_date=day, is_open=False)])
    assert web.post("/api/v1/market/calendar/sync", headers=HEAD, json=args).status_code == 422
    assert web.post(EVIDENCE, headers=HEAD, json=dict(BATCH, tool="——")).status_code == 422
    grouped = dict(SOURCE, provider="unknown", calendar=dict(start_date=day, end_date=day,
                                                            open_dates=[day], coverage="complete"))
    assert web.post("/api/v1/market/sync", headers=HEAD, json=grouped).status_code == 422
    token = bearer(engine, "market.sync")
    result = rpc(web, token, "sync_trading_calendar", **args)
    assert not result.get("confirmation")
    with engine.connect() as conn:
        assert not conn.scalar(select(calendar.c.trade_date).where(calendar.c.trade_date == day))


def test_invalid_calendar_correction_requires_fresh_preview_and_leaves_audit(web, engine):
    with engine.begin() as conn:
        conn.execute(insert(calendar_sources).values(trade_date=DAY, provider="未知", tool="N/A",
                       acquired_at=SOURCE["acquired_at"], actor="web"))
    def post(**values):
        return web.post(FIX, headers=HEAD, json=dict(BATCH, **values))
    assert not web.post(EVIDENCE, headers=HEAD, json=BATCH).json()["confirmation"]
    assert not post(sessions=[dict(trade_date=DAY, is_open=False)]).json()["confirmation"]
    draft = post().json()
    assert draft["corrections"][0]["tool"] == "N/A"
    assert not web.get(HISTORY).json()["entries"]
    with engine.begin() as conn:
        conn.execute(update(calendar_sources).values(tool="待核实"))
    assert post(confirmation=draft["confirmation"], dry_run=False).status_code == 409
    key = post().json()["confirmation"]
    assert post(confirmation=key, provider="another", dry_run=False).status_code == 409
    assert post(confirmation=key, dry_run=False).status_code == 200
    assert post(confirmation=key, dry_run=False).status_code == 409
    assert not post().json()["confirmation"]
    entry, = web.get(HISTORY).json()["entries"]
    assert entry["before"][0]["tool"] == "待核实" and entry["after"]["tool"] == "official"
    with engine.connect() as conn:
        assert conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == DAY)) == 1
    web.cookies.clear()
    assert web.get(HISTORY).status_code == 401


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_readiness_rejects_new_sidecar_after_verified_drill(web, engine, tmp_path, monkeypatch, suffix):
    path = tmp_path / "snapshots"
    path.mkdir()
    monkeypatch.setattr(local_drill, "ROOT", path)
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        c.exec_driver_sql("INSERT INTO alembic_version VALUES ('0018_oauth_access_scope')")
    snap = path / "copy.db"
    snapshot(Path(engine.url.database), snap)
    check = "/api/v1/backups/local-drill"
    assert web.post(check, headers=HEAD).json()["verified"]
    snap.with_name(snap.name + suffix).touch()
    state = web.get("/api/v1/backups/readiness").json()
    assert state["local_history"][0]["verified"] and state["local"]["blocked"] == "snapshot_in_use"
    assert "snapshot" not in state["local"]
    assert web.post(check, headers=HEAD).json()["detail"] == "snapshot_in_use"
