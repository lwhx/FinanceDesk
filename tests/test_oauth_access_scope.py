"""Use effective request permissions, without exposing credentials or guessing from a grant."""
import json
import sqlite3

from backend import oauth
from backend.mcp_permissions import SCOPES, REQUIRES
from backend.webdav_backup import check_database
from test_archive import engine
from test_mcp_portfolio import rpc
from test_oauth import HEAD, PW, SETTINGS, web, grant, configure
from test_unified_migration import _run_alembic


def test_last_access_tracks_narrowing_immediately_and_never_merges_grants(web, engine):
    auth = oauth.CLIENT, configure(web)
    response = web.put(SETTINGS + "/scopes", json={"current_password": PW, "scopes": list(SCOPES)}, headers=HEAD)
    assert response.is_success
    full = web.post("/oauth/token", auth=auth, data=grant(web, scope=" ".join(SCOPES))).json()
    endpoint = SETTINGS + "/activity"
    def current():
        info = web.get(endpoint)
        assert info.is_success
        for key in [full["access_token"], full["refresh_token"], auth[1], "digest", "family"]:
            assert key not in info.text
        return info.json()["grants"][0]
    assert current()["last_access_scopes"] is None
    assert rpc(web, full["access_token"]).keys() == REQUIRES.keys()
    assert set(current()["last_access_scopes"]) == set(SCOPES)
    limited = web.post("/oauth/token", auth=auth, data={
        "grant_type": "refresh_token", "refresh_token": full["refresh_token"], "scope": "reports.write"
    }).json()
    assert set(current()["last_access_scopes"]) == set(SCOPES)
    assert list(rpc(web, limited["access_token"])) == ["publish_daily_report"]
    status = current()
    assert set(status["scopes"]) == set(SCOPES)
    assert status["last_access_scopes"] == ["reports.write"]
    assert status["last_access_expires"] > status["access"]
    assert len(status["active_access"]) == 2
    assert limited["access_token"] not in json.dumps(status)
    assert rpc(web, full["access_token"]).keys() == REQUIRES.keys()
    assert set(current()["last_access_scopes"]) == set(SCOPES)
    web.cookies.clear()
    assert web.get(endpoint).status_code == 401


def test_upgrade_preserves_old_access_events_as_unknown(tmp_path):
    db = tmp_path / "116.db"
    _run_alembic(db, "0017_market_tasks")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO oauth_events(occurred_at,event) VALUES(123,'access')")
    _run_alembic(db, "head")
    _run_alembic(db, "head")
    backup, = tmp_path.glob("116.db.pre-0018-*.bak")
    with sqlite3.connect(backup) as conn:
        assert check_database(conn) == "0017_market_tasks"
    with sqlite3.connect(db) as conn:
        assert check_database(conn) == "0018_oauth_access_scope"
        assert conn.execute("SELECT occurred_at,access_scope FROM oauth_events").fetchall() == [(123, None)]
