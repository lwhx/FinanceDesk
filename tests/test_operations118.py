from datetime import datetime, timedelta, timezone

from backend import local_drill
from test_archive import engine
from test_oauth import HEAD, PW, web


def test_worker_and_readiness_share_retry_and_claim_clock():
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    for success, days in [(True, 7), (False, 1)]:
        results = [dict(verified=success, at=(now-timedelta(days=days)).isoformat())]
        due = local_drill.schedule(7, results, [], now)
        assert due["due"] and due["retry"] != success and due["next_at"] == now.isoformat()
        assert not local_drill.schedule(7, results, [], now-timedelta(seconds=1))["due"]
        assert local_drill.schedule(7, results, [dict(at=now.isoformat())], now)["claimed"]
        assert not local_drill.schedule(7, results, [dict(at=now.isoformat())], now+timedelta(hours=1))["claimed"]


def test_local_backup_readiness_follows_explicit_policy(web, engine, monkeypatch):
    path = "/api/v1/backups/readiness"
    state = web.get(path).json()
    assert not state["local_schedule"]["due"] and state["policy"]["interval"] == 0
    assert datetime.fromisoformat(state["checked_at"]).tzinfo
    req = dict(mode="local", interval=7, expected=None, current_password=PW)
    assert web.put("/api/v1/backups/drill-policy", json=req, headers=HEAD).is_success
    assert web.get(path).json()["local_schedule"]["due"]
    monkeypatch.setattr(local_drill, "rehearse", lambda _: dict(verified=False, code="snapshot_missing"))
    assert local_drill.run_due(engine)["verified"] is False
    state = web.get(path).json()
    schedule = state["local_schedule"]
    assert not schedule["due"] and not schedule["claimed"] and schedule["retry"]
    assert (datetime.fromisoformat(schedule["next_at"]) -
            datetime.fromisoformat(state["local_history"][0]["at"])) == timedelta(days=1)
