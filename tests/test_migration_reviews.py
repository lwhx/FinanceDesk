"""Version acknowledgements for migration of quarantined reports."""
import json

from sqlalchemy import update

from backend.db import versions
from backend.report_spaces import LIVE
from test_114_diagnostics import MIGRATIONS, mixed_day
from test_archive import DAY, HEAD, engine
from test_recheck import client, snapshot
from test_reliable_reports import login


def test_exact_version_approvals_required_for_reviewed_migration(client, engine):
    originals = mixed_day(engine)
    login(client)
    plan, = client.get(MIGRATIONS).json()
    route = f"{MIGRATIONS}/{DAY}/"

    def inspect(version):
        return client.get(f"{route}{version}?review=true").json()

    def move(reviews):
        return client.post(MIGRATIONS, headers=HEAD, json={**plan, "reviews": reviews})

    second, third = (inspect(version)["review"] for version in (2, 3))
    before = snapshot(engine)
    for reviews in ([], [second], [second, second], [third, second], [second, third, third]):
        response = move(reviews)
        assert response.status_code == 409
        assert response.json()["detail"] in {"pending_reviews_incomplete", "pending_review_changed"}
    assert move(None).status_code == 422
    assert snapshot(engine) == before

    # Even if an invalid external repair leaves the stored content hash unchanged,
    # a previously reviewed original must no longer qualify for migration.
    payload = json.loads(originals[2])
    payload["market_summary"]["conclusion"] = "replaced"
    row = update(versions).where(versions.c.report_type == LIVE, versions.c.version == 2)
    with engine.begin() as conn:
        conn.execute(row.values(payload=json.dumps(payload)))
    before = snapshot(engine)
    assert move([second, third]).json()["detail"] == "pending_review_changed"
    assert snapshot(engine) == before
    refreshed = inspect(2)
    assert refreshed["review"] != second
    assert move([refreshed["review"], third]).json() == {"success": True, "moved": 2, "latest_live": 1}


def test_migration_rechecks_markers_inside_transaction(client, engine):
    originals = mixed_day(engine)
    login(client)
    route = f"{MIGRATIONS}/{DAY}/"
    plan, = client.get(MIGRATIONS).json()
    reviews = [client.get(f"{route}{v}?review=true").json()["review"] for v in plan["versions"]]
    unmarked = json.loads(originals[3])
    unmarked.pop("is_test")
    with engine.begin() as conn:
        conn.execute(update(versions).where(versions.c.version == 3).values(payload=json.dumps(unmarked)))
    assert "review" not in client.get(route + "3?review=true").json()
    before = snapshot(engine)
    response = client.post(MIGRATIONS, headers=HEAD, json={**plan, "reviews": reviews})
    assert response.status_code == 409 and response.json()["detail"] == "pending_marker_changed"
    assert snapshot(engine) == before
