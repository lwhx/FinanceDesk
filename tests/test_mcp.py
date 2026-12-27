import json
import httpx
from fastapi.testclient import TestClient
from test_archive import report

def test_mcp_write_only_protocol(monkeypatch):
    bearer = "test-mcp-" + "b" * 40
    internal = "test-internal-" + "a" * 40
    monkeypatch.setenv("MCP_BEARER_TOKEN", bearer)
    monkeypatch.setenv("MCP_INTERNAL_TOKEN", internal)
    monkeypatch.setenv("BACKEND_URL", "http://archive:8000")
    from mcp_server import main

    calls = []
    malformed = []
    class StubBackend:
        def __init__(self, **kwargs):
            assert kwargs['trust_env'] is False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def post(self, url, json, headers):
            calls.append((url, json, headers))
            if malformed:
                return httpx.Response(200,json=malformed[-1])
            return httpx.Response(200, json={
                "success": True, "status": "created", "trade_date": json["trade_date"],
                "version": 1, "report_url": "https://example.invalid/?date="+json["trade_date"],
                "portfolio_snapshot": [{"private": "must not be returned"}],
            })
    monkeypatch.setattr(main.httpx, "AsyncClient", StubBackend)
    headers = {"Authorization": "Bearer " + bearer,
               "Accept": "application/json, text/event-stream",
               "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-03-26"}

    def rpc(method, params=None, request_id=1):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        return message

    with TestClient(main.app) as client:
        assert client.post("/mcp", json=rpc("tools/list")).status_code == 401
        assert client.post("/mcp", headers={**headers, "Authorization": "Bearer "+internal},
                           json=rpc("tools/list")).status_code == 401
        init = client.post("/mcp", headers=headers, json=rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "ci", "version": "1"},
        }))
        assert init.status_code == 200, init.text
        assert "result" in init.json()
        from backend import __version__
        assert init.json()["result"]["serverInfo"]["version"] == __version__
        tools = client.post("/mcp", headers=headers, json=rpc("tools/list", request_id=2))
        assert tools.status_code == 200, tools.text
        assert [t["name"] for t in tools.json()["result"]["tools"]] == ["publish_daily_report"]
        result = client.post("/mcp", headers=headers, json=rpc("tools/call", {
            "name": "publish_daily_report", "arguments": {"report": report().model_dump(mode="json")},
        }, request_id=3))
        assert result.status_code == 200, result.text
        data = result.json()["result"]
        assert not data.get("isError", False), data
        structured = data.get("structuredContent")
        if structured is None:
            structured = json.loads(data["content"][0]["text"])
        assert structured["success"] is True
        assert structured["version"] == 1
        assert "portfolio_snapshot" not in structured
        assert len(calls) == 1
        assert calls[0][0] == "http://archive:8000/internal/v1/reports/publish"
        assert calls[0][2] == {
            "Authorization": "Bearer "+internal, "X-MCP-Session": "daily_market",
            "X-MCP-Missing": ("dry_run,require_clean,min_completeness,min_verified,min_indices,"
                              "min_sectors,min_closes,report.is_test,report.report_type"),
        }

        for bad in ([], {"success":True,"status":"created","version":1,"trade_date":"1900-01-01"}):
            malformed.append(bad)
            result = client.post("/mcp", headers=headers, json=rpc("tools/call", {
                "name": "publish_daily_report", "arguments": {"report":report().model_dump(mode="json")}}, request_id=4))
            data=result.json()["result"]
            structured=data.get("structuredContent")
            if structured is None:
                structured=json.loads(data["content"][0]["text"])
            assert structured["success"] is False
            assert structured["error_code"]=="backend_invalid_response"
