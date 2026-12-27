"""Compatibility and side-effect boundaries for the 1.1.15 operator workflows."""
from datetime import timedelta
import os
from pathlib import Path

from sqlalchemy import insert, select

from backend import local_drill
from backend.archive import publish
from backend.db import monitor_incidents, reports
from backend.mcp_scoped import publish_receipt
from backend.publication_center import publications
from backend.quality_targets import Targets
from backend.settings import SettingsSnapshot
from backend.webdav_backup import snapshot
from test_archive import DAY, ORIGIN, engine, report
from test_monitoring import NOW, build, db
from test_oauth import HEAD, web
from test_report_repairs import counts

DRILL = "/api/v1/backups/local-drill"


def test_local_drill_pins_original_and_cleans_up(engine, web, monkeypatch, tmp_path):
    root = tmp_path / "backup"
    root.mkdir()
    monkeypatch.setattr(local_drill, "ROOT", root)
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        c.exec_driver_sql("INSERT INTO alembic_version VALUES ('0018_oauth_access_scope')")
    publish(engine, report(), ORIGIN)
    file = root / "private.sqlite3"
    snapshot(Path(engine.url.database), file)
    original = file.read_bytes()
    before = counts(engine)
    assert web.post(DRILL).status_code == 403
    result = web.post(DRILL, headers=HEAD)
    assert result.status_code == 200, result.text
    assert result.json()["verified"] and result.json()["versions"] == 1
    assert "private" not in result.text and file.read_bytes() == original
    assert list(root.iterdir()) == [file] and counts(engine) == before
    readiness = web.get("/api/v1/backups/readiness").json()
    entry, = readiness["local_history"]
    assert entry["verified"] and entry["snapshot"] == readiness["local"]["snapshot"]
    file.touch()
    changed = web.get("/api/v1/backups/readiness").json()
    assert changed["local"]["snapshot"] != entry["snapshot"]
    assert changed["local_history"] == [entry]
    web.cookies.clear()
    assert web.post(DRILL, headers=HEAD).status_code == 401


def test_drill_skips_live_and_rejects_incomplete_files(engine, web, monkeypatch, tmp_path):
    root = tmp_path / "copies"
    root.mkdir()
    monkeypatch.setattr(local_drill, "ROOT", root)
    os.link(engine.url.database, root / "active.db")
    (root / "link.db").symlink_to(engine.url.database)
    assert web.post(DRILL, headers=HEAD).json()["detail"] == "snapshot_missing"
    (root / "private.db").write_bytes(b"not a database")
    wal = root / "private.db-wal"
    wal.touch()
    assert web.post(DRILL, headers=HEAD).json()["detail"] == "snapshot_in_use"
    history = web.get("/api/v1/backups/readiness").json()["local_history"]
    assert [e["code"] for e in history] == ["snapshot_in_use", "snapshot_missing"]
    wal.unlink()
    bad = web.post(DRILL, headers=HEAD)
    assert bad.status_code == 409 and "private" not in bad.text


def test_strict_does_not_accept_an_entirely_unverified_report(engine):
    data = report()
    data.data_quality["market_summary"].status = "partial"
    before = counts(engine)
    for preview in (True, False):
        result = publish(engine, data, ORIGIN, require_clean=True, dry_run=preview)
        assert result["error_code"] == "quality_review_required"
        assert "data_quality.no_verified_content" in result["quality"]["warnings"]
        result = publish(engine, data, ORIGIN, require_clean=True,
                         targets=Targets(min_indices=1, min_verified=1), dry_run=preview)
        receipt = publish_receipt(result).structuredContent["quality"]["preflight"]
        assert receipt["blocked"] and receipt["failed_targets"] == ["verified", "market_indices"]
    assert counts(engine) == before
    assert publish(engine, data, ORIGIN, dry_run=True)["success"]


def test_formal_origin_excludes_test_and_duplicate(engine):
    publish(engine, report(is_test=True), ORIGIN, source="mcp")
    publish(engine, report(), ORIGIN, source="scheduled")
    publish(engine, report(), ORIGIN, source="manual")
    row = publications(engine, SettingsSnapshot(), days=1, now=NOW)["rows"][2]
    assert row["archive_source"] == "scheduled"
    assert row["submission"]["status"] == "duplicate"


def test_duplicate_incident_does_not_survive_recovery(db):
    sent = []
    m = build(db, True, lambda *args: sent.append(args))
    m.tick(NOW)
    with db.begin() as conn:
        record = dict(conn.execute(select(monitor_incidents)).mappings().one())
        record.pop("id")
        conn.execute(insert(monitor_incidents).values(**record))
    m.tick(NOW + timedelta(minutes=1))
    assert m.status(NOW)["active_count"] == 1 and len(sent) == 1
    with db.begin() as conn:
        conn.execute(insert(reports).values(trade_date=DAY, report_type="daily_market", latest_version=1))
    m.tick(NOW + timedelta(minutes=2))
    assert sorted(i["state"] for i in m.status(NOW)["incidents"]) == ["expired", "resolved"]
