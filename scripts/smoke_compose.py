"""Exercise the single-container Web + MCP deployment with synthetic fixtures."""
import http.cookiejar
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WEB = "http://127.0.0.1:8080"
ORIGIN = "http://localhost:8080"
MCP = WEB + "/mcp"
ROOT = Path(__file__).resolve().parents[1]
browser = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
anonymous = urllib.request.build_opener()
bearer = {"Accept": "application/json, text/event-stream",
          "MCP-Protocol-Version": "2025-03-26"}
csrf = {"Origin": ORIGIN, "X-FinanceDesk": "1"}


def request(url, payload=None, headers=None, opener=anonymous, expected=200):
    h = dict(headers or {})
    data = None
    if payload is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with opener.open(req, timeout=30) as res:
            code, raw = res.status, res.read()
    except urllib.error.HTTPError as exc:
        code, raw = exc.code, exc.read()
    assert code == expected, f"Unexpected HTTP {code}, expected {expected}: {url}"
    return raw


def obj(*args, **kwargs):
    return json.loads(request(*args, **kwargs))


def rpc(method, params=None, ident=1):
    body = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        body["params"] = params
    message = obj(MCP, body, bearer)
    assert "result" in message and "error" not in message, "MCP protocol error"
    return message["result"]


def login():
    result = obj(WEB + "/api/v1/login",
                 {"username": "admin", "password": "compose-smoke-password"},
                 csrf, browser)
    assert result["username"] == "admin"


def wait_for_services():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            if obj(WEB + "/healthz") == {"status": "ok"}:
                return
        except (OSError, http.client.HTTPException, AssertionError):
            time.sleep(2)
    raise RuntimeError("Compose services did not become ready")


def main():
    wait_for_services()
    assert b"FinanceDesk" in request(WEB + "/")
    request(WEB + "/api/v1/reports", expected=401)
    request(MCP, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, expected=401)
    setup_status = obj(WEB + "/api/v1/setup/status")
    if "--verify-persistence" not in sys.argv:
        assert setup_status == {"initialized": False}
        credentials = {"username": "admin", "password": "compose-smoke-password",
                       "setup_code": os.environ["SETUP_CODE"]}
        request(WEB + "/api/v1/setup", credentials, expected=403)
        request(WEB + "/api/v1/setup", {**credentials, "setup_code": "0"*32}, csrf, expected=403)
        assert obj(WEB + "/api/v1/setup", credentials, csrf)["success"]
        request(WEB + "/api/v1/setup", credentials, csrf, expected=409)
    assert obj(WEB + "/api/v1/setup/status") == {"initialized": True}
    login()
    token_file = Path(os.environ["MCP_TOKEN_FILE"])
    first_boot = "--verify-persistence" not in sys.argv
    if first_boot:
        cfg = obj(WEB + "/api/v1/settings/mcp", opener=browser)
        assert not cfg["enabled"] and not cfg["legacy_bridge_enabled"]
        assert obj(WEB + "/api/v1/settings/mcp",
            {"revision": cfg["revision"], "enabled": True, "public_url": ORIGIN+"/mcp"},
            csrf, browser)["enabled"]
        credential = obj(WEB + "/api/v1/settings/mcp/tokens", {
            "name":"CI fixture", "expires_in_days":1, "current_password":"compose-smoke-password"
        }, csrf, browser)
        fd = os.open(token_file, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"id":credential["id"],"token":credential["token"]},f)
    else:
        credential = json.loads(token_file.read_text())
        assert obj(WEB + "/api/v1/settings/mcp", opener=browser)["enabled"]
    bearer["Authorization"] = "Bearer " + credential["token"]
    request(WEB + "/api/v1/reports", headers=bearer, expected=401)
    init = rpc("initialize", {"protocolVersion":"2025-03-26","capabilities":{},
                 "clientInfo":{"name":"compose-ci","version":"1"}})
    assert "protocolVersion" in init
    assert [t["name"] for t in rpc("tools/list")["tools"]] == ["publish_daily_report"]
    payload = json.loads((ROOT / "examples/report.demo.json").read_text(encoding="utf-8"))
    day = payload["trade_date"]
    if "--verify-persistence" not in sys.argv:
        days = json.loads((ROOT / "examples/calendar.demo.json").read_text(encoding="utf-8"))
        assert obj(WEB + "/api/v1/calendar", days, csrf, browser)["success"]
        for i, status in enumerate(("created", "duplicate"), 2):
            result = rpc("tools/call", {"name": "publish_daily_report",
                         "arguments": {"report": payload}}, i)
            assert not result.get("isError", False)
            data = result.get("structuredContent")
            if data is None:
                data = json.loads(result["content"][0]["text"])
            assert data["status"] == status and data["version"] == 1
            assert data["report_url"].endswith("&version=1")
    assert len(obj(WEB + "/api/v1/reports", opener=browser)) == 1
    detail = obj(WEB + "/api/v1/reports/" + day + "?version=1", opener=browser)
    assert detail["version"] == 1 and detail["latest_version"] == 1
    assert detail["report"]["market_summary"] == payload["market_summary"]
    if not first_boot:
        assert obj(WEB + "/api/v1/settings/mcp/tokens/"+credential["id"]+"/revoke",{},csrf,browser)["success"]
        request(MCP,{"jsonrpc":"2.0","id":1,"method":"tools/list"},bearer,expected=401)
    obj(WEB + "/api/v1/logout", {}, csrf, browser)
    request(WEB + "/api/v1/reports", opener=browser, expected=401)
    print("Single-container setup/MCP archive and authorization smoke test passed")


if __name__ == "__main__":
    main()
