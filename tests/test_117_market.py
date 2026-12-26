"""Fixed-time close evidence, conflict visibility, and consistent Web/MCP repair status."""
from datetime import datetime
import json

import pytest
from sqlalchemy import select, update

from backend import archive, market_batches, market_tasks, scheduled_reports
from backend.archive import publish
from backend.db import calendar, versions
from backend.market_batches import BackfillPlan, plan
from backend.market_data import chart, ingest, MarketBatch
from backend.observations import PriceIndex
from backend.portfolio import add_trade, portfolio, closes
from backend.schemas import DailyReport, SH

from test_archive import DAY, ORIGIN, engine
from test_close_evidence import KEY, SYMBOL, batch, report_volume
from test_market_data import META, quote
from test_mcp_portfolio import rpc, bearer
from test_oauth import HEAD, web
from test_portfolio import trade
from test_reliable_reports import login
from test_scheduled_reports import web as scheduled_web, queue, draft, DUE, row


def scope():
    return BackfillPlan(start_date=DAY, end_date=DAY, symbols=[SYMBOL])


def post(engine, data, **kw):
    return publish(engine, DailyReport.model_validate(data), ORIGIN, **kw)


@pytest.mark.parametrize("future_source", [False, True])
def test_future_generation_never_matures_in_place(engine, web, monkeypatch, future_source):
    # The database saw the report before its declared generation time. All the
    # timestamps have elapsed by the time these reads run.
    monkeypatch.setattr(archive, "now", lambda: DAY + "T20:10:00+08:00")
    data = report_volume()
    if future_source:
        data["data_sources"][0]["acquired_at"] = DAY + "T20:25:00+08:00"
    for preview in (True, False):
        blocked = post(engine, data, require_clean=True, dry_run=preview)
        assert blocked["error_code"] == "quality_review_required"
    saved = post(engine, data)
    assert saved["success"]
    assert "closes.invalid_close_time" in saved["quality"]["warnings"]
    monkeypatch.setattr(archive, "now", lambda: DAY + "T21:00:00+08:00")
    with engine.connect() as conn:
        result = chart(conn, SYMBOL, 1, DAY)
        assert result["items"][0]["bar"] is None
        assert result["latest_excluded"]["reasons"] == ["invalid_close_time"]
        assert PriceIndex(conn).get(datetime.fromisoformat(DAY).date(), KEY)[1] == "price_missing"
    assert web.get("/api/v1/reports/" + DAY).json()["quality"] == saved["quality"]
    assert web.get("/api/v1/report-recheck").json()["items"][0]["quality"] == saved["quality"]
    via_mcp = rpc(web, bearer(engine, "reports.read", "portfolio.read"), "get_data_quality", trade_date=DAY)
    assert "closes.invalid_close_time" in via_mcp["warnings"]
    assert not ingest(engine, batch(321, close="21"), "web")["price_conflicts"]
    add_trade(engine, trade())
    assert portfolio(engine, DAY)["totals"]["market_value_cny"] is None
    assert portfolio(engine, DAY, 1)["totals"]["market_value_cny"] is None
    retry = post(engine, data)
    assert retry["status"] == "duplicate" and retry["quality"] == saved["quality"]
    assert post(engine, data, require_clean=True)["error_code"] == "quality_review_required"
    data.update(generated_at=DAY + "T20:45:00+08:00", base_version=1)
    assert post(engine, data, require_clean=True)["status"] == "updated"
    assert portfolio(engine, DAY)["totals"]["market_value_cny"] == "2000.00"
    assert portfolio(engine, DAY, 1)["totals"]["market_value_cny"] is None


@pytest.mark.parametrize("previous", ["115", "116", "117"])
def test_correction_of_future_time_with_same_price_makes_a_real_revision(engine, monkeypatch, previous):
    monkeypatch.setattr(archive, "now", lambda: DAY + "T20:10:00+08:00")
    data = report_volume()
    data["data_sources"][0]["acquired_at"] = DAY + "T20:25:00+08:00"
    assert post(engine, data)["version"] == 1
    if previous != "117":
        legacy = archive._legacy_hash(data)
        saved_hash = legacy if previous == "115" else archive._quote_hash(data, legacy)
        with engine.begin() as conn:
            conn.execute(versions.update().values(content_hash=saved_hash))
    assert post(engine, data)["status"] == "duplicate"
    with engine.connect() as conn:
        assert chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"] is None
    data["generated_at"] = DAY + "T20:08:00+08:00"
    data["data_sources"][0]["acquired_at"] = DAY + "T20:07:00+08:00"
    assert post(engine, data)["error_code"] == "base_version_mismatch"
    data["base_version"] = 1
    result = post(engine, data, require_clean=True)
    assert result["status"] == "updated" and result["version"] == 2
    assert post(engine, data)["status"] == "duplicate"
    data["generated_at"] = DAY + "T20:06:00+08:00"
    data["data_sources"][0]["acquired_at"] = DAY + "T20:05:00+08:00"
    data["stock_daily"][0]["close"] = 22
    data["base_version"] = 2
    assert post(engine, data)["error_code"] == "stale_generation"
    with engine.connect() as conn:
        assert chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]["version"] == 2
        original = conn.scalar(select(versions.c.payload).where(versions.c.version == 1))
        assert json.loads(original)["generated_at"] == DAY + "T20:30:00+08:00"


@pytest.mark.parametrize("supplement", [False, True])
def test_inline_conflict_survives_chart_and_repair_even_with_all_prices(engine, supplement):
    data = report_volume(volume=5, volume_unit="股", volume_shares=7, open=19, high=21, low=18)
    if supplement:
        ingest(engine, batch(6, dry_run=False), "web")
    assert "closes.volume_conflict" in post(engine, data)["quality"]["warnings"]
    with engine.connect() as conn:
        result = chart(conn, SYMBOL, 1, DAY)
        assert result["volume_conflicts"] == [DAY] and result["conflicts"] == []
        bar = result["items"][0]["bar"]
        assert bar["close"] == "20.0000" and bar["volume"] is None
        for include_portfolio in (True, False):
            status = plan(conn, scope(), include_portfolio=include_portfolio)
            assert status["conflicts"] == 1 and status["next_step"] == "review_conflicts"
            assert status["total"] == status["complete"] == 1


@pytest.mark.parametrize("opened,expected", [(True, "await_close"), (False, "no_sessions")])
def test_mcp_backfill_never_claims_completion_early(engine, web, monkeypatch, opened, expected):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 5, 14, 59, 59, tzinfo=SH)
    monkeypatch.setattr(market_batches, "datetime", Clock)
    monkeypatch.setattr(market_tasks, "datetime", Clock)
    with engine.begin() as conn:
        conn.execute(update(calendar).values(is_open=int(opened)))
    result = rpc(web, bearer(engine, "market.read", "research.read"),
                 "get_market_backfill_plan", **scope().model_dump(mode="json"))
    assert result["next_step"] == expected
    assert result["waiting"] is opened and result["total"] == 0
    path = "/api/v1/market/tasks"
    assert web.post(path, headers=HEAD, json=scope().model_dump(mode="json")).is_success
    status = web.get(path+"/1").json()
    for key in ("waiting", "total", "complete", "next_step"):
        assert status[key] == result[key]


def test_latest_rejection_is_scoped_and_omits_values_and_private_rows(engine):
    data = report_volume(close="777777", price_basis="adjusted")
    data["stock_daily"].append(dict(data["stock_daily"][0], code="000002", price_basis="unadjusted", close=0))
    data["portfolio_snapshot"] = [dict(data["stock_daily"][0], price_basis="unadjusted", quantity=4)]
    data["data_quality"]["portfolio_snapshot"] = {"status": "partial", "source_ids": []}
    assert post(engine, data)["success"]
    with engine.connect() as conn:
        scoped = chart(conn, SYMBOL, 1, DAY, include_portfolio=False)
        assert scoped["latest_excluded"] == {"trade_date": DAY, "version": 1, "reasons": ["invalid_basis"]}
        assert "777777" not in str(scoped) and "quantity" not in str(scoped)
        all_reasons = chart(conn, SYMBOL, 1, DAY)["latest_excluded"]["reasons"]
        assert "unverified" in all_reasons and "invalid_close" not in all_reasons
        assert not chart(conn, SYMBOL, 1, "2025-12-31").get("latest_excluded")
    ingest(engine, batch(6, dry_run=False), "web")
    with engine.connect() as conn:
        # The independent approved source fills the chart, so no stale-data warning.
        assert not chart(conn, SYMBOL, 1, DAY).get("latest_excluded")


def test_scheduler_uses_actual_archive_time_not_earlier_preview(engine, scheduled_web, monkeypatch):
    login(scheduled_web)
    monkeypatch.setattr(archive, "now", lambda: DAY + "T20:50:00+08:00")
    data = report_volume()
    data["generated_at"] = DAY + "T20:58:00+08:00"
    data["data_sources"][0]["acquired_at"] = DAY + "T20:57:00+08:00"
    assert "closes.invalid_close_time" in post(engine, data, dry_run=True)["quality"]["warnings"]
    key = queue(scheduled_web, {**draft(), "report": data})
    monkeypatch.setattr(archive, "now", lambda: DAY + "T21:00:00+08:00")
    assert scheduled_reports.ScheduleWorker(scheduled_web.app.state.ctx).tick(DUE)
    assert row(engine, key).version == 1
    with engine.connect() as conn:
        assert chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]["close"] == "20.0000"


def test_current_clock_and_historical_source_day_are_also_bounds():
    data = report_volume()
    data["generated_at"] = "2099-12-31T20:30:00+08:00"
    assert not closes(data, DAY, saved_at="2099-12-31T21:00:00+08:00")
    data = report_volume()
    assert not closes(data, DAY, saved_at="malformed")
    data["data_sources"][0]["data_date"] = "2026-01-06"
    assert not closes(data, DAY, saved_at=DAY + "T20:30:00+08:00")


def test_latest_exclusion_only_when_displayed_close_is_older(engine, web):
    assert post(engine, report_volume(price_basis="adjusted"))["success"]
    older, newer = "2026-01-02", "2026-01-06"
    with engine.begin() as conn:
        conn.execute(calendar.insert(), [dict(trade_date=day, is_open=1) for day in (older, newer)])
    ingest(engine, MarketBatch(**META, prices=[quote(older)], dry_run=False), "web")
    url = "/api/v1/market/chart?market=SZ&code=000001&end_date=" + newer
    data = web.get(url).json()
    assert data["latest_excluded"]["trade_date"] == DAY
    assert data["items"][0]["bar"] and not data["items"][1]["bar"]
    ingest(engine, MarketBatch(**META, prices=[quote(newer)], dry_run=False), "web")
    assert web.get(url).json()["latest_excluded"] is None
