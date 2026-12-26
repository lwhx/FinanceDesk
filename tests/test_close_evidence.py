"""Closing evidence and exact, optional report volumes across both ingestion orders."""
import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from backend.archive import publish
from backend.db import market_daily, versions
from backend.market_data import MarketBatch, Symbol, ingest, chart
from backend.portfolio import LedgerError, archive_quantities, closes, verified_closes
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_archive import DAY, ORIGIN, engine
from test_market_data import META, quote
from test_reliable_reports import fixture_payload

SYMBOL = Symbol(market="SZ", code="000001")
KEY = ("SZ", "000001")


def report_volume(**values):
    payload = fixture_payload()
    payload["stock_daily"][0].update(values)
    return payload


def batch(volume, dry_run=True, close="20"):
    return MarketBatch(**META, prices=[quote(close=close, volume=volume)], dry_run=dry_run)


def test_intraday_evidence_cannot_claim_a_close_or_block_post_close_prices(engine):
    payload = report_volume()
    payload["data_sources"][0]["acquired_at"] = DAY + "T10:00:00+08:00"
    report = DailyReport.model_validate(payload)
    result = publish(engine, report, ORIGIN, require_clean=True)
    assert not result["success"] and result["error_code"] == "quality_review_required"
    assert "closes.invalid_close_time" in result["quality"]["warnings"]
    assert result["quality"]["statistics"]["closes"] == {"usable": 0, "total": 1}
    assert publish(engine, report, ORIGIN)["success"]
    assert ingest(engine, batch(321, dry_run=False, close="21"), "web")["status"] == "saved"
    with engine.connect() as conn:
        assert verified_closes(conn, payload, DAY) == ({KEY: {Decimal(21)}}, set())
        assert chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]["close"] == "21.0000"
        assert assess(payload, conn) == result["quality"]


def test_archive_volume_is_protected_in_preview_and_commit(engine):
    report = DailyReport.model_validate(report_volume(volume=321, volume_unit="股"))
    assert publish(engine, report, ORIGIN, require_clean=True)["success"]
    conflict = ingest(engine, batch(888), "web")
    assert conflict["price_conflicts"][0]["fields"] == ["volume"]
    assert "confirmation" not in conflict
    with pytest.raises(LedgerError, match="price_conflict"):
        ingest(engine, batch(888, dry_run=False), "web")
    with engine.connect() as conn:
        assert not conn.execute(select(market_daily)).first()
        bar = chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]
        assert bar["volume"] == 321
        assert bar["field_sources"]["volume"]["source_ids"] == ["example"]


@pytest.mark.parametrize("stamp,eligible", [
    (DAY + "T06:59:59Z", False), (DAY + "T07:00:00Z", True),
    (DAY + "T15:00:00+08:00", True), (DAY + "T21:00:00+08:00", False),
    (None, False), ("bad", False), (DAY + "T16:00:00", False),
])
def test_close_time_uses_shanghai_cutoff_and_actual_generation(stamp, eligible):
    data = report_volume()
    data["data_sources"][0]["acquired_at"] = stamp
    assert bool(closes(data, DAY)) is eligible
    assert ("closes.invalid_close_time" in assess(data)["warnings"]) is not eligible
    # A historical quote can be retrieved later, without changing its data date.
    data["generated_at"] = "2026-01-07T12:00:00+08:00"
    data["data_sources"][0]["acquired_at"] = "2026-01-07T11:00:00+08:00"
    assert closes(data, DAY) == {KEY: {Decimal(20)}}


def test_each_cited_source_must_qualify_but_holdings_count_is_independent():
    data = report_volume()
    data["data_sources"].append(dict(data["data_sources"][0], id="early", acquired_at=DAY + "T14:59:59+08:00"))
    data["data_quality"]["stock_daily"]["source_ids"].append("early")
    assert not closes(data, DAY)
    data["stock_daily"][0]["source_ids"] = ["example"]
    data["data_quality"]["portfolio_snapshot"] = dict(status="verified", source_ids=["early"])
    data["portfolio_snapshot"] = [dict(data["stock_daily"][0], quantity=17, source_ids=["early"], close=90)]
    assert closes(data, DAY) == {KEY: {Decimal(20)}}
    assert archive_quantities(data) == {KEY: 17}
    issue = assess(data)["exclusions"][0]
    assert (issue["field"], issue["section"], issue["missing_count"]) == (
        "data_sources.acquired_at", "portfolio_snapshot", 0)
    data["data_quality"]["stock_daily"]["status"] = "partial"
    data["stock_daily"][0].update(trade_date=DAY, verification_status="verified")
    assert closes(data, DAY) == {KEY: {Decimal(20)}}
    data["stock_daily"][0]["source_ids"] = ["early"]
    assert not closes(data, DAY)


@pytest.mark.parametrize("legacy", [True, False])
def test_correcting_only_the_time_can_create_a_revision_and_retries_stay_idempotent(engine, legacy):
    from backend.archive import _legacy_hash
    data = report_volume()
    data["data_sources"][0]["acquired_at"] = DAY + "T14:59:59+08:00"
    early = DailyReport.model_validate(data)
    assert publish(engine, early, ORIGIN)["version"] == 1
    if legacy:
        with engine.begin() as conn:
            conn.execute(versions.update().values(content_hash=_legacy_hash(data)))
    assert publish(engine, early, ORIGIN)["status"] == "duplicate"
    data.update(base_version=1, generated_at=DAY + "T21:00:00+08:00")
    data["data_sources"][0]["acquired_at"] = DAY + "T15:00:00+08:00"
    updated = publish(engine, DailyReport.model_validate(data), ORIGIN, require_clean=True)
    assert updated["status"] == "updated" and updated["version"] == 2
    data["data_sources"][0]["acquired_at"] = DAY + "T16:30:00+08:00"
    assert publish(engine, DailyReport.model_validate(data), ORIGIN)["status"] == "duplicate"
    assert publish(engine, early, ORIGIN)["version"] == 1


@pytest.mark.parametrize("fields,volume", [
    (dict(volume=0, volume_unit="份"), 0),
    (dict(volume=3, volume_unit="lots"), 300),
    (dict(volume="1.25", volume_unit="手", volume_shares=125), 125),
    (dict(volume="1.2345", volume_unit="万股"), 12345),
    (dict(volume_shares="1000000000000000"), 10**15),
])
def test_volume_units_are_exact_and_provenance_survives_merging(engine, fields, volume):
    data = report_volume(**fields)
    assert publish(engine, DailyReport.model_validate(data), ORIGIN, require_clean=True)["success"]
    assert ingest(engine, batch(volume, dry_run=False), "web")["status"] == "saved"
    with engine.connect() as conn:
        item = chart(conn, SYMBOL, 1, DAY)["items"][0]
        assert item["bar"]["volume"] == volume
        assert item["volume_sources"][1]["original_unit"] == fields.get("volume_unit", "shares")
        assert item["volume_sources"][1]["row_index"] == 0
        assert json.loads(conn.scalar(select(versions.c.payload))) == data
        assert not assess(data, conn)["warnings"]


@pytest.mark.parametrize("fields,problem", [
    (dict(volume=123), "invalid_volume_unit"),
    (dict(volume=12, volume_unit=[]), "invalid_volume_unit"),
    (dict(volume=12, volume_unit="手", lot_size=10), "invalid_volume_unit"),
    (dict(volume=True, volume_unit="股"), "invalid_volume"),
    (dict(volume="0.00001", volume_unit="万份"), "invalid_volume"),
    (dict(volume=-2, volume_unit="股"), "invalid_volume"),
    (dict(volume_shares=10**15+1), "invalid_volume"),
    (dict(volume=5, volume_unit="股", volume_shares=7), "volume_conflict"),
])
def test_ambiguous_volume_never_replaces_or_blocks_an_independent_close(engine, fields, problem):
    data = report_volume(**fields)
    report = DailyReport.model_validate(data)
    blocked = publish(engine, report, ORIGIN, require_clean=True)
    assert not blocked["success"] and "closes." + problem in blocked["quality"]["warnings"]
    assert blocked["quality"]["statistics"]["closes"]["usable"] == 1
    assert publish(engine, report, ORIGIN)["success"]
    with engine.connect() as conn:
        bar = chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]
        assert bar["volume"] is None and "volume" not in bar["field_sources"]
        assert bar["close"] == "20.0000"
    assert ingest(engine, batch(6, dry_run=False), "web")["status"] == "saved"


def test_volume_conflict_recheck_keeps_ohlc_and_warns_the_market_plan(engine):
    from backend.market_batches import BackfillPlan, plan
    assert ingest(engine, batch(600, dry_run=False), "web")["status"] == "saved"
    data = report_volume(volume=7, volume_unit="手", open=19, high=21, low=18)
    report = DailyReport.model_validate(data)
    for preview in [False, True]:
        blocked = publish(engine, report, ORIGIN, dry_run=preview, require_clean=True)
        assert not blocked["success"] and blocked["quality"]["warnings"] == ["closes.supplement_conflict"]
        assert blocked["quality"]["exclusions"][0]["field"] == "volume"
    assert publish(engine, report, ORIGIN)["success"]
    with engine.connect() as conn:
        assert assess(data, conn) == blocked["quality"]
        result = chart(conn, SYMBOL, 1, DAY)
        assert result["volume_conflicts"] == [DAY] and not result["conflicts"]
        bar = result["items"][0]["bar"]
        assert bar["volume"] is None and bar["open"] == "19.0000" and bar["close"] == "20.0000"
        assert "volume" not in bar["field_sources"]
        q = BackfillPlan(start_date=DAY, end_date=DAY, symbols=[SYMBOL])
        output = plan(conn, q, include_portfolio=False)
        assert output["conflicts"] == 1 and output["next_step"] == "review_conflicts"
        assert output["symbols"][0]["volume_conflict"] == [DAY]
        assert output["symbols"][0]["complete"] == 1


def test_volume_conflict_within_a_report_never_selects_the_first_or_last_value(engine):
    data = report_volume(volume=7, volume_unit="手")
    data["stock_daily"].append(dict(data["stock_daily"][0], volume=6))
    report = DailyReport.model_validate(data)
    check = publish(engine, report, ORIGIN, require_clean=True)
    assert check["quality"]["exclusions"][0]["indices"] == [0, 1]
    assert check["quality"]["warnings"] == ["closes.volume_conflict"]
    assert publish(engine, report, ORIGIN)["success"]
    with engine.connect() as conn:
        item = chart(conn, SYMBOL, 1, DAY)["items"][0]
        assert item["bar"]["volume"] is None
        assert [r["row_index"] for r in item["volume_sources"]] == [0, 1]


def test_supplement_diagnostic_points_to_the_supplied_volume_alias(engine):
    ingest(engine, batch(500, dry_run=False), "web")
    with engine.connect() as conn:
        item = assess(report_volume(volume_shares=501), conn)["exclusions"][0]
        assert item["field"] == "volume_shares" and item["missing_count"] == 0


def test_multi_source_quote_keeps_provider_and_time_per_reference(engine):
    data = report_volume(volume_shares=2)
    data["data_sources"].append(dict(data["data_sources"][0], id="second", provider="second-provider"))
    data["data_quality"]["stock_daily"]["source_ids"].append("second")
    assert publish(engine, DailyReport.model_validate(data), ORIGIN, require_clean=True)["success"]
    with engine.connect() as conn:
        bar = chart(conn, SYMBOL, 1, DAY)["items"][0]["bar"]
        for key in ["close", "volume"]:
            refs = bar["field_sources"][key]["contributors"]
            assert [r["id"] for r in refs] == ["example", "second"]
            assert refs[1]["provider"] == "second-provider"
            assert refs[1]["acquired_at"] == DAY + "T20:00:00+08:00"
