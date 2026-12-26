from contextlib import nullcontext

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.db import logs, versions, notification_batches
from backend.quality_targets import Targets, coverage_targets
from mcp_server import main as standalone
from test_archive import engine, report, TOKEN
from test_mcp_portfolio import bearer, rpc
from test_oauth import web, BASE, HEAD


def test_exact_thresholds_and_no_applicable_modules():
    content = {"a": [1], "b": [1]}
    statuses = {"a": "verified", "b": "partial", "c": "pending", "d": "not_applicable"}
    result = coverage_targets(content, statuses, Targets(min_completeness=67, min_verified=33))
    assert result["completeness"] == dict(total=3, usable=2, gaps=["c"], minimum=67, met=False)
    assert result["verified"] == dict(total=3, usable=1, gaps=["b","c"], minimum=33, met=True)
    assert not result["met"]
    assert not coverage_targets({}, {}, Targets(min_verified=1))["met"]
    assert coverage_targets({}, {}, Targets())["met"]
    assert coverage_targets(content, {"a": "verified"}, Targets(min_verified=100))["met"]


@pytest.mark.parametrize("bridge", [False, True])
def test_both_mcp_gateways_enforce_preview_and_commit_targets(web, engine, monkeypatch, bridge):
    token = bearer(engine, "reports.write")
    gateway = nullcontext(web)
    if bridge:
        original = httpx.AsyncClient
        monkeypatch.setattr(standalone.httpx, "AsyncClient", lambda **kw:
                            original(transport=httpx.ASGITransport(app=web.app), **kw))
        gateway = TestClient(standalone.create_mcp_app(backend_url=BASE, internal_token=TOKEN, static_bearer=""))
    with gateway as mcp:
        def call(**params):
            return rpc(mcp, token, "publish_daily_report", report=report().model_dump(mode="json"), **params)
        for dry_run in [True, False]:
            for goal, section in (("min_indices", "market_indices"), ("min_sectors", "sector_rankings"),
                                  ("min_closes", "closes")):
                rejected = call(**{goal: 1}, dry_run=dry_run)
                assert rejected["error_code"] == "quality_target_missed" and not rejected["success"]
                actual = rejected["quality"]["targets"]["rows"][section]
                assert actual == dict(total=0, usable=0, reason="no_data", minimum=1, met=False)
            result = call(min_completeness=100, min_verified=100, dry_run=dry_run)
            assert result["error_code"] == "quality_target_missed" and not result["success"]
            assert result["quality"]["preflight"]["next_step"] == "review_targets"
            assert result["quality"]["targets"]["verified"]["usable"] == 1
            assert "fixture only" not in str(result)
        with engine.connect() as conn:
            for table in (logs, versions, notification_batches):
                assert not conn.execute(select(table)).first()
        assert call(min_verified=1, dry_run=True)["status"] == "preview"
        assert call(min_verified=1)["status"] == "created"
        assert call()["status"] == "duplicate"


def test_targeted_web_import_validation(web, engine):
    body = {"report": report().model_dump(mode="json"), "min_verified": 99}
    for action in ["preview","import"]:
        url = "/api/v1/reports/"+action+"/targets"
        assert web.post(url, json=body).status_code == 403
        for bad in (True, 1.5, "10", 101, -1):
            for key in Targets.model_fields:
                assert web.post(url, json={**body,key:bad}, headers=HEAD).status_code == 422
        assert web.post(url, json=body, headers=HEAD).json()["error_code"] == "quality_target_missed"
    assert web.post(url, json={**body,"min_verified":1}, headers=HEAD).json()["status"] == "created"
