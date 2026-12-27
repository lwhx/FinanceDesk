"""Exercise live MCP authorization and old installations without production credentials."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, update

from backend import mcp_tokens as tokens
from backend.db import app_settings, mcp_tokens, versions, logs
from backend.monitoring import make_checks, MonitorConfig
from backend.security import token_hash
from test_archive import engine, report
from test_mcp_portfolio import rpc
from test_oauth import HEAD, PW, QUERY, configure, web
from test_117_market import post
from test_row_targets import example

URL = "/api/v1/settings/mcp/tokens"


def change(web, **updates):
    item = web.get(URL).json()[0]
    body = {k: item[k] for k in ("revision", "name", "expires_at", "scopes", "status")}
    body["current_password"] = PW
    return web.put(URL + "/" + str(item["id"]), headers=HEAD, json={**body, **updates})


def test_old_key_reusable_through_edits(engine, web):
    raw = tokens.create_token(engine, "existing")["token"]
    with engine.begin() as conn:
        conn.execute(delete(app_settings).where(app_settings.c.key.like("history.%")))
        conn.execute(update(mcp_tokens).values(legacy_id="old", kind="legacy_bearer"))
    assert rpc(web, raw).keys() == {"publish_daily_report"}
    assert change(web, name="new", current_password="wrong").status_code == 403
    assert change(web, name="new", scopes=["reports.read", "reports.write"], expires_at=None).is_success
    assert "get_daily_report" in rpc(web, raw)
    assert change(web, revision="initial", name="stale").status_code == 409
    assert change(web, status="paused").is_success
    assert web.post("/mcp", headers={"Authorization": "Bearer " + raw}, json={}).status_code == 401
    assert change(web, status="active", scopes=["reports.read"]).is_success
    assert "publish_daily_report" not in rpc(web, raw)
    assert web.post(URL+"/1/revoke", headers=HEAD, json={}).is_success
    assert change(web, status="active").status_code == 409
    audit = web.get(URL+"/1/history")
    assert len(audit.json()) == 4
    assert audit.json()[0]["after"]["status"] == "revoked"
    assert not any(v in audit.text for v in (PW, raw, token_hash(raw)))
    with engine.connect() as conn:
        row = conn.execute(select(mcp_tokens)).one()
        assert row.token_hash == token_hash(raw) and row.legacy_id == "old"


def test_reactivate_expiry_limits_and_validation(engine, web, monkeypatch):
    raw = tokens.create_token(engine, "a")["token"]
    for val in ("", "2027-02-01T00:00:00", "2000-01-01T00:00:00Z"):
        assert not change(web, expires_at=val).is_success
    assert not change(web, scopes=["portfolio.sync"]).is_success
    assert not change(web, scopes=["missing"]).is_success
    with engine.begin() as conn:
        conn.execute(update(mcp_tokens).values(expires_at="2000-01-01T00:00:00Z"))
    assert web.get(URL).json()[0]["expired"]
    assert not change(web, name="invalid").is_success
    monkeypatch.setattr(tokens, "MAX_ACTIVE_TOKENS", 0)
    assert change(web, expires_at=None).status_code == 409
    monkeypatch.setattr(tokens, "MAX_ACTIVE_TOKENS", 1)
    end = datetime.now(timezone.utc) + timedelta(days=30)
    assert change(web, expires_at=end.isoformat()).is_success
    assert web.get(URL).json()[0]["expires_at"] == end.isoformat()
    assert "publish_daily_report" in rpc(web, raw)


def test_preview_does_not_archive_or_log_and_consent_discloses_writes(engine, web):
    configure(web)
    assert "含写入权限" in web.get("/oauth/authorize", params=QUERY).text
    page = web.get("/oauth/authorize", params={**QUERY, "scope": "reports.read"})
    assert "仅申请读取" in page.text and "默认权限不同" in page.text
    raw = tokens.create_token(engine, "preview")["token"]
    assert rpc(web, raw, "publish_daily_report", **example())["success"]
    info = web.get("/api/v1/settings/mcp/catalog").json()["last_preview"]
    assert info["actor"] == "bearer:1" and info["strict"] and info["success"] and info["test"]
    assert "report" not in info and raw not in str(info)
    with engine.connect() as conn:
        assert not conn.execute(select(versions)).first()
        assert not conn.execute(select(logs)).first()


@pytest.mark.parametrize("slot", ["pre_market", "intraday", "post_market"])
def test_strict_empty_and_duplicate_sources(engine, slot):
    payload = report(report_type=slot).model_dump(mode="json")
    payload["data_quality"]["market_summary"]["source_ids"] *= 2
    assert "market_summary.duplicate_source" in post(engine, payload, require_clean=True)["quality"]["warnings"]
    payload["market_summary"] = {}
    payload["data_quality"]["market_summary"] = {"status": "pending"}
    payload["data_sources"] = []
    for dry in (True, False):
        response = post(engine, payload, dry_run=dry, require_clean=True)
        assert response["error_code"] == "quality_review_required"
        assert {"data_sources.no_sources", "market_summary.empty_body"} <= set(response["quality"]["warnings"])
    assert post(engine, payload)["success"]


def test_alert_levels_are_optional_and_only_current_level_matches(engine):
    now = datetime.now(timezone.utc)
    tokens.create_token(engine, "private-name", expires_in_days=20)
    cfg = MonitorConfig()
    with engine.connect() as conn:
        def alerts(days):
            checks = make_checks(conn, now+timedelta(days=days), cfg,
                                 SimpleNamespace(enabled=False, config=None), None, [])
            return [v[-1] for v in checks.values() if v[0] == "credential_deadline" and v[2] == "active"]
        assert not alerts(0)
        cfg.rules["credential_deadline"] = True
        for day, level in [(0, 30), (14, 7), (19.5, 1)]:
            messages = alerts(day)
            assert len(messages) == 1 and f"{level} 天" in messages[0] and "private-name" not in messages[0]
        assert not alerts(21)
