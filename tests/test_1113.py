import json

import pytest

from backend import oauth
from backend.quality_targets import Targets, coverage_targets
from test_archive import DAY, engine
from test_oauth import HEAD, SETTINGS, configure, grant, web
from test_mcp_portfolio import rpc, bearer, archive, trade, BODY
from test_117_market import post
from test_report_repairs import counts, PATH
from test_row_targets import example


def test_usage_separates_oauth_and_bearer_and_redacts_arguments(web, engine):
    auth = oauth.CLIENT, configure(web)
    token = web.post("/oauth/token", data=grant(web), auth=auth).json()["access_token"]
    assert len(rpc(web, token)) == 1
    old = bearer(engine, "reports.write")
    assert len(rpc(web, old)) == 1
    assert not rpc(web, old, "get_portfolio")["success"]
    url = "/api/v1/settings/mcp/catalog"
    usage = web.get(url).json()["usage"]
    actor = next(k for k in usage if k.startswith("bearer:"))
    assert usage[actor]["discovery"]["count"] == 1
    assert usage[actor]["call"]["ok"] is False
    args = example()
    args["report"]["market_summary"]["conclusion"] = "private-never-echo"
    before = counts(engine)
    assert rpc(web, token, "publish_daily_report", **args)["success"]
    grant_info = web.get(SETTINGS + "/activity").json()["grants"][0]
    p = grant_info["usage"]["publication"]
    assert p["ok"] and p["strict"] and p["preview"] and p["missing"] == []
    assert counts(engine) == before
    args.pop("require_clean")
    assert rpc(web, old, "publish_daily_report", **args)["success"]
    usage = web.get(url).json()["usage"]
    assert usage[actor]["publication"]["missing"] == ["require_clean"]
    assert usage["oauth:" + grant_info["ref"]]["publication"] == p
    for secret in [token, old, "private-never-echo", "demo_fixture"]:
        assert secret not in json.dumps(usage)


@pytest.mark.parametrize("placeholder", [" **待补** ", "暂无。", "TODO", "---"])
def test_placeholder_blocked_in_strict_mode_only(web, engine, placeholder):
    args = example()
    args.pop("dry_run")
    args["report"].update(market_summary={"conclusion": placeholder}, ai_analysis={"text": "..."})
    result = web.post("/api/v1/reports/preview/targets", json=args, headers=HEAD).json()
    assert not result["success"] and "market_summary.placeholder" in result["quality"]["warnings"]
    args["require_clean"] = False
    assert web.post("/api/v1/reports/preview/targets", json=args, headers=HEAD).json()["success"]


def test_empty_verified_does_not_raise_strict_ratio():
    modules = {"news": "verified", "market_summary": "verified"}
    data = {"news": [{"trade_date": DAY, "source_ids": ["demo"]}], "market_summary": {"up_count": 0}}
    goals = coverage_targets(data, modules, Targets(min_verified=100), strict=True)
    assert goals["verified"]["usable"] == 1 and not goals["met"]


def test_structured_repair_only_after_confirm(web, engine):
    report = example()["report"]
    report["is_test"] = False
    report["market_summary"]["big"] = 2**54 + 1
    del report["market_indices"][0]["source_ids"]
    assert post(engine, report)["success"]
    base = dict(trade_date=DAY, report_type="post_market", version=1)
    selected = dict(**base, section="market_indices", rows=[1], source_ids=["demo"], reviewed=True)
    before = counts(engine)
    for change in ({"rows": [1, 1]}, {"source_ids": ["wrong"]}, {"reviewed": False}, {"rows": [2]}):
        assert web.post(PATH+"evidence", json={**selected, **change}, headers=HEAD).status_code == 422
    draft = web.post(PATH+"evidence", json=selected, headers=HEAD).json()
    assert draft["changes"] == [{"row": 1, "fields": ["source_ids"]}]
    fixed = json.loads(draft["raw"])
    assert fixed["market_summary"]["big"] == 2**54 + 1
    assert fixed["market_indices"][0]["source_ids"] == ["demo"]
    proposal = {**base, "report": fixed}
    preview = web.post(PATH+"preview", json=proposal, headers=HEAD).json()
    assert preview["success"] and counts(engine) == before
    proposal["confirmation"] = preview["repair"]["confirmation"]
    assert web.post(PATH+"confirm", json=proposal, headers=HEAD).json()["version"] == 2
    assert web.post(PATH+"evidence", json=selected, headers=HEAD).status_code == 409


def test_position_comparison_differing_books_and_missing_dates(web, engine):
    path = "/api/v1/portfolio/reconcile?as_of="
    trade(engine)
    archive(engine, qty=160)
    token = bearer(engine, "portfolio.read", "portfolio.sync")
    preview = rpc(web, token, "sync_portfolio", **BODY)
    assert rpc(web, token, "sync_portfolio", **BODY, dry_run=False, confirmation=preview["confirmation"])["success"]
    info = web.get(path+DAY+"&report_version=1").json()
    assert info["rows"] == [dict(symbol="SZ000823", ledger=200, synced=200, report=160, state="different")]
    later = web.get(path+"2026-01-06").json()
    assert later["rows"][0]["synced"] is None and later["rows"][0]["state"] == "unknown"
    assert not later["available"]["report"]
