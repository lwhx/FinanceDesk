"""Time-bounded statistical evidence, calendar rechecks and field-level candle conflicts."""

import pytest
from sqlalchemy import select

from backend import archive
from backend.db import calendar, versions
from backend.market_batches import plan
from backend.market_data import chart
from backend.portfolio import LedgerError, snapshot_history
from backend.portfolio_sync import from_report
from backend.report_notifications import market_lines
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_117_market import post, scope
from test_archive import DAY, engine
from test_close_evidence import SYMBOL, report_volume
from test_mcp_portfolio import bearer, rpc
from test_oauth import web
from test_reliable_reports import period
from test_row_targets import example


def timed_section(section):
    data = example()["report"]
    data["is_test"] = False
    data["data_sources"].append(dict(data["data_sources"][0], id="late",
                                     acquired_at="2099-12-31T20:30:00+08:00"))
    data["data_quality"][section]["source_ids"] = ["late"]
    if isinstance(data[section], list):
        data[section][0]["source_ids"] = ["late"]
    return data


@pytest.mark.parametrize("section", ["market_indices", "sector_rankings", "market_funds",
                                     "market_sentiment", "portfolio_snapshot", "dragon_tiger_list"])
def test_late_source_withheld_and_time_only_revision(engine, web, section):
    data = timed_section(section)
    for preview in (True, False):
        blocked = post(engine, data, require_clean=True, dry_run=preview)
        assert not blocked["success"]
        assert section + ".invalid_source_time" in blocked["quality"]["warnings"]
        issue = next(item for item in blocked["quality"]["exclusions"] if item["reason"] == "invalid_source_time")
        assert issue["indices"] == [0] and issue["field"] == "data_sources.acquired_at"
    saved = post(engine, data)
    assert saved["success"] and saved["version"] == 1
    quality = saved["quality"]
    assert web.get("/api/v1/report-recheck").json()["items"][0]["quality"] == quality
    summary = period(engine)
    daily = summary["daily"][0]
    lines = "".join(market_lines(data, DAY))
    if section in ("market_indices", "sector_rankings"):
        assert quality["statistics"][section] == dict(total=1, usable=0)
        assert not summary["indices" if section == "market_indices" else "sectors"]["items"]
        assert ("指数" if section == "market_indices" else "板块") not in lines
    elif section == "market_funds":
        assert not quality["statistics"]["turnover"] and not quality["statistics"]["net_inflow"]
        assert daily["funds"]["turnover_cny"] is None and "成交额" not in lines
    elif section == "market_sentiment":
        assert daily["sentiment"]["advance_count"] is None
    elif section == "portfolio_snapshot":
        assert daily["portfolio"]["positions"] is None and snapshot_history(engine)[0]["positions"] is None
        with engine.connect() as conn, pytest.raises(LedgerError, match="verified_snapshot_required"):
            from_report(conn, DAY)
    else:
        assert not summary["dragon_tiger"]["covered_days"]
    # New timing evidence may correct the result, even if prices and business fields are unchanged.
    data.update(generated_at=DAY + "T20:31:00+08:00", base_version=1)
    data["data_sources"][-1]["acquired_at"] = DAY + "T15:00:00+08:00"
    fixed = post(engine, data, require_clean=True)
    assert fixed["status"] == "updated" and fixed["version"] == 2
    data["data_sources"][-1]["acquired_at"] = DAY + "T16:01:00+08:00"
    assert post(engine, data)["status"] == "duplicate"
    assert web.get("/api/v1/reports/" + DAY + "?version=1").json()["quality"] == quality


@pytest.mark.parametrize("legacy_format", ["115", "116", "117"])
def test_historical_hash_remains_idempotent_but_does_not_hide_a_repair(engine, legacy_format):
    data = timed_section("market_funds")
    assert post(engine, data)["success"]
    normalized = DailyReport.model_validate(data).model_dump(mode="json")
    old = archive._legacy_hash(normalized)
    if legacy_format != "115":
        old = archive._quote_hash(normalized, old, saved_at=None if legacy_format == "116" else archive.now())
    with engine.begin() as conn:
        conn.execute(versions.update().values(content_hash=old))
    assert post(engine, data)["status"] == "duplicate"
    data.update(generated_at=DAY + "T20:31:00+08:00", base_version=1)
    data["data_sources"][-1]["acquired_at"] = DAY + "T10:00:00+08:00"
    assert post(engine, data, require_clean=True)["version"] == 2


@pytest.mark.parametrize("session", ["post_market", "intraday", "pre_market"])
def test_utc_retry_cannot_mature_after_original_write(engine, monkeypatch, session):
    data = report_volume()
    data["report_type"] = session
    data["data_sources"][0]["acquired_at"] = DAY + "T20:25:00+08:00"
    monkeypatch.setattr(archive, "now", lambda: DAY + "T20:10:00+08:00")
    saved = post(engine, data)
    monkeypatch.setattr(archive, "now", lambda: DAY + "T21:00:00+08:00")
    data.update(generated_at=DAY + "T12:30:00Z", base_version=1)
    data["data_sources"][0]["acquired_at"] = DAY + "T12:25:00Z"
    assert post(engine, data, require_clean=True)["error_code"] == "quality_review_required"
    retry = post(engine, data)
    assert retry["status"] == "duplicate" and retry["quality"] == saved["quality"]
    assert not retry["quality"]["statistics"]["turnover"]
    if session == "post_market":
        assert period(engine)["daily"][0]["funds"]["turnover_cny"] is None
    data.update(generated_at=DAY + "T20:09:00+08:00")
    data["data_sources"][0]["acquired_at"] = DAY + "T20:08:00+08:00"
    assert post(engine, data, require_clean=True)["version"] == 2


def test_early_source_can_establish_holdings_and_same_day_series_without_a_close():
    data = example()["report"]
    data["data_sources"][0]["acquired_at"] = DAY + "T06:59:59Z"
    quality = assess(data)
    assert quality["statistics"]["turnover"] and quality["statistics"]["market_indices"]["usable"] == 1
    assert quality["statistics"]["closes"]["usable"] == 0
    assert "portfolio_snapshot.invalid" not in quality["warnings"]
    data["data_sources"][0]["acquired_at"] = DAY + "T14:00:00"
    assert "market_indices.invalid_source_time" in assess(data)["warnings"]


@pytest.mark.parametrize("reason", ["calendar_closed", "calendar_unknown"])
def test_calendar_correction_affects_history_without_overwriting_archived_evidence(engine, web, reason):
    data = example()["report"]
    data["is_test"] = False
    saved = post(engine, data, require_clean=True)
    pin = web.get("/api/v1/report-recheck/index").json()["snapshot"]
    with engine.begin() as conn:
        original = conn.scalar(select(versions.c.payload))
        conn.execute(calendar.delete() if reason == "calendar_unknown" else calendar.update().values(is_open=0))
    assert web.get("/api/v1/report-recheck", params={"snapshot": pin}).status_code == 409
    quality = web.get("/api/v1/report-recheck").json()["items"][0]["quality"]
    assert post(engine, data)["quality"] == quality
    assert quality == web.get("/api/v1/reports/" + DAY).json()["quality"]
    assert "calendar." + reason in quality["warnings"]
    assert not quality["statistics"]["turnover"]
    for section in ("market_indices", "sector_rankings", "closes"):
        assert quality["statistics"][section] == dict(total=1, usable=0)
    via_mcp = rpc(web, bearer(engine, "reports.read", "portfolio.read"), "get_data_quality", trade_date=DAY)
    assert via_mcp["statistics"] == quality["statistics"]
    assert period(engine)["coverage"]["excluded_reports"][0]["reason"] == reason
    with engine.begin() as conn:
        assert not chart(conn, SYMBOL, 1, DAY)["items"]
        assert conn.scalar(select(versions.c.payload)) == original
        conn.execute(calendar.delete())
        conn.execute(calendar.insert().values(trade_date=DAY, is_open=1))
    assert web.get("/api/v1/reports/" + DAY).json()["quality"] == saved["quality"]


@pytest.mark.parametrize("conflicting", [dict(high=22), dict(open=20, low=17), dict(close=19, high=22)])
def test_candle_conflict_is_field_specific_and_does_not_erase_unanimous_close(engine, conflicting):
    data = report_volume(open=19, high=21, low=18, volume_shares=17)
    data["stock_daily"].append(dict(data["stock_daily"][0], **conflicting))
    quality = post(engine, data)["quality"]
    with engine.connect() as conn:
        out = chart(conn, SYMBOL, 1, DAY)
        row = out["items"][0]
        assert set(row["conflict_fields"]) == set(conflicting) and out["conflicts"] == [DAY]
        task = plan(conn, scope(), include_portfolio=False)
        assert task["symbols"][0]["conflict_fields"][DAY] == row["conflict_fields"]
        assert task["conflicts"] == 1 and task["complete"] == 0
    if "close" in conflicting:
        assert row["bar"] is None and quality["statistics"]["closes"]["usable"] == 0
        assert "close" in out["latest_excluded"]["conflict_fields"]
    else:
        assert out["latest_excluded"] is None and quality["statistics"]["closes"]["usable"] == 1
        bar = row["bar"]
        assert bar["close"] == "20.0000" and bar["volume"] == 17
        for field in ("open", "high", "low"):
            assert bar[field] is None and field not in bar["field_sources"]
