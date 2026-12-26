"""The same evidence must pass preview, archive reads, weekly totals and report notices."""
from copy import deepcopy
from decimal import Decimal
import json

import pytest
from sqlalchemy import select

from backend.archive import publish
from backend.db import versions
from backend.period_reports import series_summary
from backend.portfolio import archive_quantities, closes, exact_report
from backend.report_notifications import market_lines
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_archive import DAY, ORIGIN, engine, report


def sample(*rows, status="verified", section="market_indices"):
    data = report().model_dump(mode="json")
    data[section] = list(rows)
    data["data_quality"][section] = {"status": status, "source_ids": ["example"]}
    return data


def signed(**kwargs):
    return {"verification_status": "verified", "trade_date": DAY, "source_ids": ["example"], **kwargs}


def period(data, key="market_indices"):
    return series_summary([{"trade_date": DAY, "payload": data}], key, [DAY], True)


def test_aliases_are_derived_not_rewritten_and_previews_are_private(engine):
    data = sample({"market": "SZ", "code": "000001", "change_pct": "0", "unit": "%"},
                  {"series_id": "private", "name": "private", "price_change_ratio_pct": -2},
                  {"series_id": "ix:third", "pct_change": "1.500", "change_pct": 1.5})
    model = DailyReport.model_validate(data)
    preview = publish(engine, model, ORIGIN, dry_run=True)
    result = publish(engine, model, ORIGIN)
    assert preview["quality"] == result["quality"]
    assert "private" not in json.dumps(result)
    assert result["quality"]["rows"]["market_indices"] == {
        "usable_indices": [0, 1, 2], "alias_count": 2, "reasons": {}}
    assert result["quality"]["warnings"] == []
    with engine.connect() as conn:
        archived, version = exact_report(conn, DAY)
        original = conn.scalar(select(versions.c.payload))
    assert version == 1 and archived == model.model_dump(mode="json")
    assert assess(archived) == result["quality"]
    assert [x["period_return_pct"] for x in period(archived)["items"]] == ["1.5000", "0.0000", "-2.0000"]
    assert market_lines(archived, DAY) == ["报告所列指数 · 涨 1，平 1，跌 1"]
    assert archived == json.loads(original)
    assert publish(engine, model, ORIGIN)["status"] == "duplicate"


@pytest.mark.parametrize("changes,reason", [
    ({"pct_change": 0}, "alias_conflict"),
    ({"price_change_ratio_pct": -1}, "alias_conflict"),
    ({"price_change_ratio_pct": "1%"}, "invalid_value"),
    ({"change_pct": None}, "invalid_value"),
    ({"change_pct": False}, "invalid_value"),
    ({"change_pct": "NaN"}, "invalid_value"),
    ({"change_pct": "1e2"}, "invalid_value"),
    ({"change_pct": "0.000000001"}, "invalid_value"),
    ({"change_pct": "-100.01"}, "invalid_value"),
    ({"change_pct": "10000.01"}, "invalid_value"),
    ({"unit": "ratio"}, "invalid_unit"),
    ({"change_pct_unit": "bp"}, "invalid_unit"),
    ({"pct_change_unit": []}, "invalid_unit"),
    ({"trade_date": "2025-12-31"}, "wrong_day"),
    ({"source_ids": [None]}, "unverified_source"),
    ({"verification_status": "partial"}, "unverified"),
])
def test_no_guessing_units_or_preference_for_one_conflicting_field(changes, reason):
    data = sample({"series_id": "ix:1", "change_pct": 1, **changes})
    summary = assess(data)
    assert summary["rows"]["market_indices"]["reasons"] == {reason: 1}
    assert summary["statistics"]["market_indices"]["usable"] == 0
    assert not market_lines(data, DAY)
    assert period(data)["items"][0]["observed_return_pct"] is None


def test_partial_rows_need_same_day_section_sources_and_distinct_identifiers():
    data = sample(signed(thscode="881155.TI", change_pct="1.22", change_pct_unit="percent"),
                  signed(series_id="ix:2", change_pct=5, source_ids=["other"]),
                  signed(series_id="ix:3", change_pct=-1, source_ids=["stale"]),
                  signed(series_id="ix:4", change_pct=-2, source_ids=["partial"]),
                  signed(series_id="ix:5", change_pct=-2, source_ids=["example", "example"]),
                  signed(series_id="ix:6", change_pct=9, source_ids=[{}]),
                  signed(series_id="ix:7", change_pct=0.1, trade_date=None),
                  signed(series_id="ix:8", change_pct=0.1, verification_status="partial"),
                  signed(series_id="ix:9", change_pct=0.1),
                  {"series_id": "ix:9", "change_pct": 0.1},
                  {"series_id": "ix:10", "change_pct": 0.1},
                  status="partial", section="sector_rankings")
    original = data["data_sources"][0]
    data["data_sources"].extend([{**original, "id": "other"},
                                 {**original, "id": "stale", "data_date": "2025-12-31"},
                                 {**original, "id": "partial", "status": "partial"}])
    data["data_quality"]["sector_rankings"]["source_ids"].extend(["stale", "partial"])
    data = DailyReport.model_validate(data).model_dump(mode="json")
    before = deepcopy(data)
    result = assess(data)
    assert result["modules"]["sector_rankings"] == "partial"
    assert result["statistics"]["sector_rankings"] == {"usable": 1, "total": 11}
    summary = result["rows"]["sector_rankings"]
    assert summary["usable_indices"] == [0] and summary["alias_count"] == 1
    assert summary["reasons"] == {"unverified_source": 7, "wrong_day": 3, "unverified": 3, "duplicate_id": 2}
    assert market_lines(data, DAY) == ["报告所列板块 · 涨 1，平 0，跌 0"]
    assert period(data, "sector_rankings")["items"][0]["period_return_pct"] == "1.2200"
    assert data == before
    data["data_quality"]["sector_rankings"]["status"] = "unverified"
    assert assess(data)["statistics"]["sector_rankings"]["usable"] == 0
    assert not market_lines(data, DAY)
    assert not period(data, "sector_rankings")["items"]


def test_partial_prices_keep_basis_and_conflict_checks_and_never_imply_complete_holdings():
    price = signed(market="SZ", code="000001", price_basis="unadjusted", close="12.3400", quantity=100)
    data = sample(price, {**price, "code": "000002", "source_ids": []},
                  {**price, "code": "000003", "price_basis": "forward_adjusted"},
                  {**price, "code": "000004", "verification_status": False},
                  {**price, "code": "000005", "trade_date": "2025-12-31"},
                  status="partial", section="portfolio_snapshot")
    assert closes(data, DAY) == {("SZ", "000001"): {Decimal("12.34")}}
    assert archive_quantities(data) is None
    assert assess(data)["statistics"]["closes"] == {"usable": 1, "total": 5}
    data["stock_daily"] = [{**price, "close": "12.35"}]
    data["data_quality"]["stock_daily"] = {"status": "verified", "source_ids": ["example"]}
    result = assess(DailyReport.model_validate(data).model_dump(mode="json"))
    assert "closes.conflict" in result["warnings"]
    assert result["statistics"]["closes"]["usable"] == 0
    data["report_type"] = "intraday"
    assert assess(data)["statistics"]["closes"] == {"total": 0, "usable": 0}
