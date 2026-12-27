"""Cross-version quote provenance and field-level audit without touching stored data."""
import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select, update

from backend.db import market_daily
from backend.market_data import MarketBatch, chart, ingest, history, History
from backend.portfolio import verified_closes
from backend.report_quality import assess
from backend.source_match import matches

from test_archive import DAY, engine
from test_close_evidence import SYMBOL, KEY, report_volume
from test_market_data import META, quote
from test_observations import daily, save


@pytest.mark.parametrize("tool", ["get_a_share_dragon_tiger_list", "get_a_share_margin_trading",
    "get_a_share_margin_financing", "get_fund_asset_allocation", "get-fund-asset-composition",
    "long_hu_bang", "龙虎榜", "融资融券", "get_fund_asset_distribution", "get_fund_holdings"])
def test_rankings_loan_and_allocation_tools_are_not_price_sources(tool):
    for market, code in (("SH", "588710"), ("SZ", "000823")):
        with pytest.raises(ValidationError, match="incompatible_price_source"):
            MarketBatch(**{**META, "tool": tool}, prices=[quote(market=market, code=code)])
    assert matches("dragon_tiger_list", {}, {"tool": "get_a_share_dragon_tiger_list"})
    assert not matches("dragon_tiger_list", {}, {"tool": "get_news"})


@pytest.mark.parametrize("raw", [None, "bad json", "{}", '{"close":{"tool":"get_news"}}'])
def test_incompatible_legacy_quote_never_competes_with_an_eligible_report(engine, raw):
    with engine.begin() as c:
        c.execute(market_daily.insert().values(trade_date=DAY, market="SZ", code="000001",
            close="12.0000", tool="get_news", actor="private", provider="old", acquired_at=META["acquired_at"],
            field_sources=raw))
    with engine.connect() as c:
        assert verified_closes(c, None, DAY) == ({}, set())
        item = chart(c, SYMBOL, 1, DAY)["items"][0]
        assert item["bar"] is None and item["excluded_supplement"][0]["field"] == "close"
        row = history(c, History(**SYMBOL.model_dump()))["items"][0]
        assert row["close"] is None and row["excluded_supplement"][0]["value"] == "12.0000"
        assert "private" not in json.dumps(row)
        assert "closes.supplement_conflict" not in assess(report_volume(), c)["warnings"]
    save(engine, daily(date.fromisoformat(DAY), "20"))
    with engine.connect() as c:
        assert verified_closes(c, None, DAY) == ({}, set())
        item = chart(c, SYMBOL, 1, DAY)["items"][0]
        assert item["bar"]["close"] == "20.0000" and item["excluded_supplement"]
        assert c.execute(select(market_daily.c.close, market_daily.c.field_sources)).one() == ("12.0000", raw)


def test_mixed_fields_exclude_only_untrusted_price_group_and_volume(engine):
    batch = MarketBatch(**META, prices=[quote(open="10", high="13", low="8", volume=15)], dry_run=False)
    ingest(engine, batch, "actor")
    with engine.begin() as c:
        src = json.loads(c.scalar(select(market_daily.c.field_sources)))
        src["high"].update(tool="get_fund_asset_allocation")
        src["volume"].update(acquired_at=DAY+"T14:59:00+08:00")
        c.execute(update(market_daily).values(field_sources=json.dumps(src)))
        row = chart(c, SYMBOL, 1, DAY)["items"][0]
        assert [(e["field"], e["reason"]) for e in row["excluded_supplement"]] == [
            ("high", "incompatible_source"), ("volume", "invalid_close_time")]
        assert set(row["bar"]["field_sources"]) == {"close"}
        assert row["bar"]["high"] is None and row["bar"]["volume"] is None
        assert verified_closes(c, None, DAY) == ({KEY: {Decimal("12")}}, set())


def test_conflicting_report_side_by_side_audit_obeys_portfolio_scope(engine):
    report = daily(date.fromisoformat(DAY), "12.31", extra_price="12.30")
    report.portfolio_snapshot[0]["quantity"] = 41329
    save(engine, report)
    with engine.connect() as c:
        public = chart(c, SYMBOL, 1, DAY, include_portfolio=False)
        assert public["items"][0]["bar"]["close"] == "12.3100"
        assert "portfolio_snapshot" not in json.dumps(public)
        assert "conflict_evidence" not in public["items"][0]
        private = chart(c, SYMBOL, 1, DAY)["items"][0]
        assert private["bar"] is None and "41329" not in json.dumps(private)
        evidence = private["conflict_evidence"]
        assert [(e["source"]["section"],e["source"]["row_index"],e["value"]) for e in evidence] == [
            ("stock_daily",0,"12.3100"), ("portfolio_snapshot",0,"12.3000")]
        assert all(e["source"]["version"] == 1 and e["source"]["source_ids"] == ["example"] for e in evidence)


def test_volume_alias_conflict_audit_shows_each_converted_observation(engine):
    data = daily(date.fromisoformat(DAY), "12.31")
    data.stock_daily[0].update(volume=2, volume_unit="lots", volume_shares=210)
    save(engine, data)
    with engine.connect() as c:
        item = chart(c, SYMBOL, 1, DAY)["items"][0]
        assert item["bar"]["close"] == "12.3100" and item["bar"]["volume"] is None
        assert [(e["source"]["original_field"], e["value"]) for e in item["conflict_evidence"]] == [
            ("volume", 200), ("volume_shares", 210)]
