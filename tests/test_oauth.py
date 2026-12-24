import base64
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from backend import oauth
from backend.main import create_app
from backend.routers.oauth_api import SETTINGS, COOKIE
from backend.security import password_hash, token_hash
from test_archive import TOKEN, engine, report

BASE = "https://desk.example.com"
HEAD = {"Origin": BASE, "X-FinanceDesk": "1"}
PW = "test-admin-passphrase"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
QUERY = dict(client_id=oauth.CLIENT, redirect_uri=oauth.CALLBACK, response_type="code",
             resource=BASE + "/mcp", scope=oauth.SCOPE, state="hello +&?", code_challenge=CHALLENGE,
             code_challenge_method="S256")


@pytest.fixture
def web(engine):
    app = create_app(engine=engine, origin=BASE, admin_hash=password_hash(PW), internal_token=TOKEN)
    with TestClient(app, base_url=BASE, follow_redirects=False) as c:
        assert c.get(SETTINGS).status_code == 401
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": PW}).is_success
        yield c


def configure(c, redirect=oauth.CALLBACK):
    r = c.post(SETTINGS, headers=HEAD, json={"current_password": PW, "redirect_uri": redirect})
    assert r.status_code == 200, r.text
    return r.json()["client_secret"]


def begin(c, **overrides):
    page = c.get("/oauth/authorize", params={**QUERY, **overrides})
    assert page.status_code == 200, page.text
    assert page.headers["referrer-policy"] == "origin"
    assert "no-store" in page.headers["cache-control"]
    assert "HttpOnly" in page.headers["set-cookie"] and "Secure" in page.headers["set-cookie"]
    tx = re.search('name="tx" value="([^"]+)"', page.text)[1]
    return {"tx": tx, "decision": "allow", "password": PW}


def grant(c, **overrides):
    r = c.post("/oauth/authorize", headers=HEAD, data=begin(c, **overrides))
    assert r.status_code == 303, r.text
    loc = r.headers["location"]
    assert loc.split("?")[0] == overrides.get("redirect_uri", oauth.CALLBACK)
    params = parse_qs(urlsplit(loc).query)
    assert params["state"] == [QUERY["state"]] and params["iss"] == [BASE]
    return dict(grant_type="authorization_code", code_verifier=VERIFIER, code=params["code"][0],
                redirect_uri=loc.split("?")[0], resource=BASE + "/mcp")


def rpc(c, access, publish=False):
    req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    if publish:
        req.update(method="tools/call", params={"name": "publish_daily_report",
            "arguments": {"report": report().model_dump(mode="json")}})
    return c.post("/mcp", json=req, headers={"Authorization": "Bearer " + access,
                  "Accept": "application/json, text/event-stream"})


def test_discovery_and_administration(web):
    assert web.post("/mcp").headers["www-authenticate"] == "Bearer"
    assert web.get("/.well-known/oauth-authorization-server").status_code == 404
    body = {"current_password": PW, "redirect_uri": oauth.CALLBACK}
    assert web.post(SETTINGS, json=body).status_code == 403
    assert web.post(SETTINGS, headers=HEAD, json={**body, "current_password": "wrong"}).status_code == 403
    assert web.post(SETTINGS, headers=HEAD, json={**body, "redirect_uri": "https://other.example/"}).status_code == 400
    secret = configure(web)
    assert secret not in web.get(SETTINGS).text
    challenge = web.post("/mcp").headers["www-authenticate"]
    assert BASE + "/.well-known/oauth-protected-resource/mcp" in challenge
    for suffix in ("", "/mcp"):
        resource = web.get("/.well-known/oauth-protected-resource" + suffix).json()
        assert resource["resource"] == BASE + "/mcp" and resource["authorization_servers"] == [BASE]
    meta = web.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == BASE and meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["authorization_response_iss_parameter_supported"] and "refresh_token" in meta["grant_types_supported"]


def test_end_to_end_expiry_refresh_publish_revoke(web, engine):
    secret = configure(web)
    auth = (oauth.CLIENT, secret)
    data = grant(web, scope="offline_access reports.write")
    r = web.post("/oauth/token", auth=auth, data=data)
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    tokens = r.json()
    assert tokens["expires_in"] == 3600 and tokens["scope"] == "reports.write offline_access"
    refresh, access = tokens["refresh_token"], tokens["access_token"]
    assert web.post("/oauth/token", auth=auth, data=data).json()["error"] == "invalid_grant"
    assert [t["name"] for t in rpc(web, access).json()["result"]["tools"]] == ["publish_daily_report"]
    assert rpc(web, refresh).status_code == 401
    with engine.begin() as conn:
        stored = str(conn.execute(select(oauth.creds)).all()) + str(conn.execute(select(oauth.clients)).all())
        assert all(value not in stored for value in (secret, refresh, access, data["code"]))
        conn.execute(update(oauth.creds).where(oauth.creds.c.kind == "access").values(expires=1))
        conn.execute(update(oauth.creds).where(oauth.creds.c.kind == "refresh").values(expires=int(time.time()) + 100))
    assert rpc(web, access).status_code == 401
    renewal = dict(grant_type="refresh_token", refresh_token=refresh, client_id=oauth.CLIENT, client_secret=secret)
    new = web.post("/oauth/token", data=renewal).json()
    assert new["access_token"] != access and new["refresh_token"] == refresh
    with engine.connect() as conn:
        expiry = conn.scalar(select(oauth.creds.c.expires).where(oauth.creds.c.digest == token_hash(refresh)))
        assert expiry > time.time() + 89 * 86400
    result = rpc(web, new["access_token"], True).json()["result"]
    payload = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    assert payload["success"] and payload["version"] == 1
    assert web.get("/api/v1/publish-logs").json()[0]["token_name"] == "ChatGPT OAuth"
    assert web.post("/oauth/revoke", auth=auth, data={"token": refresh}).is_success
    assert rpc(web, new["access_token"]).status_code == 401
    assert web.post("/oauth/token", data=renewal).json()["error"] == "invalid_grant"


def test_request_binding_and_denial(web):
    configure(web)
    for key, value in (("redirect_uri", oauth.CALLBACK + "/extra"), ("client_id", "wrong"),
                       ("code_challenge_method", "plain"), ("scope", "finance.read"),
                       ("resource", BASE + "/other"), ("state", "")):
        assert web.get("/oauth/authorize", params={**QUERY, key: value}).status_code == 400
    form = begin(web)
    assert web.post("/oauth/authorize", data=form).status_code == 403
    assert web.post("/oauth/authorize", headers=HEAD, data={**form, "password": "bad"}).status_code == 403
    assert web.post("/oauth/authorize", headers=HEAD, data={**form, "tx": "bad"}).status_code == 400
    assert web.cookies.get(COOKIE)
    r = web.post("/oauth/authorize", headers=HEAD, data={**form, "decision": "deny"})
    result = parse_qs(urlsplit(r.headers["location"]).query)
    assert result == {"iss": [BASE], "state": [QUERY["state"]], "error": ["access_denied"]}
    assert web.post("/oauth/authorize", headers=HEAD, data=form).status_code == 403


def test_client_pkce_concurrency_and_reset(web):
    redirect = "https://chatgpt.com/connector/oauth/test_callback"
    auth = (oauth.CLIENT, configure(web, redirect))
    data = grant(web, redirect_uri=redirect)
    assert web.post("/oauth/token", data=data).status_code == 401
    assert web.post("/oauth/token", data=data, auth=(oauth.CLIENT, "bad")).status_code == 401
    for field, value in (("resource", "https://other.example/mcp"), ("scope", "reports.write offline_access"),
                         ("redirect_uri", oauth.CALLBACK), ("code_verifier", "x"*64)):
        assert web.post("/oauth/token", data={**data, field: value}, auth=auth).status_code == 400
    with ThreadPoolExecutor(2) as pool:
        retries = list(pool.map(lambda _: web.post("/oauth/token", data=data, auth=auth), range(2)))
    assert sorted(r.status_code for r in retries) == [200, 400]
    tokens = next(r.json() for r in retries if r.is_success)
    assert web.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": False}).is_success
    assert rpc(web, tokens["access_token"]).status_code == 503
    renewal = dict(grant_type="refresh_token", refresh_token=tokens["refresh_token"])
    assert web.post("/oauth/token", data=renewal, auth=auth).status_code == 404
    assert web.put("/api/v1/settings/mcp", headers=HEAD, json={"enabled": True}).is_success
    new_secret = configure(web)
    assert rpc(web, tokens["access_token"]).status_code == 401
    assert web.post("/oauth/token", data=renewal, auth=(oauth.CLIENT, new_secret)).status_code == 400
    assert configure(web, None) is None
    assert web.post("/mcp").headers["www-authenticate"] == "Bearer"


def test_expired_code_and_refresh_and_duplicate_fields(web, engine):
    auth = (oauth.CLIENT, configure(web))
    expired = grant(web)
    with engine.begin() as conn:
        conn.execute(update(oauth.creds).where(oauth.creds.c.kind == "code").values(expires=1))
    assert web.post("/oauth/token", auth=auth, data=expired).json()["error"] == "invalid_grant"
    data = grant(web)
    duplicate = {**data, "resource": [BASE + "/mcp", BASE + "/mcp"]}
    assert web.post("/oauth/token", auth=auth, data=duplicate).json()["error"] == "invalid_request"
    refresh = web.post("/oauth/token", auth=auth, data=data).json()["refresh_token"]
    with engine.begin() as conn:
        conn.execute(update(oauth.creds).where(oauth.creds.c.kind == "refresh").values(expires=1))
    renewal = dict(grant_type="refresh_token", refresh_token=refresh)
    assert web.post("/oauth/token", auth=auth, data=renewal).json()["error"] == "invalid_grant"


def test_activity_authenticated_failures_recovery_and_individual_revocation(web, engine):
    auth = (oauth.CLIENT, configure(web))
    first = web.post("/oauth/token", auth=auth, data=grant(web)).json()
    second = web.post("/oauth/token", auth=auth, data=grant(web)).json()
    endpoint = SETTINGS + "/activity"
    assert rpc(web, first["access_token"]).is_success
    bad = dict(grant_type="refresh_token", refresh_token="not-a-token")
    assert web.post("/oauth/token", data=bad).status_code == 401
    for _ in range(3):
        assert web.post("/oauth/token", auth=auth, data=bad).status_code == 400
    status = web.get(endpoint).json()
    assert status["failure_count"] == status["consecutive_failures"] == 3
    assert status["events"][0]["error_code"] == "invalid_grant"
    grant_ref = next(g["ref"] for g in status["grants"] if g["access"])
    renewed = web.post("/oauth/token", auth=auth, data={**bad, "refresh_token": first["refresh_token"]}).json()
    status = web.get(endpoint).json()
    assert status["refresh_count"] == 1 and status["consecutive_failures"] == 0
    assert any(g["refreshed"] and g["issued"] for g in status["grants"])
    for secret in (auth[1], first["refresh_token"], renewed["access_token"], "not-a-token", PW):
        assert secret not in json.dumps(status)
    route = SETTINGS + "/grants/" + grant_ref + "/revoke"
    assert web.post(route, json={}).status_code == 403
    assert web.post(route, headers=HEAD, json={}).is_success
    assert rpc(web, first["access_token"]).status_code == 401
    assert rpc(web, renewed["access_token"]).status_code == 401
    assert rpc(web, second["access_token"]).status_code == 200
    assert web.post("/api/v1/logout", headers=HEAD, json={}).is_success
    assert web.get(endpoint).status_code == 401


def test_mcp_preview_quality_and_test_partition(web, engine):
    from backend.db import logs, versions
    auth = (oauth.CLIENT, configure(web))
    access = web.post("/oauth/token", auth=auth, data=grant(web)).json()["access_token"]
    headers = {"Authorization": "Bearer " + access, "Accept": "application/json, text/event-stream"}
    report_data = report(is_test=True).model_dump(mode="json")
    args = {"report": report_data, "dry_run": True}
    body = {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "publish_daily_report", "arguments": args}}

    def send():
        res = web.post("/mcp", headers=headers, json=body).json()["result"]
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    result = send()
    assert result["dry_run"] and result["status"] == "preview"
    assert result["quality"]["counts"]["verified"] == 1
    assert report_data["market_summary"]["conclusion"] not in json.dumps(result)
    with engine.connect() as conn:
        assert conn.execute(select(logs)).first() is None and conn.execute(select(versions)).first() is None
    args["dry_run"] = False
    assert send()["status"] == "created" and send()["status"] == "duplicate"
    with engine.connect() as conn:
        assert conn.scalars(select(logs.c.is_test)).all() == [1, 1]


def test_refresh_between_independent_sessions_and_retries(web, engine):
    from backend.db import logs
    auth = (oauth.CLIENT, configure(web))
    creds = web.post("/oauth/token", auth=auth, data=grant(web)).json()

    def send(name, dry_run=False, invalid=False):
        data = report(report_type=name).model_dump(mode="json")
        if invalid:
            data.pop("market_summary")
        body = {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                "params": {"name": "publish_daily_report", "arguments": {"report": data, "dry_run": dry_run}}}
        headers = {"Authorization": "Bearer "+creds["access_token"], "Accept":"application/json, text/event-stream"}
        result = web.post("/mcp", headers=headers, json=body).json()["result"]
        if invalid:
            assert result["isError"]
            return
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    for session in ("pre_market", "intraday", "post_market"):
        assert send(session, dry_run=True)["projected_status"]=="created"
        result = send(session)
        assert result["status"] == "created" and result["report_type"] == session
        assert result["version"] == 1 and result["quality"]["session"]==session
        creds = web.post("/oauth/token", auth=auth, data={"grant_type":"refresh_token",
                         "refresh_token":creds["refresh_token"]}).json()
        assert send(session)["status"] == "duplicate"
    assert send("daily_market")["status"] == "duplicate"
    send("intraday",dry_run=True,invalid=True)
    send("pre_market",invalid=True)
    with engine.connect() as conn:
        rows = conn.execute(select(logs.c.report_type,logs.c.status).order_by(logs.c.id)).all()
        assert len(rows)==8
        assert rows[-2:] == [("post_market","duplicate"),("pre_market","rejected")]
    assert web.get(SETTINGS + "/activity").json()["refresh_count"] == 3


def test_access_telemetry_coalesces_without_caching_permissions(web, engine):
    from backend.db import oauth_events
    from backend.oauth_activity import ACCESS_LOG_INTERVAL
    auth = (oauth.CLIENT, configure(web))
    issued = web.post("/oauth/token", auth=auth, data=grant(web)).json()
    access = issued["access_token"]
    assert rpc(web, access).is_success
    check = select(oauth_events).where(oauth_events.c.event == "access")
    with engine.connect() as conn:
        first = conn.execute(check).mappings().one()
    assert rpc(web, access).is_success
    with engine.begin() as conn:
        assert conn.execute(check).mappings().one() == first
        conn.execute(update(oauth_events).where(oauth_events.c.event == "access").values(
            occurred_at=first["occurred_at"] - ACCESS_LOG_INTERVAL))
    assert rpc(web, access).is_success
    with engine.connect() as conn:
        assert conn.execute(check).mappings().one()["occurred_at"] >= first["occurred_at"]
    assert web.post("/oauth/revoke", auth=auth, data={"token": issued["refresh_token"]}).is_success
    assert rpc(web, access).status_code == 401


def test_activity_shows_one_expiring_grant_among_healthy_connections(web, engine):
    auth = (oauth.CLIENT, configure(web))
    credentials = [web.post("/oauth/token", auth=auth, data=grant(web)).json() for _ in range(2)]
    with engine.begin() as c:
        c.execute(update(oauth.creds).where(
            oauth.creds.c.digest == token_hash(credentials[0]["refresh_token"])).values(expires=int(time.time())+3600))
    state = web.get(SETTINGS + "/activity").json()
    assert not state["expired"] and not state["expiring"]
    assert state["expiring_count"] == 1 and len(state["grants"]) == 2
