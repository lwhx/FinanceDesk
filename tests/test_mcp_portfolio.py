"""End-to-end scoped MCP calls, immutable snapshots and upgrade compatibility."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select

from backend import oauth
from backend.archive import publish
from backend.db import logs, portfolio_syncs, trades, versions, legacy_tests
from backend.mcp_permissions import SCOPES, REQUIRES
from backend.mcp_tokens import create_token, revoke_token
from backend.portfolio import TradeInput, add_trade, void_trade
from backend.schemas import DailyReport
from backend.security import token_hash
from backend.webdav_backup import check_database
from mcp_server import main as standalone
from test_archive import DAY, TOKEN, engine
from test_market_sessions import sample
from test_oauth import BASE, HEAD, PW, QUERY, SETTINGS, configure, grant, web
from test_unified_migration import _run_alembic

POSITION = {"market": "SZ", "code": "000823", "quantity": 200, "average_cost_cny": "9.10"}
BODY = {"as_of": DAY, "positions": [POSITION]}
SYNC = "/api/v1/portfolio/sync"


def rpc(client, token, name=None, **args):
    data = {"jsonrpc": "2.0", "id": 12, "method": "tools/list"}
    if name:
        data.update(method="tools/call", params={"name": name, "arguments": args})
    response = client.post("/mcp", json=data, headers={"Authorization": "Bearer " + token,
                           "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    result = response.json()["result"]
    if not name:
        return {t["name"]: t for t in result["tools"]}
    obj = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    assert result.get("isError", False) == (not obj["success"])
    return obj


def bearer(engine, *scopes):
    return create_token(engine, "fixture", scopes=list(scopes))["token"]


def archive(engine, session="post_market", base=None, test=False, qty=160):
    data = sample(session, base=base, test=test).model_dump(mode="json")
    data.update(stock_research=[{"market": "SZ", "code": "000823", "reason": "research-only"}],
                portfolio_snapshot=[dict(POSITION, quantity=qty, name="position-only")],
                ai_analysis={"note": "personal-only"})
    for name in ("stock_research", "portfolio_snapshot", "ai_analysis"):
        data["data_quality"][name] = {"status": "verified", "source_ids": ["example"], "note": "secret-note"}
    result = publish(engine, DailyReport.model_validate(data), BASE)
    assert result["success"], result


def trade(engine, qty=200, side="opening"):
    return add_trade(engine, TradeInput(client_id=uuid4(), trade_date=DAY, side=side,
        trade_time="00:00:00" if side == "opening" else "09:30:00", market="SZ", code="000823", quantity=qty, unit_price_cny="9.10",
        note="private-journal"))["trade"]["id"]


def test_bearer_permissions_discovery_invocation_and_isolation(engine, web):
    old = create_token(engine, "legacy")["token"]
    read = bearer(engine, "reports.read")
    full = bearer(engine, *SCOPES)
    tools = rpc(web, full)
    assert tools.keys() == REQUIRES.keys()
    for name in tools:
        if name.startswith("get_"):
            assert tools[name]["annotations"]["readOnlyHint"]
    assert not tools["sync_portfolio"]["annotations"]["readOnlyHint"]
    assert rpc(web, old).keys() == {"publish_daily_report"}
    assert len(rpc(web, read)) == 5
    for key, name in [(old, "get_portfolio"), (read, "publish_daily_report"),
                      (read, "get_trade_history"), (read, "get_stock_research"),
                      (bearer(engine, "portfolio.read"), "sync_portfolio")]:
        assert rpc(web, key, name)["error_code"] == "insufficient_scope"
    assert not web.get("/api/v1/publish-logs").json()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = pool.map(lambda key: rpc(web, key, "get_portfolio")["success"], [old, full] * 4)
        assert list(results) == [False, True] * 4
    for scopes in ([], ["portfolio.sync"], ["unknown"]):
        r = web.post("/api/v1/settings/mcp/tokens", headers=HEAD,
                     json={"current_password": PW, "name": "bad", "scopes": scopes})
        assert r.status_code == 422 and r.json()["detail"] == "invalid_scope"


def test_oauth_discovery_consent_and_refresh_do_not_upgrade_older_grants(engine, web):
    auth = oauth.CLIENT, configure(web)
    def issue(**params):
        return web.post("/oauth/token", auth=auth, data=grant(web, **params)).json()

    original = issue()
    change = {"current_password": PW, "scopes": list(SCOPES)}
    assert web.put(SETTINGS + "/scopes", json=change).status_code == 403
    assert web.put(SETTINGS + "/scopes", headers=HEAD, json=change).is_success
    resource = web.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["scopes_supported"] == list(SCOPES)
    assert "portfolio.sync" in web.post("/mcp").headers["www-authenticate"]
    params = {k: v for k, v in QUERY.items() if k != "scope"}
    page = web.get("/oauth/authorize", params=params)
    assert "portfolio.sync" in page.text and "持仓快照" in page.text
    assert web.get("/oauth/authorize", params={**params, "scope": "portfolio.sync"}).status_code == 400
    full = issue(scope=" ".join(SCOPES) + " offline_access")
    assert rpc(web, full["access_token"]).keys() == REQUIRES.keys()

    def renew(pair, **kwargs):
        return web.post("/oauth/token", auth=auth, data={"grant_type": "refresh_token",
                        "refresh_token": pair["refresh_token"], **kwargs}).json()

    assert renew(original)["scope"] == "reports.write"
    assert renew(original, scope="portfolio.read")["error"] == "invalid_scope"
    narrowed = renew(full, scope="portfolio.read")
    assert list(rpc(web, narrowed["access_token"])) == ["get_portfolio"]
    result = rpc(web, full["access_token"], "sync_portfolio", **BODY)
    refreshed = renew(full)
    assert rpc(web, refreshed["access_token"], "sync_portfolio", **BODY, dry_run=False,
               confirmation=result["confirmation"])["version"] == 1
    data = grant(web, scope="portfolio.read reports.read")
    reduced = web.post("/oauth/token", auth=auth, data=dict(data, scope="portfolio.read")).json()
    assert renew(reduced, scope="reports.read")["error"] == "invalid_scope"
    grants = web.get(SETTINGS + "/activity").json()["grants"]
    assert any("portfolio.sync" in g["scopes"] for g in grants)


def test_reports_and_queries_are_scoped_and_exclude_test_data(engine, web):
    read = bearer(engine, "reports.read")
    full = bearer(engine, *SCOPES)
    research = bearer(engine, "research.read")
    archive(engine, test=True, qty=999)
    assert rpc(web, full, "get_daily_report")["error_code"] == "report_not_found"
    assert rpc(web, full, "get_stock_research")["items"] == []
    assert rpc(web, full, "get_report_status", trade_date=DAY)["missing"] == ["pre_market", "intraday", "post_market"]
    archive(engine)
    archive(engine, base=1, qty=200)
    archive(engine, session="pre_market")
    assert rpc(web, read, "get_report_status", trade_date=DAY)["missing"] == ["intraday"]
    market = rpc(web, read, "get_daily_report", trade_date=DAY)
    assert market["version"] == 2 and market["report_type"] == "post_market" and market["market_summary"]
    for term in ("position-only", "research-only", "personal-only", "secret-note", "portfolio_snapshot", "tomorrow_watchlist"):
        assert term not in json.dumps(market)
    assert rpc(web, read, "get_daily_report", section="portfolio_snapshot")["error_code"] == "insufficient_scope"
    assert rpc(web, full, "get_daily_report", trade_date=DAY, version=1)["portfolio_snapshot"][0]["quantity"] == 160
    assert rpc(web, full, "get_daily_report", report_type="pre_market")["version"] == 1
    details = rpc(web, read, "get_data_quality")
    assert "closes" not in details["statistics"] and "portfolio_snapshot" not in json.dumps(details)
    assert "closes" in rpc(web, full, "get_data_quality")["statistics"]
    quality = details["data_quality"]
    assert quality.keys() == market["data_quality"].keys()
    assert quality["stock_daily"] == {"count": 1, "status": "verified"}
    assert rpc(web, read, "get_trading_calendar")["items"] == [{"trade_date": DAY, "is_open": True}]
    health = rpc(web, read, "get_system_health")
    assert health["latest_reports"] == {"post_market": DAY, "pre_market": DAY}
    assert set(health) == {"success", "database", "timezone", "version", "latest_reports"}
    assert rpc(web, research, "get_stock_research", code="000823")["items"][0]["version"] == 2
    assert rpc(web, research, "get_stock_research", code="000001")["items"] == []
    for name in ("get_observation_results", "get_pending_observations"):
        info = rpc(web, research, name, as_of=DAY, kind="research")
        assert info["total"] == 1 and info["items"][0]["origin_version"] == 1
        assert rpc(web, research, name, as_of=DAY, offset=1)["items"] == []
    assert rpc(web, read, "get_daily_report", is_test=True)["error_code"] == "invalid_arguments"
    assert rpc(web, read, "get_report_status", limit=101)["error_code"] == "invalid_arguments"
    with engine.begin() as conn:
        conn.execute(insert(legacy_tests).values(trade_date=DAY, version=2))
    assert rpc(web, full, "get_daily_report")["version"] == 1
    assert rpc(web, full, "get_stock_research")["items"][0]["version"] == 1


def test_portfolio_preview_conflicts_retries_and_web_history(engine, web):
    token = bearer(engine, "portfolio.read", "portfolio.sync")
    other = bearer(engine, "portfolio.read", "portfolio.sync")
    def sync(**args):
        return rpc(web, token, "sync_portfolio", **{**BODY, **args})

    assert rpc(web, token, "get_portfolio")["positions"] is None
    assert sync(dry_run=False)["error_code"] == "preview_required"
    assert sync(positions=[])["error_code"] == "explicit_empty_confirmation_required"
    assert sync(positions=[POSITION, POSITION])["error_code"] == "invalid_arguments"
    for bad in ({"code": 823}, {"quantity": True}, {"quantity": 0}, {"average_cost_cny": "1.12345"}):
        assert sync(positions=[dict(POSITION, **bad)])["error_code"] == "invalid_arguments"
    preview = sync()
    assert preview["changes"][0]["change"] == "added" and preview["version"] == 0
    assert not web.get(SYNC).json()["history"]
    save = dict(confirmation=preview["confirmation"], dry_run=False)
    assert rpc(web, other, "sync_portfolio", **BODY, **save)["error_code"] == "preview_expired_or_changed"
    assert sync(positions=[dict(POSITION, quantity=100)], **save)["error_code"] == "preview_expired_or_changed"
    assert web.post(SYNC, headers=HEAD, json=dict(BODY, **save)).status_code == 409
    with ThreadPoolExecutor(max_workers=3) as pool:
        statuses = list(pool.map(lambda _: sync(**save)["status"], range(3)))
    assert sorted(statuses) == ["duplicate", "duplicate", "saved"]
    assert sync(as_of="2026-01-04")["error_code"] == "older_than_latest_sync"
    assert rpc(web, token, "get_portfolio")["positions"][0]["average_cost_cny"] == "9.1000"
    assert rpc(web, token, "get_portfolio", as_of="2026-01-04")["positions"] is None
    new = sync(positions=[dict(POSITION, quantity=300)])
    assert new["changes"][0]["change"] == "changed"
    empty = {"positions": [], "allow_empty": True}
    proof = sync(**empty)
    assert proof["changes"][0]["change"] == "removed"
    assert sync(**empty, dry_run=False, confirmation=proof["confirmation"])["version"] == 2
    assert sync(positions=[dict(POSITION, quantity=300)], dry_run=False,
                confirmation=new["confirmation"])["error_code"] == "preview_expired_or_changed"
    assert rpc(web, token, "get_portfolio")["positions"] == []
    assert rpc(web, token, "get_portfolio", source="synced", version=1)["positions"][0]["quantity"] == 200
    assert web.get(SYNC).json()["history"][0]["actor"].startswith("bearer:")
    assert web.post(SYNC, json=BODY).status_code == 403
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(portfolio_syncs)) == 2
        for table in (trades, versions, logs):
            assert not conn.scalar(select(func.count()).select_from(table))
    web.cookies.clear()
    assert web.get(SYNC).status_code == 401


def test_ledger_and_verified_archive_inputs_do_not_mutate_sources(engine, web):
    token = bearer(engine, "portfolio.read", "trades.read")
    def sync(source, **extra):
        return web.post(SYNC, headers=HEAD, json=dict(as_of=DAY, source=source, **extra)).json()

    assert sync("ledger")["detail"] == "ledger_unavailable"
    archive(engine, test=True)
    assert sync("report")["detail"] == "verified_snapshot_required"
    archive(engine)
    proof = sync("report")
    assert sync("report", confirmation=proof["confirmation"], dry_run=False)["version"] == 1
    assert rpc(web, token, "get_portfolio", as_of=DAY, source="report")["positions"][0]["quantity"] == 160
    trade(engine)
    result = rpc(web, token, "get_portfolio")
    assert result["quantity_comparison"] == "different" and result["source"] == "ledger"
    proof = sync("ledger")
    buy = trade(engine, 100, "buy")
    assert sync("ledger", confirmation=proof["confirmation"], dry_run=False)["detail"] == "preview_expired_or_changed"
    void_trade(engine, buy, "void-note")
    history = rpc(web, token, "get_trade_history", market="SZ", code="000823")
    assert len(history["items"]) == 1 and "note" not in json.dumps(history)
    assert sync("ledger", confirmation=sync("ledger")["confirmation"], dry_run=False)["version"] == 2
    assert web.get(SYNC).json()["quantity_comparison"] == "matched"
    assert len(web.get(SYNC).json()["history"]) == 2


def test_standalone_mcp_bridge_rechecks_read_access(engine, web, monkeypatch):
    token = bearer(engine, "portfolio.read")
    original = httpx.AsyncClient
    def routed(**kwargs):
        return original(transport=httpx.ASGITransport(app=web.app), **kwargs)
    monkeypatch.setattr(standalone.httpx, "AsyncClient", routed)
    app = standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer="")
    headers = {"Authorization": "Bearer " + TOKEN}
    body = {"token_hash": token_hash(token)}
    assert web.post("/internal/v1/mcp/authorize", headers=headers, json=body).status_code == 403
    with TestClient(app) as mcp:
        assert list(rpc(mcp, token)) == ["get_portfolio"]
        assert rpc(mcp, token, "get_portfolio")["status"] == "unavailable"
        assert rpc(mcp, token, "publish_daily_report")["error_code"] == "insufficient_scope"
    body.update(name="get_trade_history", arguments={}, scopes=["trades.read"])
    assert web.post("/internal/v1/mcp/call", headers=headers, json=body).json()["error_code"] == "insufficient_scope"
    revoke_token(engine, 1)
    assert web.post("/internal/v1/mcp/call", headers=headers, json=body).status_code == 401


def test_upgrade_preserves_old_credentials_and_backup(tmp_path):
    path = tmp_path / "old.db"
    _run_alembic(path, "0011_market_sessions")
    with sqlite3.connect(path) as conn:
        conn.execute("""INSERT INTO mcp_tokens(name,token_hash,token_prefix,status,created_at)
                        VALUES ('legacy',?,'old','active','2026-01-01')""", (token_hash("legacy"),))
        conn.execute("INSERT INTO oauth_clients VALUES (?,?,?,?)", (oauth.CLIENT, BASE, oauth.CALLBACK, "fixture"))
        conn.execute("""INSERT INTO oauth_credentials(digest,kind,family,expires,scope)
                        VALUES ('old-digest','refresh','old-family',9999999999,'reports.write')""")
        assert check_database(conn) == "0011_market_sessions"
    _run_alembic(path, "head")
    assert len(list(tmp_path.glob("*.pre-0012-*.bak"))) == 1
    with sqlite3.connect(path) as conn:
        assert check_database(conn) == "0018_oauth_access_scope"
        assert conn.execute("SELECT scopes FROM mcp_tokens").fetchone() == ("reports.write",)
        assert conn.execute("SELECT default_scope FROM oauth_clients").fetchone() == ("reports.write",)
        assert conn.execute("SELECT digest,scope FROM oauth_credentials").fetchall() == [("old-digest", "reports.write")]
        assert "ix_oauth_credentials_family" in {r[1] for r in conn.execute("PRAGMA index_list(oauth_credentials)")}


def test_expired_preview_and_unverified_reports_are_rejected(web, engine, monkeypatch):
    from backend import portfolio_sync
    monkeypatch.setattr(portfolio_sync, "PREVIEW_TTL", -1)
    proof = web.post(SYNC, headers=HEAD, json=BODY).json()["confirmation"]
    result = web.post(SYNC, headers=HEAD, json=dict(BODY, dry_run=False, confirmation=proof))
    assert result.status_code == 409 and result.json()["detail"] == "preview_expired_or_changed"
    assert publish(engine, sample("post_market"), BASE)["success"]
    result = web.post(SYNC, headers=HEAD, json=dict(as_of=DAY, source="report", allow_empty=True))
    assert result.status_code == 409 and result.json()["detail"] == "verified_snapshot_required"
    assert not web.get(SYNC).json()["history"]


def test_pending_filter_runs_before_pagination(engine, web):
    data = sample("post_market").model_dump(mode="json")
    data["tomorrow_watchlist"].insert(0, {"type": "event", "name": "not a stock"})
    assert publish(engine, DailyReport.model_validate(data), BASE)["success"]
    token = bearer(engine, "research.read")
    assert rpc(web, token, "get_observation_results", as_of=DAY)["total"] == 2
    pending = rpc(web, token, "get_pending_observations", as_of=DAY, limit=1)
    assert pending["total"] == 1 and pending["items"][0]["code"] == "000001"
    assert not pending["has_more"]


def test_snapshot_cursor_preserves_history_without_reading_newer_dates(web, engine):
    def revision(i):
        return dict(version=i, as_of=DAY if i < 33 else "2026-01-06", saved_at=DAY+"T18:00:00+08:00",
                    source="provided", actor="web", positions=json.dumps([{**POSITION, "quantity": i}]),
                    confirmation=str(i).zfill(64))
    with engine.begin() as conn:
        conn.execute(insert(portfolio_syncs), [revision(i) for i in range(1, 34)])
    page = web.get(SYNC+"?as_of="+DAY).json()
    assert page["history_more"] and len(page["history"]) == 30
    assert page["history"][0]["version"] == 32 and page["history"][-1]["version"] == 3
    with engine.begin() as conn:
        conn.execute(insert(portfolio_syncs), revision(34))
    path = SYNC + "/history"
    older = web.get(path+"?as_of="+DAY+"&before=3").json()
    assert [r["version"] for r in older["history"]] == [2, 1] and not older["history_more"]
    assert "positions" not in str(older) and "confirmation" not in str(older)
    assert web.get(SYNC+"?as_of="+DAY+"&version=1").json()["positions"][0]["quantity"] == 1
    assert web.get(path+"?before=0").status_code == 422
    web.cookies.clear()
    assert web.get(path).status_code == 401


def test_consistent_bearer_headers_and_incomplete_bridge_metadata(web, engine, monkeypatch):
    token = bearer(engine, "portfolio.read")
    body = {"jsonrpc":"2.0","method":"tools/list","id":1}
    headers = [("Accept","application/json, text/event-stream"), ("Authorization","bearer " + token)]
    assert web.post("/mcp", json=body, headers=headers).is_success
    duplicate = headers + [("Authorization","Bearer " + token)]
    assert web.post("/mcp", json=body, headers=duplicate).status_code == 401

    response = {}
    class Bridge:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs):
            return httpx.Response(200, json=response)

    monkeypatch.setattr(standalone.httpx, "AsyncClient", Bridge)
    app = standalone.create_mcp_app(backend_url="http://archive:8000", internal_token=TOKEN)
    with TestClient(app) as c:
        assert c.post("/mcp", json=body, headers=duplicate).status_code == 401
        for response in ({}, {"valid":False, "token_id":2}, {"valid":True, "token_id":2, "scopes":[]},
                         {"valid":True, "token_id":2, "scopes":"reports.write"}):
            assert c.post("/mcp", json=body, headers=headers).status_code == 503
        response = {"valid":True, "token_id":2, "token_name":"legacy"}
        assert [t["name"] for t in c.post("/mcp", json=body, headers=headers).json()["result"]["tools"]] == [
            "publish_daily_report"]
