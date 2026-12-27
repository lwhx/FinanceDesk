"""Release regressions using disposable archives, never a live identity or channel."""
from contextlib import nullcontext
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.db import calendar_sources
from mcp_server import main as standalone
from test_archive import DAY, TOKEN, engine
from test_mcp_portfolio import bearer, rpc
from test_oauth import BASE, HEAD, PW, web
from test_report_repairs import PATH, counts
from test_row_targets import example
from test_117_market import post

GUARD = "/api/v1/settings/mcp/publish-guard"


@pytest.mark.parametrize("bridge", [False, True])
def test_protocol_protection_is_opt_in_and_fails_closed(web, engine, bridge, monkeypatch):
    token = bearer(engine, "reports.write")
    assert web.get(GUARD).json() == {"enabled": False}
    config = {"expected": False, "enabled": True, "current_password": PW}
    assert web.put(GUARD, json=config).status_code == 403
    assert web.put(GUARD, headers=HEAD, json={**config, "current_password": "wrong"}).status_code == 403
    assert web.put(GUARD, headers=HEAD, json=config).json() == {"enabled": True}
    assert web.put(GUARD, headers=HEAD, json=config).status_code == 409
    gateway = nullcontext(web)
    if bridge:
        original = httpx.AsyncClient
        monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **kw:
                            original(transport=httpx.ASGITransport(app=web.app), **kw))
        gateway = TestClient(standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer=""))
    with gateway as mcp:
        def submit(args):
            return rpc(mcp, token, "publish_daily_report", **args)
        args = example()
        args["report"]["is_test"] = False
        before = counts(engine)
        assert submit(args)["success"]
        args["dry_run"] = False
        for bad in ({k: v for k, v in args.items() if k != "dry_run"},
                    {**args, "min_closes": 0}, {**args, "require_clean": False},
                    {"report": args["report"]}):
            blocked = submit(bad)
            assert blocked["error_code"] == "mcp_protocol_required" and "tools/list" in blocked["hint"]
            assert counts(engine) == before
        assert submit(args)["status"] == "created"
        if not bridge:
            usage, = web.get("/api/v1/settings/mcp/catalog").json()["usage"].values()
            assert usage["preflight"]["ok"] and usage["preflight"]["preview"]
            assert not usage["publication"]["preview"]
            assert usage["preflight"]["thresholds"]
            rpc(mcp, token)
            usage, = web.get("/api/v1/settings/mcp/catalog").json()["usage"].values()
            assert "preflight" not in usage
        args["report"]["is_test"] = True
        assert submit({"report": args["report"]})["success"]
        history = web.get("/api/v1/settings/mcp/catalog").json()["protocol_history"]
        assert "dry_run" in history[0]["event"]["missing"]
        assert "min_closes" in history[0]["event"]["missing"]
        assert token not in json.dumps(history) and "stock_daily" not in json.dumps(history)
        assert not any(x["event"]["preview"] for x in history)


def test_row_evidence_batch_is_atomic_and_pinned(web, engine):
    report = example()["report"]
    report["is_test"] = False
    report["data_sources"].append({**report["data_sources"][0], "id": "second"})
    report["data_quality"]["market_indices"]["source_ids"].append("second")
    del report["market_indices"][0]["source_ids"]
    report["market_indices"].append({**report["market_indices"][0], "code": "000002"})
    assert post(engine, report)["success"]
    request = dict(trade_date=DAY, report_type="post_market", version=1,
                   section="market_indices", rows=[1, 2], reviewed=True)
    before = counts(engine)
    def build(mapping):
        return web.post(PATH+"evidence", json={**request, "row_sources": mapping}, headers=HEAD)
    for bad in (None, [], ["unknown"], ["second", "second"]):
        assert build({"1": ["demo"], "2": bad}).status_code == 422
    assert build({"1": ["demo"]}).status_code == 422
    assert build({"1": ["demo"], "2": ["second"], "3": ["demo"]}).status_code == 422
    result = build({"1": ["demo"], "2": ["second", "demo"]}).json()
    rows = json.loads(result["raw"])["market_indices"]
    assert [r["source_ids"] for r in rows] == [["demo"], ["second", "demo"]]
    assert counts(engine) == before


def test_temporary_market_plan_and_calendar_provenance(web, engine):
    path = "/api/v1/market/tasks"
    before = web.get(path).json()
    scope = dict(start_date=DAY, end_date=DAY, symbols=[dict(market="SZ", code="000823"), dict(market="SH", code="600000")])
    assert web.post(path+"/preview", json=scope).status_code == 403
    result = web.post(path+"/preview", json=scope, headers=HEAD).json()
    assert len(result["symbols"]) == 2 and result["quotes_needed"] == 2
    assert web.get(path).json() == before
    path = "/api/v1/market/calendar/gaps?year="+DAY[:4]
    assert "sources" not in web.get(path).json()
    assert web.get(path+"&evidence=true").json()["sources"][0]["provider"] is None
    with engine.begin() as conn:
        conn.execute(insert(calendar_sources).values(trade_date=DAY, provider="exchange", tool="calendar",
                     acquired_at=DAY+"T12:30:00+08:00", actor="private"))
    source, = web.get(path+"&evidence=true").json()["sources"]
    assert source["provider"] == "exchange" and "actor" not in source
