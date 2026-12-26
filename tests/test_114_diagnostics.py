"""Authenticated diagnostics and strict publishing. All external I/O is simulated."""
from contextlib import nullcontext
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, update

from backend import __version__, release_check
from backend.archive import canonical_hash, publish
from backend.db import legacy_tests, reports, versions
from backend.report_spaces import LIVE
from mcp_server import main as standalone
from test_archive import DAY, HEAD, ORIGIN, TOKEN, engine, report
from test_mcp_portfolio import bearer, rpc
from test_oauth import BASE, web
from test_recheck import client, snapshot
from test_reliable_reports import fixture_payload, login

RELEASE = "/api/v1/runtime/release"
MIGRATIONS = "/api/v1/test-migrations"
STABLE = {"draft": False, "prerelease": False, "tag_name": f"v{int(__version__.split('.')[0]) + 1}.0.0"}


@pytest.fixture
def upstream(monkeypatch):
    state = SimpleNamespace(now=0, calls=[], response=httpx.Response(200, json=STABLE))

    def respond(request):
        state.calls.append(request)
        assert request.method == "GET"
        assert str(request.url) == "https://api.github.com/repos/lwhx/FinanceDesk/releases/latest"
        assert {"authorization", "origin", "cookie", "x-financedesk"}.isdisjoint(request.headers)
        if isinstance(state.response, Exception):
            raise state.response
        return state.response

    def mock_client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        assert 0 < kwargs["timeout"] <= 10
        return httpx.Client(transport=httpx.MockTransport(respond), **kwargs)

    clock = SimpleNamespace(monotonic=lambda: state.now, time=lambda: 1700000000 + state.now)
    monkeypatch.setattr(release_check, "time", clock)
    monkeypatch.setattr(release_check, "_cache", None)
    monkeypatch.setattr(release_check, "httpx", SimpleNamespace(Client=mock_client, HTTPError=httpx.HTTPError))
    return state


def test_release_check_is_opt_in_session_only_and_cached(client, upstream):
    assert client.post(RELEASE, headers={**HEAD, "Authorization": "Bearer " + TOKEN}).status_code == 401
    login(client)
    assert client.get("/api/v1/runtime?details=true").is_success
    assert client.post(RELEASE).status_code == 403
    assert client.post(RELEASE, headers={**HEAD, "Origin": "https://other.invalid"}).status_code == 403
    assert not upstream.calls
    response = client.post(RELEASE, headers=HEAD)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"current": __version__, "latest": STABLE["tag_name"], "status": "update",
                               "checked_at": 1700000000}
    upstream.now = 899
    assert client.post(RELEASE, headers=HEAD).json() == response.json()
    assert len(upstream.calls) == 1
    upstream.now = 900
    upstream.response = httpx.Response(200, json={**STABLE, "tag_name": "v" + __version__})
    assert client.post(RELEASE, headers=HEAD).json()["status"] == "current"
    assert len(upstream.calls) == 2


@pytest.mark.parametrize("remote,status", [("v1.2.99", "ahead"), ("v1.10.12", "update"),
                                            ("v1.10.3", "current"), ("v2.0.0", "update")])
def test_release_comparison_is_numeric(monkeypatch, upstream, remote, status):
    monkeypatch.setattr(release_check, "__version__", "1.10.3")
    upstream.response = httpx.Response(200, json={**STABLE, "tag_name": remote})
    assert release_check.latest()["status"] == status


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("private timeout detail"),
    httpx.Response(302, headers={"Location": "https://other.invalid"}),
    httpx.Response(503, text="private upstream error"),
    httpx.Response(200, text="private invalid JSON"),
    httpx.Response(200, json={**STABLE, "draft": True}),
    httpx.Response(200, json={**STABLE, "prerelease": True}),
    httpx.Response(200, json={**STABLE, "tag_name": "v1.02.3"}),
    httpx.Response(200, json={**STABLE, "tag_name": "v1.2.3-rc.1"}),
])
def test_release_failure_is_private_short_lived_and_retryable(upstream, failure):
    upstream.response = failure
    result = release_check.latest()
    assert result == {"current": __version__, "latest": None, "status": "unavailable",
                      "checked_at": 1700000000}
    upstream.now = 29
    assert release_check.latest() == result and len(upstream.calls) == 1
    upstream.now = 30
    upstream.response = httpx.Response(200, json=STABLE)
    assert release_check.latest()["latest"] == STABLE["tag_name"] and len(upstream.calls) == 2


def mixed_day(engine):
    # Populate pre-quarantine storage. New submissions separate test and formal reports automatically.
    originals = {}
    with engine.begin() as conn:
        conn.execute(insert(reports).values(trade_date=DAY, report_type=LIVE, latest_version=3))
        for version in (1, 2, 3):
            payload = report().model_dump(mode="json")
            payload["market_summary"]["conclusion"] = f"private-{version}"
            if version == 2:
                payload["market_summary"]["is_test"] = True
            if version == 3:
                payload["is_test"] = True
            originals[version] = json.dumps(payload, indent=2)
            conn.execute(insert(versions).values(trade_date=DAY, report_type=LIVE, version=version,
                         content_hash=canonical_hash(payload), generated_at=payload["generated_at"],
                         saved_at=payload["generated_at"], payload=originals[version]))
            if version > 1:
                conn.execute(insert(legacy_tests).values(trade_date=DAY, version=version))
    return originals


def test_migration_details_are_restricted_to_pending_versions(client, engine):
    originals = mixed_day(engine)
    route = f"{MIGRATIONS}/{DAY}/"
    assert client.get(route + "2").status_code == 401
    login(client)
    before = snapshot(engine)
    response = client.get(MIGRATIONS)
    assert "private-" not in response.text
    plan, = response.json()
    assert plan["versions"] == [2, 3] and plan["retained"] == [1] and not plan["target_exists"]
    for version, marker in ((2, "market_summary.is_test"), (3, "is_test")):
        response = client.get(route + str(version))
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"trade_date": DAY, "version": version, "markers": [marker],
                                   "original": originals[version]}
    for path in [route + str(i) for i in (0, 1, 4, 2**63)] + [MIGRATIONS + "/2026-01-06/2"]:
        denied = client.get(path)
        assert denied.status_code == 404 and "private-" not in denied.text
    assert snapshot(engine) == before
    assert client.post(MIGRATIONS, headers=HEAD, json=plan).json() == {
        "success": True, "moved": 2, "latest_live": 1}
    assert client.get(route + "2").status_code == 404
    assert client.get("/api/v1/reports/" + DAY).json()["report"] == json.loads(originals[1])
    assert client.get("/api/v1/reports/" + DAY + "?test=1").json()["report"] == json.loads(originals[3])


def test_migration_preview_conflict_and_corrupt_record_are_safe(client, engine):
    # New writes are blocked during quarantine, so seed any existing target first.
    assert publish(engine, report(is_test=True), ORIGIN)["success"]
    mixed_day(engine)
    login(client)
    old = client.get(MIGRATIONS).json()[0]
    with engine.begin() as conn:
        conn.execute(delete(versions).where(versions.c.report_type == LIVE, versions.c.version == 1))
        conn.execute(update(versions).where(versions.c.report_type == LIVE, versions.c.version == 2)
                     .values(payload="private malformed"))
    bad = client.get(f"{MIGRATIONS}/{DAY}/2")
    assert bad.status_code == 409 and "private" not in bad.text
    assert client.post(MIGRATIONS, headers=HEAD, json=old).json()["detail"] == "preview_changed"
    plan = client.get(MIGRATIONS).json()[0]
    assert plan["retained"] == [] and plan["target_exists"]
    before = snapshot(engine)
    assert client.post(MIGRATIONS, headers=HEAD, json=plan).json()["detail"] == "test_archive_exists"
    assert before == snapshot(engine)


@pytest.mark.parametrize("bridge", [False, True], ids=["mounted", "standalone"])
def test_strict_mcp_checks_before_writing_or_notifying(web, engine, monkeypatch, bridge):
    token = bearer(engine, "reports.write")
    gateway = nullcontext(web)
    if bridge:
        original = httpx.AsyncClient
        monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **kw:
                            original(transport=httpx.ASGITransport(app=web.app), **kw))
        gateway = TestClient(standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer=""))
    payload = fixture_payload()
    payload["stock_daily"][0].pop("price_basis")
    payload["market_summary"]["conclusion"] = "private-report"
    name = "publish_daily_report"
    with gateway as mcp:
        schema = rpc(mcp, token)[name]["inputSchema"]
        assert schema["properties"]["require_clean"]["default"] is False
        before = snapshot(engine)
        for dry_run in (True, False):
            blocked = rpc(mcp, token, name, report=payload, dry_run=dry_run, require_clean=True)
            assert blocked["error_code"] == "quality_review_required" and not blocked["success"]
            assert not blocked["report_url"] and "private" not in json.dumps(blocked)
            assert blocked["quality"]["preflight"]["next_step"] == "review_fields"
            assert blocked["quality"]["preflight"]["missing_groups"] == 1
            assert blocked["quality"]["exclusions"][0]["field"] == "price_basis"
            assert snapshot(engine) == before
        assert rpc(mcp, token, name, report=payload, dry_run=True)["status"] == "preview"
        payload["stock_daily"][0]["price_basis"] = "unadjusted"
        preview = rpc(mcp, token, name, report=payload, dry_run=True, require_clean=True)
        assert preview["status"] == "preview" and not preview["report_url"]
        assert preview["quality"]["preflight"]["next_step"] == "no_quality_warnings"
        assert snapshot(engine) == before
        saved = rpc(mcp, token, name, report=payload, require_clean=True)
        assert saved["status"] == "created" and saved["quality"] == preview["quality"]
        assert "private" not in json.dumps(saved) and snapshot(engine) != before
        assert rpc(mcp, token, name, report=payload, require_clean=True)["status"] == "duplicate"


@pytest.mark.parametrize("raw", ["{}", "{"])
def test_refuse_migration_if_any_marker_no_longer_provable(client, engine, raw):
    mixed_day(engine)
    login(client)
    plan, = client.get(MIGRATIONS).json()
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.report_type == LIVE, versions.c.version == 3)
                     .values(payload=raw))
    before = snapshot(engine)
    assert client.post(MIGRATIONS, headers=HEAD, json=plan).status_code == 409
    assert before == snapshot(engine)
