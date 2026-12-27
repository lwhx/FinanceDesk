"""Integration checks for 1.1.11 using temporary archives and a fake WebDAV origin."""
import json
from pathlib import Path

import pytest

from backend import scheduled_reports as tasks
from backend.db import market_daily, versions
from backend.routers import settings_api
from backend.webdav_backup import backup_to_webdav, restore_to_file
from test_archive import DAY, engine, HEAD as LOCAL_HEAD
from test_117_market import post
from test_market_data import META
from test_mcp_portfolio import bearer, rpc
from test_oauth import HEAD, web
from test_reliable_reports import login
from test_row_targets import example
from test_scheduled_reports import (DUE, PATH, count, draft, preview, row, web as local)
from test_webdav_backup import FakeDAV, config, db


@pytest.mark.parametrize("slot", ["pre_market", "intraday"])
@pytest.mark.parametrize("key,value,reason", [
    ("source_ids", None, "unverified_source"),
    ("verification_status", None, "unverified"),
    ("verification_status", "unverified", "unverified"),
    ("trade_date", None, "wrong_day"),
    ("trade_date", "2026-01-04", "wrong_day"),
])
def test_partial_quote_needs_own_evidence(engine, slot, key, value, reason):
    data = dict(example()["report"], is_test=False, report_type=slot)
    data["data_quality"]["stock_daily"]["status"] = "partial"
    quote = data["stock_daily"][0]
    quote["previous_close"] = "11.90"
    assert post(engine, data, dry_run=True, require_clean=True)["success"]
    if value is None:
        quote.pop(key)
    else:
        quote[key] = value
    for simulate in (True, False):
        result = post(engine, data, dry_run=simulate, require_clean=True)
        assert not result["success"]
        assert "stock_daily." + reason in result["quality"]["warnings"]
    assert not count(engine, versions)
    assert post(engine, data)["success"]  # keep the evidence and diagnostics in permissive imports


def test_client_contract_tracks_sdk(web, engine):
    expected = Path(__file__).parents[1] / "frontend/src/publishSchema.json"
    actual = rpc(web, bearer(engine, "reports.write"))["publish_daily_report"]["inputSchema"]
    assert actual == json.loads(expected.read_text())


def test_strict_schedule_binding(local, engine, monkeypatch):
    login(local)
    args = dict(draft(), report=dict(example()["report"], is_test=False), require_clean=True)
    args["report"]["sector_rankings"][0].pop("source_ids")
    blocked = local.post(PATH+"/preview", json=args, headers=LOCAL_HEAD).json()
    assert not blocked["success"] and blocked["error_code"] == "quality_review_required"
    args["report"]["sector_rankings"][0]["source_ids"] = ["demo"]
    checked = preview(local, args)
    assert local.post(PATH, json=dict(checked, require_clean=False), headers=LOCAL_HEAD).status_code == 409
    assert local.post(PATH, json=checked, headers=LOCAL_HEAD).is_success
    original = tasks.publish
    flags = []

    def verify(*a, **kw):
        flags.append(kw["require_clean"])
        return original(*a, **kw)

    monkeypatch.setattr(tasks, "publish", verify)
    assert tasks.ScheduleWorker(local.app.state.ctx).tick(DUE)
    assert flags == [True] and row(engine).status == "completed"


def test_explicit_year_gaps_and_grouped_prices(web, engine):
    url = "/api/v1/market/"
    leap = web.get(url + "calendar/gaps?year=2028").json()
    assert len(leap["missing"]) == 366 and "2028-02-29" in leap["missing"]
    assert web.get(url+"calendar/gaps?year=2101").status_code == 422
    symbols = [{"market": "SZ", "code": c} for c in ("000823", "000001")]
    scope = dict(start_date=DAY, end_date=DAY, symbols=symbols)
    key = web.post(url+"tasks", json=scope, headers=HEAD).json()["id"]
    path = url+f"tasks/{key}/prices"
    batch = dict(**META, series=[dict(**s, price_basis="unadjusted",
                                         bars=[dict(trade_date=DAY, close="12.30")]) for s in symbols])

    def send(**extra):
        return web.post(path, json={**batch, **extra}, headers=HEAD)

    assert send(dry_run=False).status_code == 422
    invalid = [dict(batch["series"][0], code="000002")]
    assert send(series=invalid).status_code == 422
    receipt = send().json()
    assert receipt["prices_added"] == 2 and not count(engine, market_daily)
    batch["series"][0]["bars"][0]["close"] = "12.31"
    assert send(dry_run=False, confirmation=receipt["confirmation"]).status_code == 409
    assert not count(engine, market_daily)
    assert send(dry_run=False, confirmation=send().json()["confirmation"]).is_success
    assert count(engine, market_daily) == 2
    batch["series"][0]["bars"][0]["close"] = "15"
    assert "confirmation" not in send().json()
    assert web.put(url+f"tasks/{key}", json={"archived": True}, headers=HEAD).is_success
    assert send().status_code == 409


def test_restore_drill_no_retained_plaintext(web, db, config, monkeypatch, tmp_path):
    dav = FakeDAV()
    filename = backup_to_webdav(db[1], config, transport=dav.transport)["filename"]
    monkeypatch.setenv("FINANCEDESK_BACKUPS_DIR", str(tmp_path))
    monkeypatch.setattr(settings_api, "_effective_webdav_config", lambda *a, **k: config)
    monkeypatch.setattr(settings_api, "restore_to_file",
                        lambda *a: restore_to_file(*a, transport=dav.transport))
    url = "/api/v1/backups/verify"
    assert web.post(url, headers=HEAD, json={"filename": "../x"}).status_code == 422
    payload = {"filename": filename}
    assert web.post(url, json=payload, headers=HEAD).json()["verified"]
    dav.files[filename] = b"broken"
    assert web.post(url, json=payload, headers=HEAD).status_code == 502
    assert not list(tmp_path.glob(".fd-check-*"))
    history = web.get("/api/v1/backups/verification-history").json()
    assert not history["due"] and history["last_verified"]
    assert [r["verified"] for r in history["entries"]] == [False, True]
