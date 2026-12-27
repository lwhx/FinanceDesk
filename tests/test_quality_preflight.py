"""Synthetic, local checks of actionable diagnostics without leaking archived records."""
from copy import deepcopy
import json

from sqlalchemy import select

from backend.db import logs, versions
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_archive import DAY, engine
from test_mcp_portfolio import bearer, rpc
from test_oauth import web
from test_report_values import sample, signed


def groups(quality):
    return {(item["section"], item["reason"], item["field"]): item["indices"]
            for item in quality["exclusions"]}


def test_quality_distinguishes_empty_data_zero_usable_and_display_only():
    data = sample({"series_id": "ix:one", "pct_change": 0},
                  {"name": "legacy", "verification_status": "verified", "change_pct": 2},
                  signed(name="legacy", change_pct=1), signed(name="bad", change_pct=1, source_ids=[]))
    original = deepcopy(data)
    summary = assess(data)
    assert data == original
    preflight = summary["preflight"]
    assert preflight["rates_pct"] == {"market_indices": 25, "sector_rankings": None, "closes": None}
    assert not preflight["zero_usable"] and "warning" not in preflight
    assert summary["rows"]["market_indices"]["display_only_indices"] == [1, 2]
    assert groups(summary)["market_indices", "unverified_source", "source_ids"] == [3]
    assert summary["rows"]["market_indices"]["usable_indices"] == [0]


def test_quote_fields_and_invalid_evidence_are_localized_without_echoing_values():
    data = sample(signed(series_id="s:a", change_pct="bad-value", verification_status="unverified"),
                  signed(series_id="s:b", change_pct=1, pct_change=0, unit="bad-unit"),
                  signed(series_id="s:c", change_pct=1, trade_date="bad-day", source_ids=["bad-source"]),
                  {"series_id": "s:d", "price_change_ratio_pct_unit": "bad-unit"},
                  status="partial", section="sector_rankings")
    quality = assess(data)
    reasons = groups(quality)
    assert reasons["sector_rankings", "invalid_value", "change_pct"] == [0]
    assert reasons["sector_rankings", "alias_conflict", "pct_change / change_pct"] == [1]
    assert reasons["sector_rankings", "invalid_unit", "unit"] == [1]
    assert reasons["sector_rankings", "invalid_unit", "price_change_ratio_pct_unit"] == [3]
    assert reasons["sector_rankings", "unverified", "verification_status"] == [0, 3]
    assert reasons["sector_rankings", "wrong_day", "trade_date"] == [2, 3]
    assert reasons["sector_rankings", "unverified_source", "source_ids"] == [2, 3]
    assert quality["preflight"]["zero_usable"] == ["sector_rankings"]
    assert "bad-" not in json.dumps(quality)


def test_prices_share_evidence_checks_and_conflicts_and_count_unique_securities():
    price = signed(market="SH", code="000001", price_basis="unadjusted", close=21)
    data = sample(price, {**price, "code": "000002", "price_basis": "adjusted"},
                  {**price, "code": "000003", "close": 0, "source_ids": []},
                  {**price, "code": "000004", "trade_date": "2026-01-01"},
                  section="stock_daily", status="partial")
    data["portfolio_snapshot"] = [{**price, "close": 22, "quantity": "bad-qty"}]
    data["data_quality"]["portfolio_snapshot"] = {"status": "verified", "source_ids": ["example"]}
    data["market_funds"] = {"net_inflow_cny": "bad-net", "amount_cny": "bad-amount"}
    data["data_quality"]["market_funds"] = {"status": "partial"}
    quality = assess(DailyReport.model_validate(data).model_dump(mode="json"))
    reasons = groups(quality)
    assert quality["statistics"]["closes"] == {"total": 4, "usable": 0}
    assert quality["preflight"]["zero_usable"] == ["closes"]
    assert reasons["stock_daily", "conflict", "close"] == [0]
    assert reasons["portfolio_snapshot", "conflict", "close"] == [0]
    assert reasons["stock_daily", "invalid_basis", "price_basis"] == [1]
    assert reasons["stock_daily", "invalid_close", "close"] == [2]
    assert reasons["stock_daily", "unverified_source", "source_ids"] == [2]
    assert reasons["stock_daily", "wrong_day", "trade_date"] == [3]
    assert reasons["portfolio_snapshot", "invalid_quantity", "quantity"] == [0]
    assert reasons["market_funds", "missing_scope", "market_scope"] == [0]
    assert reasons["market_funds", "missing_method", "net_inflow_method"] == [0]
    assert "bad-" not in json.dumps(quality)
    data["portfolio_snapshot"][0].update(close=21, quantity=10)
    assert assess(data)["preflight"]["rates_pct"]["closes"] == 25
    data["report_type"] = "intraday"
    assert assess(data)["preflight"]["rates_pct"]["closes"] is None
    # No EOD price checks intraday, but reject empty references and mismatched observation dates.
    assert [(e["reason"], e["indices"]) for e in assess(data)["exclusions"]
            if e["section"] == "stock_daily"] == [("unverified_source", [2]), ("wrong_day", [3])]
    data["stock_daily"][2]["source_ids"] = ["example"]
    data["stock_daily"][3]["trade_date"] = data["trade_date"]
    assert not any(e["section"] == "stock_daily" for e in assess(data)["exclusions"])


def test_mcp_preflight_zero_usable_dry_run_and_scope_boundaries(engine, web):
    write = bearer(engine, "reports.write")
    read = bearer(engine, "reports.read")
    full = bearer(engine, "reports.read", "portfolio.read")
    tool = "publish_daily_report"
    description = rpc(web, write)[tool]["description"]
    assert all(x in description for x in ["dry_run=true", "pct_change", "zero_usable", "source_ids"])
    data = sample(*[signed(series_id=f"ix:{i}", name="sensitive", pct_change="1%") for i in range(30)])
    data["portfolio_snapshot"] = [{"market": "SH", "code": "000001", "name": "sensitive", "quantity": 1234}]
    data["data_quality"]["portfolio_snapshot"] = {"status": "partial"}
    preview = rpc(web, write, tool, report=data, dry_run=True)
    assert preview["status"] == "preview"
    with engine.connect() as conn:
        assert not conn.execute(select(logs)).first()
        assert not conn.execute(select(versions)).first()
    summary = preview["quality"]
    assert summary["preflight"]["zero_usable"] == ["market_indices", "closes"]
    assert "source_ids" in summary["preflight"]["warning"]
    assert "series_id" in summary["preflight"]["guidance"]["market_indices"]
    fields = next(item for item in summary["exclusions"] if item["field"] == "pct_change")
    assert fields["count"] == 30 and fields["indices"] == list(range(20))
    assert "sensitive" not in json.dumps(preview)
    result = rpc(web, write, tool, report=data)
    assert result["status"] == "created" and result["quality"] == summary
    assert rpc(web, write, tool, report=data)["status"] == "duplicate"
    limited = rpc(web, read, "get_data_quality")
    assert limited["preflight"]["zero_usable"] == ["market_indices"]
    assert "closes" not in json.dumps(limited) and "portfolio_snapshot" not in json.dumps(limited)
    assert rpc(web, full, "get_data_quality")["exclusions"] == summary["exclusions"]
    saved = web.get("/api/v1/reports/" + DAY).json()["quality"]
    assert groups(saved)["market_indices", "invalid_value", "pct_change"] == list(range(30))
