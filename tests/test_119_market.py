"""Boundary evidence, v1.1.8 signature compatibility and consistent market exclusions."""
from datetime import date

import pytest
from sqlalchemy import select

from backend import archive
from backend.db import logs, versions
from backend.market_data import chart, coverage_gaps
from backend.portfolio import archive_quantities
from backend.quality_targets import Targets
from backend.report_notifications import market_lines
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_117_market import post
from test_118_market import timed_section
from test_archive import DAY, engine, report
from test_close_evidence import SYMBOL, report_volume
from test_monitoring import NOW
from test_oauth import web
from test_reliable_reports import period
from test_row_targets import example

BEFORE = "2026-01-04T15:59:59.999999Z"
MIDNIGHT = "2026-01-04T16:00:00Z"


def emulate_118(engine, payload):
    existing = DailyReport.model_validate(payload).model_dump(mode="json")
    with engine.begin() as conn:
        stamp = conn.scalar(select(versions.c.saved_at))
        old = archive._evidence_hash(existing, archive._legacy_hash(existing), saved_at=stamp, legacy_118=True)
        conn.execute(versions.update().values(content_hash=old))


@pytest.mark.parametrize("session", ["pre_market", "intraday"])
@pytest.mark.parametrize("explicit", [True, False])
def test_early_sessions_check_observation_time_without_close_rules(engine, session, explicit):
    data = report(report_type=session).model_dump(mode="json")
    data["stock_daily"] = [dict(market="SZ", code="000823")]
    data["data_quality"]["stock_daily"] = {"status": "verified", "source_ids": ["example"]}
    data["data_sources"][0]["acquired_at"] = DAY + "T10:01:00+08:00"
    data["generated_at"] = DAY + "T10:00:00+08:00"
    if explicit:
        data["stock_daily"][0].update(source_ids=["example"])
    for preview in [True, False]:
        blocked = post(engine, data, require_clean=True, dry_run=preview)
        q = blocked["quality"]
        assert blocked["error_code"] == "quality_review_required"
        assert q["warnings"] == ["stock_daily.invalid_source_time"]
        assert q["exclusions"][0]["indices"] == [0]
        assert q["statistics"]["closes"] == dict(total=0, usable=0)
    with engine.connect() as conn:
        assert not conn.execute(select(logs)).first()
        assert not conn.execute(select(versions)).first()
    assert post(engine, data)["version"] == 1
    emulate_118(engine, data)
    assert post(engine, data)["status"] == "duplicate"
    data.update(base_version=1, generated_at=DAY + "T10:01:00+08:00")
    assert post(engine, data, require_clean=True)["version"] == 2
    data["data_sources"][0]["acquired_at"] = DAY + "T02:01:00Z"
    assert post(engine, data, require_clean=True)["status"] == "duplicate"
    assert period(engine)["coverage"]["archived_days"] == 0


@pytest.mark.parametrize("section", ["market_indices", "sector_rankings", "market_funds",
                                     "market_sentiment", "dragon_tiger_list", "stock_daily"])
def test_beijing_day_floor_and_later_backfill(engine, section):
    data = timed_section(section)
    if section == "stock_daily":
        data["report_type"] = "intraday"
    data["data_sources"][-1]["acquired_at"] = BEFORE
    result = post(engine, data, require_clean=True, dry_run=True)
    assert not result["success"] and section + ".invalid_source_time" in result["quality"]["warnings"]
    if section in ("market_indices", "sector_rankings"):
        assert result["quality"]["statistics"][section] == {"usable": 0, "total": 1}
        assert not post(engine, data, dry_run=True, targets=Targets(min_indices=1, min_sectors=1))["success"]
        assert ("指数" if section == "market_indices" else "板块") not in "".join(market_lines(data, DAY))
    assert post(engine, data)["version"] == 1
    if section == "dragon_tiger_list":
        assert period(engine)["dragon_tiger"]["covered_days"] == 0
    emulate_118(engine, data)
    assert post(engine, data)["status"] == "duplicate"
    data.update(base_version=1, generated_at=DAY + "T20:31:00+08:00")
    data["data_sources"][-1]["acquired_at"] = MIDNIGHT
    assert post(engine, data, require_clean=True)["version"] == 2
    data["data_sources"][-1]["acquired_at"] = "2026-01-06T10:30:00+08:00"
    data["generated_at"] = "2026-01-06T10:31:00+08:00"
    assert post(engine, data, require_clean=True)["status"] == "duplicate"


def test_partial_intraday_stock_checks_only_cited_evidence_even_if_dates_disagree():
    data = timed_section("stock_daily")
    data["report_type"] = "intraday"
    data["data_sources"][-1]["data_date"] = "2026-01-04"
    data["data_quality"]["stock_daily"]["source_ids"].append("demo")
    data["stock_daily"].append(dict(data["stock_daily"][0], code="000824", source_ids=["demo"]))
    result = assess(data)
    assert result["warnings"] == ["stock_daily.invalid_source_time"]
    assert result["exclusions"][0]["indices"] == [0]


def test_earlier_position_confirmation_still_valid_for_quantity_only():
    data = timed_section("portfolio_snapshot")
    data["data_sources"][-1]["acquired_at"] = BEFORE
    assert archive_quantities(data) == {("SZ", "000823"): 100}
    quality = assess(data)
    assert "portfolio_snapshot.invalid_source_time" not in quality["warnings"]
    assert "closes.invalid_close_time" in quality["warnings"]


@pytest.mark.parametrize("delta,reason", [
    ({"trade_date": "2026-01-02"}, "wrong_day"),
    ({"source_ids": ["unknown"]}, "unverified_source"),
    ({"verification_status": "pending"}, "unverified"),
    ({"source_ids": ["demo", "demo"]}, "unverified_source"),
])
def test_dragon_bad_second_row_rejected_and_entire_day_excluded(engine, web, delta, reason):
    data = example()["report"]
    data["is_test"] = False
    data["dragon_tiger_list"].append(dict(data["dragon_tiger_list"][0], **delta))
    for dry in (True, False):
        blocked = post(engine, data, require_clean=True, dry_run=dry)
        assert blocked["error_code"] == "quality_review_required"
        q = blocked["quality"]
        assert q["warnings"] == ["dragon_tiger_list." + reason]
        assert q["exclusions"][0]["indices"] == [1]
    assert post(engine, data)["success"]
    assert web.get("/api/v1/report-recheck").json()["items"][0]["quality"] == q
    assert period(engine)["dragon_tiger"]["covered_days"] == 0


@pytest.mark.parametrize("empty", [True, False])
def test_dragon_wrong_source_date_and_verified_empty_day(engine, empty):
    data = example()["report"]
    data["is_test"] = False
    if empty:
        data["dragon_tiger_list"] = []
    data["data_sources"].append(dict(data["data_sources"][0], id="day2", data_date="2026-01-04"))
    data["data_quality"]["dragon_tiger_list"]["source_ids"] = ["day2"]
    assert "dragon_tiger_list.unverified_source" in post(engine, data, dry_run=True)["quality"]["warnings"]
    data["data_quality"]["dragon_tiger_list"]["source_ids"] = ["demo"]
    assert post(engine, data, require_clean=True)["success"]
    assert period(engine)["dragon_tiger"]["covered_days"] == 1


def test_partial_dragon_list_is_not_a_complete_day(engine):
    data = example()["report"]
    data["is_test"] = False
    data["data_quality"]["dragon_tiger_list"]["status"] = "partial"
    data["dragon_tiger_list"][0].update(trade_date=DAY, verification_status="verified", source_ids=["demo"])
    result = post(engine, data, require_clean=True)
    assert result["quality"]["warnings"] == ["dragon_tiger_list.partial_list"]
    assert not result["success"] and post(engine, data)["success"]
    assert period(engine)["dragon_tiger"]["covered_days"] == 0


def test_distinct_single_row_error_and_cross_row_conflict(engine):
    data = report_volume(open=19, high=21, low=18)
    data["stock_daily"].extend([dict(data["stock_daily"][0], high=h) for h in (17, 22)])
    q = post(engine, data)["quality"]
    groups = {item["reason"]: item for item in q["exclusions"]}
    assert groups["invalid_ohlc"]["indices"] == [1]
    assert groups["ohlc_conflict"]["indices"] == [0, 2]
    assert groups["ohlc_conflict"]["field"] == "high"
    assert set(q["warnings"]) == {"closes.invalid_ohlc", "closes.ohlc_conflict"}
    with engine.connect() as conn:
        out = chart(conn, SYMBOL, 1, DAY)
        assert out["items"][0]["conflict_fields"] == ["high"]
        assert out["items"][0]["bar"]["close"] == "20.0000"
        day = date.fromisoformat(DAY)
        assert coverage_gaps(conn, SYMBOL, day, day, NOW)["conflict_fields"] == {DAY: ["high"]}
