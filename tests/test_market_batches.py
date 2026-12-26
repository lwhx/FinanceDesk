"""The same permission-filtered tools must work through both MCP transports."""
from contextlib import nullcontext
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend import __version__
from backend.db import calendar, market_daily
from backend.mcp_permissions import SCOPES
from mcp_server import main as standalone
from test_archive import DAY, TOKEN, engine
from test_market_data import META
from test_mcp_portfolio import bearer, rpc
from test_oauth import BASE, HEAD, web
from test_recheck import snapshot
from test_reliable_reports import fixture_payload

PLAN, CALENDAR, PRICE = "get_market_backfill_plan", "sync_trading_calendar", "sync_price_history"
STOCK = dict(market="SZ", code="000001")
FUND = dict(market="SH", code="588710")
BAR = dict(trade_date=DAY, close="12", open="11", high="13", low="10", volume=123)
PRICES = dict(**META, series=[dict(**s, price_basis="unadjusted", bars=[BAR]) for s in [STOCK, FUND]])
DAYS = dict(**META, sessions=[dict(trade_date="2026-01-04", is_open=False), dict(trade_date=DAY, is_open=False)])


def test_catalog_matches_scopes_without_leaking_identity(web, engine):
    all_scopes = bearer(engine, *SCOPES)
    full = rpc(web, all_scopes)
    path = "/api/v1/settings/mcp/catalog"
    catalog = web.get(path)
    assert catalog.json()["version"] == __version__ and all_scopes not in catalog.text
    assert {t["name"]: t["parameters"] for t in catalog.json()["tools"]} == {
        k: list(v["inputSchema"]["properties"]) for k, v in full.items()}
    from backend.schemas import DailyReport
    expected = DailyReport.model_json_schema()["properties"]
    types = json.loads((Path(__file__).parents[1] / "frontend/src/publicationTypes.json").read_text())
    assert {p[7:] for p in types if p.startswith("report.") and "." not in p[7:] and "[" not in p} == set(expected)
    assert catalog.json()["publication_schema"] == {"types": types,
        "fields": list(expected), "report_types": expected["report_type"]["enum"], "test_flag": True}
    contract = json.loads((Path(__file__).parents[1] / "frontend/src/mcpContract.json").read_text())
    assert len(contract) == len(full) == 20
    assert sorted(contract, key=lambda t: t["name"]) == sorted(catalog.json()["tools"], key=lambda t: t["name"])
    assert set(rpc(web, bearer(engine, "reports.write"))) == {"publish_daily_report"}
    assert PLAN not in rpc(web, bearer(engine, "market.read"))
    assert PLAN not in rpc(web, bearer(engine, "research.read"))
    assert PLAN in rpc(web, bearer(engine, "research.read", "market.read"))
    assert PRICE not in rpc(web, bearer(engine, "reports.write", "market.read"))
    web.cookies.clear()
    assert web.get(path).status_code == 401


@pytest.mark.parametrize("bridge", [False, True])
def test_batch_cycle_and_strict_cross_source_check(web, engine, monkeypatch, bridge):
    token = bearer(engine, "reports.write", "research.read", "market.read", "market.sync")
    gateway = nullcontext(web)
    if bridge:
        original = httpx.AsyncClient
        monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **kw:
                            original(transport=httpx.ASGITransport(app=web.app), **kw))
        gateway = TestClient(standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer=""))
    with gateway as mcp:
        def call(name, **params):
            return rpc(mcp, token, name, **params)
        query = dict(start_date="2026-01-04", end_date=DAY, symbols=[STOCK, FUND])
        plan = call(PLAN, **query)
        assert plan["calendar_missing"] == ["2026-01-04"] and plan["next_step"] == CALENDAR
        assert plan["quotes_needed"] == 2
        assert call(CALENDAR, **DAYS, dry_run=False)["error_code"] == "preview_required"
        cal = call(CALENDAR, **DAYS)
        assert cal["calendar_conflicts"] == [DAY] and cal["calendar_added"] == 1
        assert call(CALENDAR, **DAYS, confirmation=cal["confirmation"], dry_run=False)["status"] == "saved"
        assert call(PLAN, **query)["next_step"] == PRICE
        preview = call(PRICE, **PRICES)
        assert preview["prices_added"] == 2
        assert call(PRICE, **PRICES, dry_run=False)["error_code"] == "preview_required"
        assert call(PRICE, **PRICES, confirmation=cal["confirmation"], dry_run=False)["error_code"] == "market_preview_changed"
        with engine.connect() as conn:
            assert not conn.execute(select(market_daily)).first()
        saved = call(PRICE, **PRICES, confirmation=preview["confirmation"], dry_run=False)
        assert saved["status"] == "saved" and saved["prices_added"] == 2
        assert call(PLAN, **query)["next_step"] == "complete"
        assert call(PRICE, **PRICES)["prices_unchanged"] == 2
        before = snapshot(engine)
        for dry_run in (True, False):
            r = call("publish_daily_report", report=fixture_payload(), require_clean=True, dry_run=dry_run)
            assert r["error_code"] == "quality_review_required"
            assert "closes.supplement_conflict" in r["quality"]["warnings"]
            assert snapshot(engine) == before


def test_calendar_web_preview_is_sparse_and_immutable(web, engine):
    path = "/api/v1/market/calendar/sync"
    data = {**META, "sessions": [{"trade_date": "2026-01-01", "is_open": False},
                                 {"trade_date": "2026-01-03", "is_open": False}]}
    assert web.post(path, json=data).status_code == 403
    assert web.post(path, json={**data, "dry_run": False}, headers=HEAD).status_code == 422
    preview = web.post(path, json=data, headers=HEAD).json()
    assert preview["calendar_added"] == 2
    assert web.post(path, json={**data, "dry_run": False, "confirmation": preview["confirmation"]},
                    headers=HEAD).json()["status"] == "saved"
    with engine.connect() as conn:
        assert dict(conn.execute(select(calendar)).all()) == {"2026-01-01": 0, "2026-01-03": 0, DAY: 1}
    url = "/api/v1/market/calendar/gaps"
    assert web.get(url+"?days=367").status_code == 422
    assert len(web.get(url).json()["missing"]) <= 90
    web.cookies.clear()
    assert web.get(url).status_code == 401


def test_invalid_batches_never_write(web, engine):
    token = bearer(engine, "market.sync", "market.read", "research.read")
    bad = [{**BAR, "high":"9"}, {**BAR, "open":None}, {**BAR, "close":"-4"}]
    for item in bad:
        res = rpc(web, token, PRICE, **META, series=[PRICES["series"][0],
                  dict(**FUND, price_basis="unadjusted", bars=[item])])
        assert not res["success"] and "confirmation" not in res
    assert not rpc(web, token, CALENDAR, **META, sessions=DAYS["sessions"]*2)["success"]
    assert not rpc(web, token, PLAN, symbols=[STOCK, STOCK], start_date=DAY, end_date=DAY)["success"]
    with engine.connect() as conn:
        assert not conn.execute(select(market_daily)).first()
        assert conn.execute(select(calendar)).all() == [(DAY, 1)]


def test_backfill_plan_respects_holdings_scope(web, engine):
    from datetime import date
    from test_observations import daily, save
    save(engine, daily(date.fromisoformat(DAY), None, extra_price="10"))
    params = dict(start_date=DAY, end_date=DAY, symbols=[STOCK])
    read = bearer(engine, "market.read", "research.read")
    full = bearer(engine, "market.read", "research.read", "portfolio.read")
    assert rpc(web, read, PLAN, **params)["symbols"][0]["close_missing"] == [DAY]
    assert rpc(web, full, PLAN, **params)["symbols"][0]["ohlc_missing"] == [DAY]
