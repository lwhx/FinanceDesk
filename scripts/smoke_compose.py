"""Exercise the actual app + MCP containers with first-run setup and dynamic MCP tokens."""
import http.client
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WEB_PORT = os.environ.get("WEB_PORT", "18765").strip()
WEB = f"http://127.0.0.1:{WEB_PORT}"
ORIGIN = f"http://localhost:{WEB_PORT}"
MCP = f"http://127.0.0.1:{WEB_PORT}/mcp"
ROOT = Path(__file__).resolve().parents[1]
TOKEN_STATE_FILE = Path(os.environ.get("SMOKE_TOKEN_FILE", "/tmp/financedesk-smoke-token.txt"))

browser = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)
anonymous = urllib.request.build_opener()
csrf = {"Origin": ORIGIN, "X-FinanceDesk": "1"}
setup_csrf = {"Origin": WEB, "X-FinanceDesk": "1"}


def request(url, payload=None, headers=None, opener=anonymous, expected=200, method=None):
    h = dict(headers or {})
    data = None
    if payload is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with opener.open(req, timeout=30) as res:
            code, raw = res.status, res.read()
    except urllib.error.HTTPError as exc:
        code, raw = exc.code, exc.read()
    assert code == expected, f"Unexpected HTTP {code}, expected {expected}: {url} -> {raw[:200]!r}"
    return raw


def obj(*args, **kwargs):
    return json.loads(request(*args, **kwargs))


def bearer_headers(token: str) -> dict:
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-03-26",
    }


def rpc(token: str, method: str, params=None, ident=1):
    body = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        body["params"] = params
    message = obj(MCP, body, bearer_headers(token))
    assert "result" in message and "error" not in message, f"MCP protocol error: {message}"
    return message["result"]


def wait_for_services():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            if obj(WEB + "/healthz") == {"status": "ok"}:
                request(MCP, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, expected=401)
                return
        except (OSError, http.client.HTTPException, AssertionError):
            time.sleep(2)
    raise RuntimeError("Compose services did not become ready")


def login():
    result = obj(
        WEB + "/api/v1/login",
        {"username": "admin", "password": "compose-smoke-password"},
        csrf,
        browser,
    )
    assert result["username"] == "admin"


def main():
    verify_persistence = "--verify-persistence" in sys.argv
    wait_for_services()
    assert b"FinanceDesk" in request(WEB + "/")
    request(WEB + "/api/v1/reports", expected=401)
    request(MCP, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, expected=401)

    if not verify_persistence:
        status = obj(WEB + "/api/v1/setup/status")
        assert status["initialized"] is False
        assert status["require_setup_token"] is True
        # 未提供授权码必须拒绝，验证防抢注
        request(
            WEB + "/api/v1/setup",
            {
                "username": "admin",
                "password": "compose-smoke-password",
                "timezone": "Asia/Shanghai",
                "web_origin": ORIGIN,
                "site_name": "FinanceDesk",
            },
            setup_csrf,
            browser,
            expected=403,
        )
        setup_code = os.environ["SMOKE_SETUP_CODE"].strip()
        setup_res = obj(
            WEB + "/api/v1/setup",
            {
                "username": "admin",
                "password": "compose-smoke-password",
                "timezone": "Asia/Shanghai",
                "web_origin": ORIGIN,
                "site_name": "FinanceDesk",
                "setup_token": setup_code,
            },
            setup_csrf,
            browser,
        )
        assert setup_res["success"] is True
        # 初始化完成后立即永久关闭
        request(
            WEB + "/api/v1/setup",
            {"username": "other", "password": "compose-smoke-password", "setup_token": setup_code},
            setup_csrf,
            browser,
            expected=404,
        )

    login()

    if not verify_persistence:
        created = obj(
            WEB + "/api/v1/settings/mcp/tokens",
            {"name": "CI Smoke Token", "expires_in_days": 90, "current_password": "compose-smoke-password"},
            csrf,
            browser,
        )
        mcp_token = created["token"]
        TOKEN_STATE_FILE.write_text(mcp_token, encoding="utf-8")
    else:
        mcp_token = TOKEN_STATE_FILE.read_text(encoding="utf-8").strip()

    request(WEB + "/api/v1/reports", headers=bearer_headers(mcp_token), expected=401)
    init_res = rpc(
        mcp_token,
        "initialize",
        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "compose-ci", "version": "1"}},
    )
    assert "protocolVersion" in init_res
    assert [t["name"] for t in rpc(mcp_token, "tools/list")["tools"]] == ["publish_daily_report"]

    payload = json.loads((ROOT / "examples/report.demo.json").read_text(encoding="utf-8"))
    day = payload["trade_date"]
    if not verify_persistence:
        days = json.loads((ROOT / "examples/calendar.demo.json").read_text(encoding="utf-8"))
        assert obj(WEB + "/api/v1/calendar", days, csrf, browser)["success"]
        check = rpc(mcp_token, "tools/call", {"name": "publish_daily_report",
                    "arguments": {"report": payload, "dry_run": True}}, 20)
        info = check.get("structuredContent") or json.loads(check["content"][0]["text"])
        assert info["status"] == "preview" and info["is_test"] and info["quality"]["counts"]
        assert "rates_pct" in info["quality"]["preflight"]
        assert not obj(WEB + "/api/v1/reports?test=true", opener=browser)
        trial = rpc(mcp_token, "tools/call", {"name": "publish_daily_report",
                    "arguments": {"report": payload}}, 21)
        info = trial.get("structuredContent") or json.loads(trial["content"][0]["text"])
        assert info["version"] == 1 and info["report_url"].endswith("&test=1")
        assert not obj(WEB + "/api/v1/reports", opener=browser)
        for n, kind in enumerate(("pre_market", "intraday", "post_market"), 22):
            trial = rpc(mcp_token, "tools/call", {"name": "publish_daily_report",
                        "arguments": {"report": {**payload, "report_type": kind}}}, n)
            info = trial.get("structuredContent") or json.loads(trial["content"][0]["text"])
            assert info["report_type"] == kind and info["is_test"] and info["version"] == 1
            assert info["status"] == ("duplicate" if kind == "post_market" else "created")
            assert "report_type=" + kind in info["report_url"]
        assert not obj(WEB + "/api/v1/reports?report_type=all", opener=browser)
        # The same day's production archive still starts at V1 in this isolated CI database.
        payload.pop("is_test")
        for i, expected_status in enumerate(("created", "duplicate"), 2):
            result = rpc(
                mcp_token,
                "tools/call",
                {"name": "publish_daily_report", "arguments": {"report": payload}},
                i,
            )
            assert not result.get("isError", False)
            data = result.get("structuredContent") or json.loads(result["content"][0]["text"])
            assert data["status"] == expected_status and data["version"] == 1
            assert data["report_url"].endswith("&version=1")

    if not verify_persistence:
        scoped = obj(WEB + "/api/v1/settings/mcp/tokens",
            {"name": "CI scoped token", "current_password": "compose-smoke-password",
             "scopes": ["portfolio.read", "portfolio.sync", "reports.read", "market.read", "market.sync"]}, csrf, browser)
        token = scoped["token"]
        assert "publish_daily_report" not in [t["name"] for t in rpc(token, "tools/list")["tools"]]
        assert rpc(mcp_token, "tools/call", {"name": "get_portfolio", "arguments": {}})["isError"]
        def call(name, **kwargs):
            result = rpc(token, "tools/call", {"name": name, "arguments": kwargs})
            assert not result.get("isError", False)
            return json.loads(result["content"][0]["text"])
        assert call("get_report_status", trade_date=day)["missing"] == ["pre_market", "intraday"]
        data = {"as_of": day, "positions": [{"market": "SZ", "code": "000823", "quantity": 100}]}
        preview = call("sync_portfolio", **data)
        assert preview["status"] == "preview" and call("get_portfolio")["positions"] is None
        for status in ("saved", "duplicate"):
            assert call("sync_portfolio", **data, confirmation=preview["confirmation"], dry_run=False)["status"] == status
        assert call("get_portfolio")["positions"][0]["code"] == "000823"
        price = {"provider": "CI fixture", "tool": "daily", "status": "verified",
                 "acquired_at": day + "T18:30:00+08:00",
                 "calendar": {"start_date": day, "end_date": day, "coverage": "complete", "open_dates": [day]},
                 "prices": [{"market": "SZ", "code": "000823", "trade_date": day, "price_basis": "unadjusted",
                             "open": "10", "high": "11", "low": "9.5", "close": "10.50", "volume": 100}]}
        assert call("sync_market_data", **price)["status"] == "preview"
        assert not call("get_price_history", market="SZ", code="000823")["items"]
        for status in ("saved", "duplicate"):
            assert call("sync_market_data", **price, dry_run=False)["status"] == status
        assert call("get_price_history", market="SZ", code="000823")["items"][0]["close"] == "10.5000"
        obj(WEB + "/api/v1/settings/mcp/tokens/" + str(scoped["meta"]["id"]) + "/revoke", {}, csrf, browser)
    assert obj(WEB + "/api/v1/portfolio/sync", opener=browser)["sync"]["version"] == 1

    quotes = obj(WEB + "/api/v1/market/history?market=SZ&code=000823", opener=browser)["items"]
    assert len(quotes) == 1 and quotes[0]["trade_date"] == day and quotes[0]["volume"] == 100
    archive = obj(WEB + "/api/v1/reports?test=true&report_type=all", opener=browser)
    assert [r["report_type"] for r in archive] == ["post_market", "intraday", "pre_market"]
    assert len(obj(WEB + "/api/v1/reports?test=true", opener=browser)) == 1
    assert len(obj(WEB + "/api/v1/reports", opener=browser)) == 1
    detail = obj(WEB + "/api/v1/reports/" + day + "?version=1", opener=browser)
    assert detail["version"] == 1 and detail["latest_version"] == 1
    assert detail["report"]["market_summary"] == payload["market_summary"]
    check = obj(WEB + "/api/v1/report-recheck?end_date=" + day, opener=browser)
    assert len(check["items"]) == 1 and check["items"][0]["quality"]["rows"] == detail["quality"]["rows"]
    index = obj(WEB + "/api/v1/report-recheck/index?end_date=" + day, opener=browser)
    assert index["total"] == 1 and index["items"][0]["trade_date"] == day
    batch = obj(WEB + "/api/v1/report-recheck?summary=true&end_date=" + day +
                "&snapshot=" + index["snapshot"], opener=browser)
    assert batch["items"][0]["quality"]["statistics"] == detail["quality"]["statistics"]
    version = obj(WEB + "/api/v1/runtime", opener=browser)["version"]
    runtime = obj(WEB + "/api/v1/runtime?details=true", opener=browser)
    assert runtime["version"] == version
    assert runtime["static"] == {"version": version, "revision": runtime["revision"]}
    assert runtime["pending_tests"]["days"] == 0 and not runtime["backup"]["enabled"]
    assert obj(WEB + "/api/v1/scheduled-reports", opener=browser)["items"] == []
    center = obj(WEB + "/api/v1/publications?days=1&end_date=" + day, opener=browser)
    assert center["plans"]["pre_market"]["enabled"] and center["plans_revision"]
    slots = center["rows"]
    assert slots[2]["delivery_history"][0]["version"] == 1
    assert len(slots) == 3 and [slot["state"] for slot in slots] == ["test_only", "test_only", "archived"]
    assert slots[2]["submission"]["status"] == "duplicate" and slots[2]["delivery"]["status"] == "disabled"
    obj(WEB + "/api/v1/logout", {}, csrf, browser)
    request(WEB + "/api/v1/reports", opener=browser, expected=401)
    print("Compose app/MCP setup, dynamic token, archive and persistence smoke test passed")


if __name__ == "__main__":
    main()
