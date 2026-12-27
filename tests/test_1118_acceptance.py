"""End-to-end checks on disposable storage, no external publisher or notification."""
import json

from sqlalchemy import insert, update

from backend.archive import publish
from backend.db import monitor_incidents, versions
from backend.market_data import chart, Symbol
from backend.publication_center import publications
from backend.settings import SettingsSnapshot
from test_archive import DAY, ORIGIN, engine, report
from test_mcp_portfolio import bearer, rpc
from test_oauth import web
from test_publication_center import NOW
from test_report_repairs import counts
from test_row_targets import example
from test_117_market import post

CHECK = "/api/v1/report-recheck?acceptance=true&start_date=" + DAY + "&end_date=" + DAY


def test_mcp_to_strict_archive_check_revision_and_snapshot_invalidation(engine, web):
    args = example()
    args["report"]["is_test"] = False
    token = bearer(engine, "reports.write")
    assert rpc(web, token, "publish_daily_report", **args)["success"]
    assert not web.get(CHECK).json()["items"]
    args["dry_run"] = False
    assert rpc(web, token, "publish_daily_report", **args)["status"] == "created"
    before = counts(engine)
    first = web.get(CHECK).json()
    row, = first["items"]
    assert row["quality"]["met"] and not row["quality"]["failed"]
    assert row["version"] == 1 and not first["more"]
    assert counts(engine) == before
    data = args["report"]
    data.update(base_version=1, generated_at=DAY+"T21:35:00+08:00")
    # A compatibility-mode revision with a news reference must show up as a quality issue.
    data["data_sources"].append({**data["data_sources"][0], "id": "news", "tool": "get_news"})
    data["data_quality"]["market_indices"]["source_ids"] = ["news"]
    data["market_indices"][0]["source_ids"] = ["news"]
    assert rpc(web, token, "publish_daily_report", report=data)["status"] == "updated"
    assert web.get(CHECK+"&snapshot="+first["snapshot"]).status_code == 409
    before = counts(engine)
    second = web.get(CHECK).json()
    item, = second["items"]
    assert not item["quality"]["met"] and item["version"] == 2
    assert "market_indices" in item["quality"]["failed"]
    assert "market_indices" in item["quality"]["zero_usable"]
    detail = CHECK.replace("acceptance=true", "template_check=true") + "&snapshot=" + second["snapshot"]
    full = web.get(detail).json()["items"][0]["quality"]
    assert full["preflight"]["zero_usable"] == item["quality"]["zero_usable"]
    assert not full["targets"]["rows"]["market_indices"]["met"]
    assert web.get(detail + "&summary=true").json()["items"][0]["quality"]["warnings"] == full["warnings"]
    assert "demo_fixture" not in json.dumps(second) and "000823" not in json.dumps(second)
    assert counts(engine) == before


def test_stock_chart_separates_missing_snapshot_close_from_unverified_daily_price(engine, web):
    data = example()["report"]
    data["is_test"] = False
    for row in [data["portfolio_snapshot"][0], data["stock_daily"][0]]:
        for key in ["verification_status", "source_ids"]:
            row.pop(key)
    for key in ["price_basis", "close", "trade_date"]:
        data["portfolio_snapshot"][0].pop(key)
    data["data_quality"]["portfolio_snapshot"]["status"] = "partial"
    assert post(engine, data)["success"]
    symbol = Symbol(market="SZ", code="000823")
    with engine.connect() as conn:
        grouped = chart(conn, symbol, 7, DAY)["latest_excluded"]["by_section"]
        assert set(grouped["stock_daily"]) == {"unverified", "unverified_source"}
        assert {"invalid_close", "invalid_basis", "wrong_day"} <= set(grouped["portfolio_snapshot"])
        scoped = chart(conn, symbol, 7, DAY, include_portfolio=False)["latest_excluded"]
        assert "by_section" not in scoped and "invalid_close" not in scoped["reasons"]
    assert not web.get(CHECK).json()["items"][0]["quality"]["met"]


def test_active_alerts_join_by_day_session_not_subject_text(engine):
    with engine.begin() as conn:
        for kind, state in [("report_missing","active"), ("report_missing","active"),
                            ("pre_market_missing","resolved"), ("mcp_publish","active")]:
            conn.execute(insert(monitor_incidents).values(incident_key=kind+":"+DAY, kind=kind,
                         state=state, subject=DAY, first_seen=1,last_seen=1,message="private alert"))
    data = publications(engine, SettingsSnapshot(), now=NOW, days=7, diagnostics=True)
    assert [(r["trade_date"], r["report_type"]) for r in data["rows"] if r["missing_alert"]] == [(DAY,"post_market")]
    assert "private alert" not in json.dumps(data)
    assert all("missing_alert" not in row for row in publications(engine, SettingsSnapshot(), now=NOW)["rows"])


def test_corrupted_formal_row_cannot_be_accepted_or_hide_adjacent_rows(engine, web):
    assert publish(engine, report(), ORIGIN)["success"]
    assert publish(engine, report(report_type="pre_market"), ORIGIN)["success"]
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.report_type=="pre_market").values(payload="{"))
    result = web.get(CHECK+"&limit=1").json()
    assert result["more"] and result["items"][0]["quality"]["met"] is False
    nxt = web.get(CHECK+"&limit=1&offset=1&snapshot="+result["snapshot"]).json()
    assert not nxt["more"] and nxt["items"][0]["quality"] is None


def test_supplement_cannot_use_news_or_nav_instead_of_stock_quotes(engine, web):
    from test_market_data import META, quote
    from test_oauth import HEAD
    token = bearer(engine, "market.sync")
    for tool in ("get_news", "get_fund_market_snapshot", "get_fund_performance_nav_snapshot"):
        payload = dict(META, tool=tool, prices=[quote()])
        assert web.post("/api/v1/market/sync", json=payload, headers=HEAD).status_code == 422
        assert not rpc(web, token, "sync_market_data", **payload)["success"]
    payload = dict(META, tool="get_a_share_prices_snapshot", prices=[quote()])
    assert rpc(web, token, "sync_market_data", **payload)["status"] == "preview"
