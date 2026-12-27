"""Evidence classification, mixed sources, atomic repairs and compatibility."""
import json

import pytest

from backend.source_match import compatible_set, matches
from test_archive import DAY, engine
from test_mcp_portfolio import bearer, rpc
from test_oauth import HEAD, web
from test_report_repairs import PATH, counts
from test_row_targets import example
from test_117_market import post


@pytest.mark.parametrize("tool", [
    "get_news", "news_notice_detail", "get_a_share_financials_cash_flow_statements",
    "公告摘要", "get_a_share_index_constituents_ths_stock_list", "get_fund_holders_top",
    "get_fund_performance_nav_snapshot", "get_a_share_calendar_trading_days",
])
def test_non_quote_tools_cannot_substantiate_prices_or_rankings(tool):
    source = {"tool": tool, "price_basis": "unadjusted"}
    for section in ("market_indices", "sector_rankings", "portfolio_snapshot", "stock_daily"):
        for code, market in (("000823", "SZ"), ("588710", "SH")):
            assert not matches(section, dict(code=code, market=market, price_basis="unadjusted"), source)


def test_purpose_composite_and_legacy():
    row = {"market": "SZ", "code": "000823", "price_basis": "unadjusted"}
    book, price = {"tool": "get_portfolio"}, {"tool": "get_a_share_prices_snapshot"}
    assert compatible_set("portfolio_snapshot", row, [book])
    assert not compatible_set("portfolio_snapshot", row, [book], quote=True)
    assert compatible_set("portfolio_snapshot", row, [book, price], quote=True)
    assert not compatible_set("stock_daily", row, [book, price], quote=True)
    assert matches("stock_daily", row, {"tool": "import_legacy"})
    assert not matches("stock_daily", row, {"tool": "import_legacy", "price_basis": "nav"})
    assert matches("sector_rankings", {}, {"tool": "get_a_share_index_prices_historical"})
    assert matches("stock_daily", {"market": "SH", "code": "588710"}, {"tool": "get_fund_market_snapshot"})


def test_mixed_report_strict_mcp_and_atomic_evidence_preview(engine, web):
    args = example()
    data = args["report"]
    data["is_test"] = False
    base = data["data_sources"][0]
    for key, tool in (("ss", "get_a_share_prices_snapshot"), ("et", "get_fund_market_snapshot"), ("n", "get_news")):
        data["data_sources"].append({**base, "id": key, "tool": tool})
    data["data_quality"]["stock_daily"]["source_ids"] = ["ss", "et", "n"]
    stock = data["stock_daily"][0]
    stock["source_ids"] = ["ss", "n"]
    data["stock_daily"].append({**stock, "market": "SH", "code": "588710", "source_ids": ["et"]})
    token = bearer(engine, "reports.write")
    before = counts(engine)
    bad = rpc(web, token, "publish_daily_report", **args)
    assert not bad["success"]
    assert any(x["section"] == "stock_daily" and x["reason"] == "unverified_source"
               for x in bad["quality"]["exclusions"])
    stock["source_ids"] = ["ss"]
    assert rpc(web, token, "publish_daily_report", **args)["success"]
    assert counts(engine) == before
    for r in data["stock_daily"]:
        del r["source_ids"]
    assert post(engine, data)["success"]
    before = counts(engine)
    request = dict(trade_date=DAY, report_type="post_market", version=1,
                   section="stock_daily", rows=[1, 2], reviewed=True)
    def repair(first, second):
        return web.post(PATH+"evidence", headers=HEAD, json={**request, "row_sources": {"1": first, "2": second}})
    assert repair(["ss"], ["et", "n"]).status_code == 422
    assert repair(["et"], ["ss"]).status_code == 422
    ok = repair(["ss"], ["et"]).json()
    assert [r["source_ids"] for r in json.loads(ok["raw"])["stock_daily"]] == [["ss"], ["et"]]
    assert [r["fields"] for r in ok["changes"]] == [["source_ids"], ["source_ids"]]
    assert counts(engine) == before
