"""Manual formal revisions require their own preview and a current base."""
import json

from sqlalchemy import func, select

from backend.archive import publish
from backend.db import logs, versions, notification_batches
from test_archive import DAY, ORIGIN, engine, report
from test_oauth import web, HEAD

PATH = "/api/v1/report-repairs/"


def draft():
    body = report(market_summary={"conclusion": "proposal only"}, base_version=1,
                  generated_at=DAY+"T21:00:00+08:00").model_dump(mode="json")
    body["market_indices"] = [{"code": "000001", "market": "SH", "pct_change": 1}]
    body["data_quality"]["market_indices"] = {"status": "verified", "source_ids": ["example"]}
    return {"trade_date": DAY, "report_type": "post_market", "version": 1, "report": body, "min_indices": 100}


def counts(engine):
    with engine.connect() as conn:
        return tuple(conn.scalar(select(func.count()).select_from(t)) for t in (versions, logs, notification_batches))


def test_repair_confirmation_is_bound_and_never_overwrites(web, engine):
    publish(engine, report(), ORIGIN)
    proposal = draft()
    baseline = counts(engine)
    assert web.post(PATH+"preview", json=proposal).status_code == 403
    assert web.post(PATH+"confirm", json=proposal, headers=HEAD).status_code == 422
    result = web.post(PATH+"preview", json=proposal, headers=HEAD).json()
    assert result["projected_status"] == "updated" and result["version"] == 2
    assert "proposal only" not in str(result) and "fixture only" not in str(result)
    review = result["repair"]
    assert [d["section"] for d in review["changes"]] == ["market_summary", "market_indices"]
    assert review["changes"][1]["changed_rows"] == [1]
    assert not review["sources_changed"]
    assert review["previous_statistics"]["market_indices"] == {"usable": 0, "total": 0}
    assert result["quality"]["statistics"]["market_indices"] == {"usable": 1, "total": 1}
    confirmed = {**proposal, "confirmation": review["confirmation"]}
    for change in ({"confirmation": "wrong"}, {"min_indices": 99},
                   {"report": {**proposal["report"], "market_summary": {"conclusion": "substitute"}}}):
        bad = web.post(PATH+"confirm", json={**confirmed, **change}, headers=HEAD)
        assert bad.status_code == 409 and bad.json()["detail"] == "repair_preview_changed"
    assert baseline == counts(engine)
    receipt = web.post(PATH+"confirm", json=confirmed, headers=HEAD).json()
    assert receipt["status"] == "updated" and receipt["version"] == 2 and "repair" not in receipt
    replay = web.post(PATH+"confirm", json=confirmed, headers=HEAD).json()
    assert not replay["success"] and replay["error_code"] == "base_version_mismatch"
    with engine.connect() as conn:
        rows = [json.loads(r.payload)["market_summary"]["conclusion"] for r in
                conn.execute(select(versions).order_by(versions.c.version))]
        assert rows == ["test fixture only", "proposal only"]


def test_preview_rejects_test_mismatch_duplicate_and_missing_base(web, engine):
    proposal = draft()
    def preview(**kw):
        return web.post(PATH+"preview", json={**proposal, **kw}, headers=HEAD)
    for change in ({"version": 2}, {"trade_date": "2026-01-06"}, {"report_type": "intraday"},
                   {"report": {**proposal["report"], "is_test": True}},
                   {"report": {**proposal["report"], "market_summary": {"is_test": True}}}):
        assert preview(**change).status_code == 422
    assert preview().json()["error_code"] == "base_version_mismatch"
    publish(engine, report(), ORIGIN)
    baseline = counts(engine)
    duplicate = report(base_version=1, generated_at=DAY+"T21:30:00+08:00").model_dump(mode="json")
    for result, code in [(preview(min_indices=0, report=duplicate).json(), "repair_duplicate"),
                         (preview(min_sectors=1).json(), "quality_target_missed")]:
        assert not result["success"] and result["error_code"] == code and "repair" not in result
    assert baseline == counts(engine)
