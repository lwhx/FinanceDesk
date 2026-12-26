import json
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.db import versions, logs, notification_batches
from backend.quality_targets import Targets
from backend.report_quality import assess
from backend.schemas import DailyReport
from test_archive import engine, report
from test_oauth import web, HEAD

ROOT = Path(__file__).resolve().parents[1]


def example():
    return json.loads((ROOT / "frontend/src/dotExample.json").read_text(encoding="utf-8"))


def test_dot_example_and_all_row_goals_strictly_pass(web, engine):
    args = example()
    docs = (ROOT / "docs/DOT_PUBLICATION.md").read_text(encoding="utf-8")
    assert json.loads(docs.split("```json")[1].split("```")[0]) == args
    assert args.pop("dry_run") and args["report"]["is_test"] and args["require_clean"]
    response = web.post("/api/v1/reports/preview/targets", json=args, headers=HEAD).json()
    assert response["success"] and response["dry_run"] and response["is_test"]
    q = response["quality"]
    assert q["targets"]["met"] and not q["warnings"] and not q["exclusions"]
    for goal in q["targets"]["rows"].values():
        assert goal == dict(total=1, usable=1, minimum=100, met=True, reason=None)
    with engine.connect() as conn:
        for t in (versions, logs, notification_batches):
            assert not conn.execute(select(t)).first()


def test_exact_counts_partial_evidence_status_and_conflicting_quotes(web, engine):
    draft = example()["report"]
    # Two of three valid indices, one sector row without its individual evidence,
    # and a close that conflicts with the holding of the same security.
    base = draft["market_indices"][0]
    draft["market_indices"] += [dict(base, code="000002"), dict(base, code="000003", source_ids=[])]
    draft["sector_rankings"][0].pop("verification_status")
    draft["stock_daily"][0]["close"] = "12.31"
    payload = DailyReport.model_validate(draft).model_dump(mode="json")
    assert assess(payload, targets=Targets(min_indices=66))["targets"]["met"]
    for name, value, section in (("min_indices",67,"market_indices"), ("min_sectors",1,"sector_rankings"),
                                 ("min_closes",1,"closes")):
        for action in ("preview", "import"):
            refusal = web.post(f"/api/v1/reports/{action}/targets", headers=HEAD,
                               json={"report": draft, name: value}).json()
            assert not refusal["success"] and refusal["error_code"] == "quality_target_missed"
            targets = refusal["quality"]["targets"]
            assert not targets["met"] and targets["rows"][section]["reason"] == "insufficient_coverage"
            assert section in refusal["quality"]["preflight"]["guidance"]
    with engine.connect() as conn:
        assert not conn.execute(select(versions)).first() and not conn.execute(select(logs)).first()


@pytest.mark.parametrize("session", ["pre_market", "intraday", "daily_market", "post_market"])
def test_session_empty_and_not_applicable_goals_are_explicit(session):
    payload = report(report_type=session).model_dump(mode="json")
    payload["data_quality"]["market_indices"] = {"status": "not_applicable"}
    payload["data_quality"]["sector_rankings"] = {"status": "verified", "source_ids": ["example"]}
    assert assess(payload)["targets"]["met"]
    q = assess(payload, targets=Targets(min_indices=1, min_sectors=1, min_closes=1))
    assert q["targets"]["verified_empty"] == ["sector_rankings"]
    goals = q["targets"]["rows"]
    assert goals["market_indices"]["reason"] == "not_applicable"
    assert goals["sector_rankings"]["reason"] == "no_data"
    assert goals["closes"]["reason"] == ("post_market_only" if session in ("pre_market","intraday") else "no_data")
    assert not q["targets"]["met"] and not q["preflight"]["zero_usable"]
    assert set(q["preflight"]["guidance"]) == set(goals)
