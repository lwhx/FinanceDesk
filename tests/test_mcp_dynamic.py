"""阶段 5 测试：独立 MCP 服务与 app 桥接卷动态鉴权、Token 创建/吊销/停用及日志溯源。"""
import json
from datetime import datetime, timedelta, timezone
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, update

from backend.crypto import generate_master_key
from backend.db import calendar, make_engine, mcp_tokens, metadata
from backend.main import create_app
from mcp_server import main as mcp_main
from test_archive import DAY, HEAD, ORIGIN, report


@pytest.fixture
def engine(tmp_path):
    e = make_engine(tmp_path / "mcp_dyn.sqlite3")
    metadata.create_all(e)
    with e.begin() as conn:
        conn.execute(insert(calendar).values(trade_date=DAY, is_open=1))
    yield e
    e.dispose()


def _rpc(method, params=None, req_id=1):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return body


def test_dynamic_mcp_bridge_tokens_revoke_and_disable(engine, tmp_path, monkeypatch):
    bridge_dir = tmp_path / "bridge"
    bridge_dir.mkdir()
    bridge_file = bridge_dir / "mcp.key"

    app = create_app(
        engine=engine,
        origin=ORIGIN,
        master_key=generate_master_key(),
        bridge_key_path=str(bridge_file),
    )
    assert bridge_file.is_file()
    assert len(bridge_file.read_text().strip()) >= 32

    mcp_app = mcp_main.create_mcp_app(
        backend_url="http://app",
        static_bearer="",
        internal_token="",
        bridge_file=str(bridge_file),
        allowed_hosts=["testserver"],
    )

    # 将 mcp_server 内部的 AsyncClient 路由直连到 ASGI app（模拟 Docker 内网）
    real_async_client = httpx.AsyncClient

    def routed_client(**kwargs):
        kwargs["transport"] = httpx.ASGITransport(app=app)
        return real_async_client(**kwargs)

    monkeypatch.setattr(mcp_main.httpx, "AsyncClient", routed_client)

    with TestClient(app) as web, TestClient(mcp_app) as mcp_client:
        code = app.state.settings_store.get_setup_code()
        assert web.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
        assert web.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200

        # 创建令牌必须进行管理员密码二次验证
        bad_pw = web.post(
            "/api/v1/settings/mcp/tokens",
            headers=HEAD,
            json={"name": "Dot 定时投递", "expires_in_days": 30, "current_password": "wrong-password"},
        )
        assert bad_pw.status_code == 403 and bad_pw.json()["detail"] == "invalid_current_password"

        # 创建带中文名称和有效期的动态 Token
        created = web.post(
            "/api/v1/settings/mcp/tokens",
            headers=HEAD,
            json={"name": "Dot 定时投递", "expires_in_days": 30, "current_password": "strong-password-1"},
        )
        assert created.status_code == 200, created.text
        plain_token = created.json()["token"]
        token_id = created.json()["meta"]["id"]
        assert plain_token.startswith("fdm_")
        assert created.json()["meta"]["expires_at"] is not None

        # 列表接口绝不回显明文或哈希
        toks = web.get("/api/v1/settings/mcp/tokens").json()
        assert len(toks) == 1
        assert "token_hash" not in toks[0]
        assert plain_token not in json.dumps(toks)

        headers = {
            "Authorization": "Bearer " + plain_token,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
        }

        # 未携带或错误 Token 拒绝
        assert mcp_client.post("/mcp", json=_rpc("tools/list")).status_code == 401
        assert mcp_client.post("/mcp", headers={**headers, "Authorization": "Bearer wrong"}, json=_rpc("tools/list")).status_code == 401

        # 正确动态 Token 执行投递成功
        res = mcp_client.post(
            "/mcp",
            headers=headers,
            json=_rpc("tools/call", {"name": "publish_daily_report", "arguments": {"report": report().model_dump(mode="json")}}, 2),
        )
        assert res.status_code == 200, res.text
        data = res.json()["result"]
        structured = data.get("structuredContent") or json.loads(data["content"][0]["text"])
        assert structured["success"] is True
        assert structured["version"] == 1

        # 投递日志记录了中文令牌名称，且令牌 last_used_at 已更新
        logs = web.get("/api/v1/publish-logs").json()
        assert logs[0]["source"] == "mcp"
        assert logs[0]["token_id"] == token_id
        assert logs[0]["token_name"] == "Dot 定时投递"
        assert web.get("/api/v1/settings/mcp/tokens").json()[0]["last_used_at"] is not None

        # 网页停用 MCP 服务后，立即返回 503
        assert web.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": False, "public_url": "https://mcp.example.com/mcp"}).status_code == 200
        assert mcp_client.post("/mcp", headers=headers, json=_rpc("tools/list", req_id=3)).status_code == 503

        # 重新启用 MCP 后可正常访问
        assert web.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": True}).status_code == 200
        assert mcp_client.post("/mcp", headers=headers, json=_rpc("tools/list", req_id=4)).status_code == 200

        # 吊销 Token 后立即返回 401
        assert web.post(f"/api/v1/settings/mcp/tokens/{token_id}/revoke", headers=HEAD, json={}).status_code == 200
        assert mcp_client.post("/mcp", headers=headers, json=_rpc("tools/list", req_id=5)).status_code == 401

        # 验证内部 422 校验失败日志也能记录来源 token_id / token_name
        bad_res = web.post(
            "/internal/v1/reports/publish",
            json={"trade_date": "bad-date"},
            headers={"Authorization": "Bearer " + bridge_file.read_text().strip(), "X-MCP-Token-Id": str(token_id)},
        )
        assert bad_res.status_code == 422
        logs_after = web.get("/api/v1/publish-logs").json()
        assert logs_after[0]["error_code"] == "validation_failed"
        assert logs_after[0]["token_id"] == token_id
        assert logs_after[0]["token_name"] == "Dot 定时投递"


def test_mcp_token_limit_expiry_and_pagination(engine, monkeypatch):
    monkeypatch.setattr("backend.mcp_tokens.MAX_ACTIVE_TOKENS", 2)
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    with TestClient(app) as c:
        code = app.state.settings_store.get_setup_code()
        assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200

        t1 = c.post("/api/v1/settings/mcp/tokens", headers=HEAD, json={"name": "T1", "expires_in_days": 30, "current_password": "strong-password-1"})
        t2 = c.post("/api/v1/settings/mcp/tokens", headers=HEAD, json={"name": "T2", "expires_in_days": None, "current_password": "strong-password-1"})
        assert t1.status_code == 200 and t2.status_code == 200

        # 超过上限被拒绝
        t3 = c.post("/api/v1/settings/mcp/tokens", headers=HEAD, json={"name": "T3", "current_password": "strong-password-1"})
        assert t3.status_code == 409 and t3.json()["detail"] == "mcp_token_limit_reached"

        # 将 T1 置为已过期：不计入活跃上限，且鉴权必须立即拒绝
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with engine.begin() as conn:
            conn.execute(update(mcp_tokens).where(mcp_tokens.c.id == t1.json()["meta"]["id"]).values(expires_at=past))
        from backend.mcp_tokens import authorize_token_hash
        from backend.security import token_hash
        state, _ = authorize_token_hash(engine, app.state.settings_store, token_hash(t1.json()["token"]))
        assert state == "unauthorized"

        # T1 过期后释放名额，可创建 T3；列表支持分页并标记 expired=True
        assert c.post("/api/v1/settings/mcp/tokens", headers=HEAD, json={"name": "T3", "current_password": "strong-password-1"}).status_code == 200
        page1 = c.get("/api/v1/settings/mcp/tokens?limit=2&offset=0").json()
        page2 = c.get("/api/v1/settings/mcp/tokens?limit=2&offset=2").json()
        assert len(page1) == 2 and len(page2) == 1
        assert page2[0]["expired"] is True


def test_mcp_host_whitelist_is_opt_in(engine, tmp_path, monkeypatch):
    bridge_dir = tmp_path / "bridge_host"
    bridge_dir.mkdir()
    bridge_file = bridge_dir / "mcp.key"
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key(), bridge_key_path=str(bridge_file))

    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    open_mcp = mcp_main.create_mcp_app(backend_url="http://app", static_bearer="", internal_token="", bridge_file=str(bridge_file))
    strict_mcp = mcp_main.create_mcp_app(
        backend_url="http://app",
        static_bearer="",
        internal_token="",
        bridge_file=str(bridge_file),
        allowed_hosts=["mcp.allowed.example"],
    )

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(mcp_main.httpx, "AsyncClient", lambda **kw: real_async_client(**{**kw, "transport": httpx.ASGITransport(app=app)}))

    with TestClient(app) as web, TestClient(open_mcp) as open_client, TestClient(strict_mcp) as strict_client:
        code = app.state.settings_store.get_setup_code()
        assert web.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
        assert web.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200
        tok = web.post(
            "/api/v1/settings/mcp/tokens",
            headers=HEAD,
            json={"name": "LAN Client", "current_password": "strong-password-1"},
        ).json()["token"]
        base_headers = {
            "Authorization": "Bearer " + tok,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
        }
        # 默认未配置白名单时，局域网 IP 和自定义反代域名均可正常访问
        assert open_client.post("/mcp", headers={**base_headers, "Host": "192.168.1.50:58766"}, json=_rpc("tools/list")).status_code == 200
        assert open_client.post("/mcp", headers={**base_headers, "Host": "mcp.custom.example"}, json=_rpc("tools/list")).status_code == 200

        # 显式配置白名单时，非白名单 Host 被拒绝，白名单 Host 正常通过
        assert strict_client.post("/mcp", headers={**base_headers, "Host": "192.168.1.50:58766"}, json=_rpc("tools/list")).status_code == 421
        assert strict_client.post("/mcp", headers={**base_headers, "Host": "mcp.allowed.example"}, json=_rpc("tools/list")).status_code == 200


def test_single_container_inprocess_mcp_endpoint_isolation_and_publish(engine, monkeypatch):
    """验证单容器同端口 /mcp 零重定向直连、Cookie 隔离、投递溯源、停用 503、吊销 401 与网关状态检测。"""
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    with TestClient(app) as client:
        code = app.state.settings_store.get_setup_code()
        assert client.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
        assert client.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200

        # 即使浏览器已登录携带会话 Cookie，访问 /mcp 不带 Bearer Token 也必须被 401 拒绝（不发生 307 重定向）
        no_bearer = client.post("/mcp", json=_rpc("tools/list"), follow_redirects=False)
        assert no_bearer.status_code == 401

        created = client.post(
            "/api/v1/settings/mcp/tokens",
            headers=HEAD,
            json={"name": "Single Container Dot", "expires_in_days": 90, "current_password": "strong-password-1"},
        )
        assert created.status_code == 200
        tok = created.json()["token"]
        tid = created.json()["meta"]["id"]

        # 网关状态接口直接返回就绪状态与有效令牌数
        test_res = client.post("/api/v1/settings/mcp/test", headers=HEAD, json={})
        assert test_res.status_code == 200
        assert test_res.json()["ok"] is True
        assert test_res.json()["active_tokens"] == 1

        mcp_headers = {
            "Authorization": "Bearer " + tok,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
            "Host": "192.168.1.99:18765",
        }
        # 同端口 /mcp 与 /mcp/ 均可直接访问（无 307）
        tlist = client.post("/mcp", headers=mcp_headers, json=_rpc("tools/list"), follow_redirects=False)
        assert tlist.status_code == 200
        assert [t["name"] for t in tlist.json()["result"]["tools"]] == ["publish_daily_report"]

        pub = client.post(
            "/mcp",
            headers=mcp_headers,
            json=_rpc("tools/call", {"name": "publish_daily_report", "arguments": {"report": report().model_dump(mode="json")}}, 2),
            follow_redirects=False,
        )
        assert pub.status_code == 200
        data = pub.json()["result"]
        structured = data.get("structuredContent") or json.loads(data["content"][0]["text"])
        assert structured["success"] is True and structured["version"] == 1

        logs = client.get("/api/v1/publish-logs").json()
        assert logs[0]["source"] == "mcp" and logs[0]["token_id"] == tid and logs[0]["token_name"] == "Single Container Dot"

        # 停用 MCP 后立即 503，重新启用恢复，吊销后立即 401
        assert client.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": False}).status_code == 200
        assert client.post("/mcp", headers=mcp_headers, json=_rpc("tools/list", req_id=3), follow_redirects=False).status_code == 503
        assert client.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": True}).status_code == 200
        assert client.post(f"/api/v1/settings/mcp/tokens/{tid}/revoke", headers=HEAD, json={}).status_code == 200
        assert client.post("/mcp", headers=mcp_headers, json=_rpc("tools/list", req_id=4), follow_redirects=False).status_code == 401
