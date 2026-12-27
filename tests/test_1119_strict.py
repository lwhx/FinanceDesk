"""Current template diagnostics, revision and compatible legacy publication."""
import copy

from backend.publication_center import publications
from backend.settings import SettingsSnapshot
from test_archive import DAY, engine
from test_117_market import post
from test_mcp_portfolio import bearer, rpc
from test_oauth import HEAD, PW, web
from test_publication_center import NOW
from test_report_repairs import PATH, counts
from test_row_targets import example

URL = "/api/v1/report-recheck?"


def latest(web, query):
    return web.get(URL+query).json()["items"][0]["quality"]


def draft(data):
    proposal = copy.deepcopy(data)
    proposal.update(base_version=1, generated_at=DAY+"T21:35:00+08:00")
    proposal["market_summary"]["conclusion"] = "revised"
    return dict(trade_date=DAY, report_type="post_market", version=1, report=proposal, require_clean=True)


def inherited():
    data = example()["report"]
    data["is_test"] = False
    for section in ("market_indices", "sector_rankings", "stock_daily", "portfolio_snapshot"):
        data["data_quality"][section]["status"] = "verified"
        for field in ("verification_status", "trade_date", "source_ids"):
            data[section][0].pop(field)
    return data


def test_module_inheritance_compatible_but_not_explicit_or_repairable_by_text(web, engine):
    data = inherited()
    assert post(engine, data, require_clean=True)["success"]
    before = counts(engine)
    verdict = latest(web, "acceptance=true")
    assert verdict["thresholds_met"] and not verdict["met"]
    assert verdict["evidence_missing"] == 12 and verdict["inherited_rows"] == 4
    for suffix in ("", "&summary=true"):
        assert latest(web, "template_check=true"+suffix)["acceptance"] == verdict
    diagnostics = publications(engine, SettingsSnapshot(), days=1, now=NOW, diagnostics=True)["diagnostics"]
    check = diagnostics["post_market"]["latest"]["quality"]
    assert {k: check[k] for k in verdict} == verdict
    proposal = draft(data)
    result = web.post(PATH+"preview", json=proposal, headers=HEAD).json()
    assert result["error_code"] == "quality_review_required"
    assert result["quality"]["acceptance"] == verdict
    coords = result["quality"]["preflight"]["explicit_evidence"]
    assert len(coords) == 12 and all(r["row_numbers"] == [1] for r in coords)
    assert latest(web, "template_check=true")["preflight"]["explicit_evidence"] == coords
    assert counts(engine) == before


def test_strict_template_thresholds_can_never_be_zeroed_or_dropped_on_confirm(web, engine):
    data = example()["report"]
    data["is_test"] = False
    data["sector_rankings"] = []
    data["data_quality"]["sector_rankings"] = {"status": "not_applicable"}
    assert post(engine, data)["success"]
    before = counts(engine)
    proposal = dict(draft(data), min_sectors=0)
    for endpoint in ("preview", "confirm"):
        body = proposal if endpoint == "preview" else dict(proposal, confirmation="none")
        result = web.post(PATH+endpoint, json=body, headers=HEAD).json()
        assert result["error_code"] == "quality_target_missed"
        assert result["quality"]["acceptance"]["failed"] == ["sector_rankings"]
        assert result["quality"]["targets"]["rows"]["sector_rankings"]["minimum"] == 1
    info = latest(web, "template_check=true&summary=true")
    assert info["acceptance"]["failed"] == ["sector_rankings"]
    assert info["targets"]["rows"]["sector_rankings"]["reason"] == "not_applicable"
    assert counts(engine) == before


def test_strict_revision_binds_policy_even_with_matching_numerical_targets(web, engine):
    data = example()["report"]
    data["is_test"] = False
    assert post(engine, data)["success"]
    before = counts(engine)
    proposal = dict(draft(data), min_completeness=1, min_verified=1, min_sectors=1, min_indices=1, min_closes=1)
    result = web.post(PATH+"preview", json=proposal, headers=HEAD).json()
    assert result["quality"]["acceptance"]["met"]
    proposal["confirmation"] = result["repair"]["confirmation"]
    changed = web.post(PATH+"confirm", json=dict(proposal, require_clean=False), headers=HEAD)
    assert changed.status_code == 409 and changed.json()["detail"] == "repair_preview_changed"
    assert counts(engine) == before
    confirmed = web.post(PATH+"confirm", json=proposal, headers=HEAD).json()
    assert confirmed["version"] == 2
    assert confirmed["quality"]["acceptance"] == latest(web, "acceptance=true")


def test_empty_verified_module_strict_counts_match_across_views(web, engine):
    data = example()["report"]
    data.update(news=[], is_test=False)
    assert post(engine, data)["success"]
    detail = latest(web, "template_check=true")
    summary = latest(web, "template_check=true&summary=true")
    assert summary["targets"] == detail["targets"]
    assert summary["targets"]["verified"]["usable"] == summary["counts"]["verified"] - 1
    assert summary["targets"]["verified"]["usable"] == latest(web, "acceptance=true")["verified"]


def test_legacy_mcp_explicit_hint_and_optional_protection(web, engine):
    key = bearer(engine, "reports.write")
    args = dict(example(), report=inherited())
    before = counts(engine)
    result = rpc(web, key, "publish_daily_report", **args)
    assert result["success"] and result["quality"]["preflight"]["evidence_missing"] == 12
    body = dict(expected=False, enabled=True, current_password=PW)
    assert web.put("/api/v1/settings/mcp/publish-guard", headers=HEAD, json=body).is_success
    for preview in (True, False):
        result = rpc(web, key, "publish_daily_report", **dict(args, dry_run=preview))
        assert result["error_code"] == "quality_review_required"
        assert result["quality"]["preflight"]["next_step"] == "review_fields"
    assert counts(engine) == before
