import json
import time
from fastapi.testclient import TestClient
from sqlalchemy import insert,update,select
import pytest
from backend.db import make_engine,metadata,calendar,mcp_tokens
from backend.main import create_app
from backend.security import password_hash
from test_archive import report,DAY

ORIGIN="http://testserver"
HEAD={"Origin":ORIGIN,"X-FinanceDesk":"1"}
PW="test-password-123"
LEGACY_INTERNAL="i"*40
LEGACY_BEARER="b"*40


@pytest.fixture
def engine(tmp_path,monkeypatch):
    for key in ("MCP_INTERNAL_TOKEN","MCP_BEARER_TOKEN","MONITOR_ENABLED","WEBDAV_BACKUP_ENABLED"):
        monkeypatch.delenv(key,raising=False)
    e=make_engine(tmp_path/"mcp.sqlite3")
    metadata.create_all(e)
    with e.begin() as conn:
        conn.execute(insert(calendar).values(trade_date=DAY,is_open=1))
    yield e
    e.dispose()


def login(c):
    assert c.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":PW}).status_code==200


def rpc(c,token,method,params=None,expected=200,extra=None):
    headers={"Authorization":"Bearer "+token,"Accept":"application/json, text/event-stream",
             "MCP-Protocol-Version":"2025-03-26",**(extra or {})}
    msg={"jsonrpc":"2.0","id":1,"method":method}
    if params is not None:
        msg["params"]=params
    response=c.post("/mcp",headers=headers,json=msg)
    assert response.status_code==expected,response.text
    return response.json() if expected==200 else None


def create_token(c,days=90):
    r=c.post("/api/v1/settings/mcp/tokens",headers=HEAD,
             json={"name":"Dot","expires_in_days":days,"current_password":PW})
    assert r.status_code==200,r.text
    return r.json()


def enable(c):
    current=c.get("/api/v1/settings/mcp").json()
    return c.post("/api/v1/settings/mcp",headers=HEAD,json={"revision":current["revision"],
        "enabled":True,"public_url":ORIGIN+"/mcp","legacy_bridge_enabled":current["legacy_bridge_enabled"]})


def test_single_container_protocol_token_lifecycle(engine):
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW))) as c:
        assert c.get("/api/v1/settings/mcp").status_code==401
        rpc(c,"x"*40,"tools/list",expected=401)
        login(c)
        assert enable(c).status_code==200
        token=create_token(c)
        secret=token["token"]
        listing=c.get("/api/v1/settings/mcp/tokens")
        assert secret not in listing.text and "token_hash" not in listing.text
        assert c.post("/api/v1/settings/mcp/test",headers=HEAD,json={"token":secret}).json()["success"]
        rpc(c,secret,"tools/list",expected=421,extra={"Host":"evil.invalid"})
        rpc(c,secret,"tools/list",expected=403,extra={"Origin":"https://evil.invalid"})
        result=rpc(c,secret,"initialize",{"protocolVersion":"2025-03-26","capabilities":{},
                   "clientInfo":{"name":"ci","version":"1"}})
        assert "protocolVersion" in result["result"]
        assert [t["name"] for t in rpc(c,secret,"tools/list")["result"]["tools"]]==["publish_daily_report"]
        result=rpc(c,secret,"tools/call",{"name":"publish_daily_report","arguments":{"report":report().model_dump(mode="json")}})
        reply=result["result"]
        structured=reply.get("structuredContent") or json.loads(reply["content"][0]["text"])
        assert structured["success"] and structured["version"]==1
        assert "portfolio_snapshot" not in structured
    # Recreate the app after restart; the same token must remain valid.
    with TestClient(create_app(engine=engine,origin=ORIGIN)) as c:
        assert c.get("/api/v1/reports",headers={"Authorization":"Bearer "+secret}).status_code==401
        assert rpc(c,secret,"tools/list")["result"]["tools"]
        login(c)
        assert c.post("/api/v1/settings/mcp/tokens/"+token["id"]+"/revoke",headers=HEAD,json={}).status_code==200
        rpc(c,secret,"tools/list",expected=401)
        second=create_token(c,None)
        assert rpc(c,second["token"],"tools/list")["result"]["tools"]
        with engine.begin() as conn:
            conn.execute(update(mcp_tokens).where(mcp_tokens.c.id==second["id"]).values(expires_at=int(time.time())-1))
        rpc(c,second["token"],"tools/list",expected=401)


def test_legacy_bridge_revoked_with_imported_bearer(engine,monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN",LEGACY_BEARER)
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW),internal_token=LEGACY_INTERNAL)) as c:
        assert c.post("/internal/v1/reports/publish",headers={"Authorization":"Bearer "+LEGACY_INTERNAL},
                      json=report().model_dump(mode="json")).json()["success"]
        assert rpc(c,LEGACY_BEARER,"tools/list")["result"]["tools"]
        login(c)
        assert c.get("/api/v1/settings/mcp").json()["legacy_bridge_enabled"]
        assert c.post("/api/v1/settings/mcp/tokens/legacy_bearer/revoke",headers=HEAD,json={}).status_code==200
        rpc(c,LEGACY_BEARER,"tools/list",expected=401)
        assert c.post("/internal/v1/reports/publish",headers={"Authorization":"Bearer "+LEGACY_INTERNAL},
                      json=report().model_dump(mode="json")).status_code==401


def test_mcp_disable_is_live_and_invalid_url_rejected(engine):
    with TestClient(create_app(engine=engine,origin=ORIGIN,admin_hash=password_hash(PW))) as c:
        login(c)
        assert enable(c).status_code==200
        token=create_token(c)
        cfg=c.get("/api/v1/settings/mcp").json()
        body={"revision":cfg["revision"],"enabled":False,"public_url":"http://public.invalid/mcp"}
        assert c.post("/api/v1/settings/mcp",headers=HEAD,json=body).status_code==422
        body["public_url"]=ORIGIN+"/mcp"
        assert c.post("/api/v1/settings/mcp",headers=HEAD,json=body).status_code==200
        rpc(c,token["token"],"tools/list",expected=401)
