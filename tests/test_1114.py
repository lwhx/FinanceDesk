"""Production paths exercised on an isolated test archive only."""
import json
from types import SimpleNamespace

import pytest

from backend import report_notifications
from backend.mcp_usage import ToolUsage
from backend.routers.settings_api import local_snapshots
from test_117_market import post
from test_archive import DAY, engine
from test_oauth import BASE, web
from test_report_repairs import counts
from test_row_targets import example


def test_dry_notification_matches_renderer_without_enqueuing(web, engine):
    url = "/api/v1/settings/notifications/report-preview?session="
    assert web.get(url + "intraday").json() == {"sample": False}
    data = example()["report"]
    data["is_test"] = False
    assert post(engine, data)["success"]
    before = counts(engine)
    for excerpt in (False, True):
        result = web.get(url + "post_market&excerpt=" + str(excerpt)).json()
        options = SimpleNamespace(report_sessions=["post_market"], report_updates=True, report_excerpt=excerpt)
        message = json.dumps(dict(trade_date=DAY, report_type="post_market", version=1, origin=BASE, excerpt=excerpt))
        title, content = report_notifications.render_report(engine, message, options)
        assert result["sample"] and result["body"] == content and result["title"] == title
        assert ("市场摘要" in result["body"]) == excerpt
        assert "source_ids" not in content
    assert web.get(url + "unknown").status_code == 422
    assert counts(engine) == before
    web.cookies.clear()
    assert web.get(url + "post_market").status_code == 401
    assert web.get("/api/v1/backups/readiness").status_code == 401


def test_local_metadata_excludes_empty_links_and_other_files(tmp_path, web, engine):
    assert local_snapshots(tmp_path / "no-such-dir") is None
    active = engine.url.database
    assert local_snapshots(tmp_path, live=active)["latest"] is None
    sample = tmp_path / "private.sqlite3"
    sample.write_bytes(b"sample")
    (tmp_path / "alias.db").symlink_to(sample)
    (tmp_path / "empty.db").touch()
    (tmp_path / "other.txt").write_bytes(b"sample")
    assert local_snapshots(tmp_path, live=active) == {"count": 1, "latest": int(sample.stat().st_mtime)}
    info = web.get("/api/v1/backups/readiness").json()
    assert not info["configured"] and not info["verified"] and info["due"] and not info["restored"]


@pytest.mark.parametrize("section,patch,reason", [
    ("news", {"source_ids": ["unlisted"]}, "unverified_source"),
    ("news", {"source_ids": [[]]}, "unverified_source"),
    ("news", {"verification_status": "unverified"}, "unverified"),
    ("stock_daily", {"price_basis": "adjusted"}, "invalid_basis"),
])
def test_strict_row_checks_on_preview_and_submission(engine, section, patch, reason):
    data = example()["report"]
    data.update(is_test=False)
    data[section][0].update(patch)
    before = counts(engine)
    for dry_run in (True, False):
        result = post(engine, data, require_clean=True, dry_run=dry_run)
        assert not result["success"] and section + "." + reason in result["quality"]["warnings"]
        assert any(item["indices"] == [0] and item["reason"] == reason for item in result["quality"]["exclusions"])
    assert counts(engine) == before
    assert post(engine, data, dry_run=True)["success"]


def test_strict_placeholder_provenance_never_published(engine):
    data = example()["report"]
    data.update(is_test=False)
    data["data_sources"][0]["tool"] = "待补"
    result = post(engine, data, require_clean=True)
    assert not result["success"] and "market_summary.placeholder_source" in result["quality"]["warnings"]


def test_actual_catalog_counts_recognized_distinct_authorized_tools(engine):
    usage = ToolUsage()
    ctx = {"actor": "bearer:1", "scopes": ["reports.write"]}
    for tools, total in [([], 0), ([{"name": "publish_daily_report"}]*2 + [{"name": "fake"},
                          {"name": "get_portfolio"}, {"name": []}], 1)]:
        usage.observe_http(engine, ctx, '{"method":"tools/list"}', json.dumps({"result": {"tools": tools}}))
        with engine.connect() as conn:
            result = usage.snapshot(conn)["bearer:1"]["discovery"]
            assert result["count"] == total and result["expected"] == 1
            assert "fake" not in str(result)
