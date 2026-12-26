"""Version 1.1.5 cross-source consistency and partial candle regression cases."""
import json
import sqlite3

import pytest
from sqlalchemy import select, func

from backend.archive import publish
from backend.db import market_daily, logs, versions, make_engine
from backend.market_data import History, MarketBatch, Symbol, chart, ingest, history
from backend.portfolio import LedgerError, closes
from backend.report_quality import assess
from backend.webdav_backup import check_database

from test_archive import ORIGIN, DAY, engine
from test_market_data import META, quote
from test_observations import db, daily, save, D1, D2
from test_oauth import web
from test_unified_migration import _run_alembic


def batch(*quotes, provider="fixture", dry_run=True, **kwargs):
    return MarketBatch(**{**META, "provider": provider}, prices=list(quotes), dry_run=dry_run, **kwargs)


def test_demonstrated_archive_price_is_protected_under_write_lock(db):
    first = quote(D1, close="12")
    second = quote(D2, close="13")
    # A report arrived between the non-writing preview and commit.
    preview = ingest(db, batch(first, second), "web")
    assert preview["prices_added"] == 2
    save(db, daily(D1, "10"))
    disputed = ingest(db, batch(first, second), "web")
    assert disputed["price_conflict_count"] == 1 and "confirmation" not in disputed
    assert disputed["price_conflicts"] == [
        {"source": "report", "market": "SZ", "code": "000001",
         "trade_date": D1.isoformat(), "fields": ["close"]}]
    assert "10.0000" not in json.dumps(disputed)
    for confirmation in (preview["confirmation"], None):
        with pytest.raises(LedgerError, match="price_conflict"):
            ingest(db, batch(first, second, dry_run=False, confirmation=confirmation), "web")
    with db.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(market_daily)) == 0
        assert chart(conn, Symbol(market="SZ", code="000001"), 2, D1.isoformat())["items"][-1]["bar"]["close"] == "10.0000"


def test_snapshot_and_daily_bar_conflicts_are_both_checked(db):
    save(db, daily(D1, None, extra_price="10"))
    draft = daily(D2, "12")
    draft.stock_daily[0].update(open=11, high=14, low=10)
    save(db, draft)
    result = ingest(db, batch(quote(D1), quote(D2, open="12", high="13", low="10")), "web")
    assert [i["fields"] for i in result["price_conflicts"]] == [["close"], ["open", "high"]]
    same = ingest(db, batch(quote(D2, volume=100), dry_run=False), "web")
    assert same["status"] == "saved"
    with db.connect() as conn:
        bar = chart(conn, Symbol(market="SZ", code="000001"), 1, D2.isoformat())["items"][0]["bar"]
    assert bar["field_sources"]["volume"]["provider"] == "fixture"
    assert bar["field_sources"]["high"]["source_ids"] == ["example"]
    assert bar["field_sources"]["high"]["section"] == "stock_daily"


def test_reverse_conflict_strict_block_and_non_strict_recheck(web, engine):
    from datetime import date
    ingest(engine, batch(quote(), dry_run=False), "web")
    draft = daily(date.fromisoformat(DAY), "11")
    for dry_run in (False, True):
        blocked = publish(engine, draft, ORIGIN, dry_run=dry_run, require_clean=True)
        assert not blocked["success"] and blocked["error_code"] == "quality_review_required"
        assert "closes.supplement_conflict" in blocked["quality"]["warnings"]
        assert blocked["quality"]["statistics"]["closes"]["usable"] == 0
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(logs)) == 0
        assert conn.scalar(select(func.count()).select_from(versions)) == 0
    assert publish(engine, draft, ORIGIN)["success"]
    quality = web.get("/api/v1/report-recheck").json()["items"][0]["quality"]
    assert quality == web.get("/api/v1/reports/" + DAY).json()["quality"] == blocked["quality"]
    assert quality["exclusions"][0]["reason"] == "supplement_conflict"
    assert quality["exclusions"][0]["field"] == "close"
    assert "12.0000" not in json.dumps(quality)
    # A test upload must be independent of the live prices.
    draft.is_test = True
    assert publish(engine, draft, ORIGIN, dry_run=True, require_clean=True)["success"]


@pytest.mark.parametrize("input_fields,problem", [
    (dict(open=15, high=1, low=16), "invalid_ohlc"),
    (dict(open=8, high=13, low=9), "invalid_ohlc"),
    (dict(open=11, high=13, low=10.5), "invalid_ohlc"),
    (dict(open="n/a", high=13, low=9), "invalid_ohlc"),
    (dict(open=10), "incomplete_ohlc"),
    (dict(open=10, high=11, low=None), "incomplete_ohlc"),
])
def test_invalid_candles_never_silently_turn_into_usable_closes(db, input_fields, problem):
    draft = daily(D1, "10")
    draft.stock_daily[0].update(input_fields)
    payload = draft.model_dump(mode="json")
    quality = assess(payload)
    assert quality["exclusions"][0]["reason"] == problem
    assert quality["exclusions"][0]["missing_count"] == int(problem == "incomplete_ohlc")
    assert not closes(payload, D1.isoformat())
    assert publish(db, draft, ORIGIN, require_clean=True)["error_code"] == "quality_review_required"
    save(db, draft)
    with db.connect() as conn:
        bar = chart(conn, Symbol(market="SZ", code="000001"), 1, D1.isoformat())["items"][0]
    assert bar["bar"] is None


def test_price_source_per_field_and_conflict_preview(engine):
    ingest(engine, batch(quote(open="11", high="13", low="9"), provider="A", dry_run=False), "web")
    ingest(engine, batch(quote(volume=0), provider="B", dry_run=False), "web")
    out = ingest(engine, batch(quote(volume=1, close="13"), provider="C"), "web")
    assert out["price_conflicts"][0]["fields"] == ["close", "volume"]
    assert out["price_conflicts"][0]["source"] == "supplement"
    with engine.connect() as conn:
        result = history(conn, History(market="SZ", code="000001"))["items"][0]
    assert result["provider"] == "A" and result["volume"] == 0
    assert {field: src["provider"] for field, src in result["field_sources"].items()} == {
        "open": "A", "high": "A", "low": "A", "close": "A", "volume": "B"}
    assert "actor" not in json.dumps(result)


def test_upgrade_retains_existing_rows_with_legacy_provenance(tmp_path):
    path = tmp_path / "old.sqlite3"
    _run_alembic(path, "0015_publication_center")
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO trading_calendar(trade_date,is_open) VALUES (?,1)", (DAY,))
        conn.execute("""INSERT INTO market_daily(market,code,trade_date,close,provider,tool,acquired_at,actor)
          VALUES ('SZ','000001',?,'12.0000','legacy','test',?,'web')""", (DAY, META["acquired_at"]))
        assert check_database(conn) == "0015_publication_center"
    _run_alembic(path, "head")
    with sqlite3.connect(path) as conn:
        assert check_database(conn) == "0018_oauth_access_scope"
    engine = make_engine(path)
    try:
        ingest(engine, batch(quote(volume=42), provider="new", dry_run=False), "web")
        with engine.connect() as conn:
            row = history(conn, History(market="SZ", code="000001"))["items"][0]
        assert row["field_sources"]["close"]["legacy"] is True
        assert row["field_sources"]["volume"]["provider"] == "new"
        assert row["close"] == "12.0000"
    finally:
        engine.dispose()


def test_mcp_strict_rechecks_supplement_and_does_not_log_or_notify(engine, web):
    from datetime import date
    from test_mcp_portfolio import bearer, rpc
    from backend.db import publication_deliveries

    token = bearer(engine, "reports.write")
    draft = daily(date.fromisoformat(DAY), "11").model_dump(mode="json")
    result = rpc(web, token, "publish_daily_report", report=draft, dry_run=True, require_clean=True)
    assert result["success"]
    ingest(engine, batch(quote(), dry_run=False), "web")
    rejected = rpc(web, token, "publish_daily_report", report=draft, require_clean=True)
    assert rejected["error_code"] == "quality_review_required"
    assert "closes.supplement_conflict" in rejected["quality"]["warnings"]
    with engine.connect() as conn:
        for table in (publication_deliveries, logs, versions):
            assert not conn.execute(select(table)).first()


def test_strict_flags_two_different_candles_with_same_usable_close(db):
    draft = daily(D1, "12")
    draft.stock_daily[0].update(open=11, high=13, low=10)
    draft.stock_daily.append({**draft.stock_daily[0], "high": 14})
    blocked = publish(db, draft, ORIGIN, require_clean=True)
    assert blocked["error_code"] == "quality_review_required"
    assert blocked["quality"]["statistics"]["closes"]["usable"] == 1
    item = blocked["quality"]["exclusions"][0]
    assert item["reason"] == "ohlc_conflict" and item["field"] == "high" and item["indices"] == [0, 1]
    assert blocked["quality"]["warnings"] == ["closes.ohlc_conflict"]
