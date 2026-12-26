from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func

from backend.main import create_app
from backend.db import market_daily
from backend.market_data import ingest, MarketBatch, Symbol, coverage_gaps
from backend.portfolio import LedgerError
from backend.schemas import SH
from backend.security import password_hash
from test_archive import engine, ORIGIN, TOKEN
from test_market_data import META, quote
from test_observations import db, daily, save, D1, D2, D3, D4
from test_oauth import web, HEAD
from test_reliable_reports import login


def test_gap_list_excludes_holidays_and_reports_conflicts_separately(db):
    save(db,daily(D1, "10"))
    ingest(db, MarketBatch(**META, prices=[quote(D2,open="11",high="13",low="10"), quote(D3)],
                          dry_run=False), "web")
    # Simulate an existing mismatch via a later non-strict report.
    save(db,daily(D3, "11"))
    app = create_app(engine=db, origin=ORIGIN, admin_hash=password_hash("test-password"), internal_token=TOKEN)
    url = "/api/v1/market/gaps?market=SZ&code=000001&start_date=2026-01-08&end_date=2026-01-14"
    with TestClient(app) as c:
        assert c.get(url).status_code == 401
        login(c)
        r = c.get(url)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        data = r.json()
        assert data["sessions"] == 4 and data["complete"] == 1
        assert data["items"] == [
            {"trade_date": "2026-01-08", "reason": "calendar_missing"},
            {"trade_date": D1.isoformat(), "reason": "ohlc_missing"},
            {"trade_date": D3.isoformat(), "reason": "price_conflict"},
            {"trade_date": D4.isoformat(), "reason": "close_missing"},
        ]
        assert "price_basis" not in r.text and "close\":" not in r.text
        assert c.get(url.replace("2026-01-08","2024-01-08")).status_code == 422


def test_gaps_no_premature_close_or_invalid_row(db):
    draft = daily(D1, "10")
    draft.stock_daily[0]["verification_status"] = "unverified"
    save(db, draft)
    now = datetime(2026,1,9,14,59,tzinfo=SH)
    with db.connect() as conn:
        def inspect(start, end, stamp=now):
            return coverage_gaps(conn, Symbol(market="SZ",code="000001"),start,end,stamp)
        assert inspect(D1,D1)["items"] == []
        assert inspect(D1,D1,now+timedelta(minutes=1))["items"][0]["reason"] == "close_missing"
        with pytest.raises(LedgerError, match="invalid_range"):
            inspect(D1,D2)


def test_preview_bound_to_file_and_current_database(web,engine):
    url = "/api/v1/market/sync"
    body = dict(**META, prices=[quote()])
    plan = web.post(url, headers=HEAD, json=body).json()
    assert plan["status"] == "preview" and plan["prices_added"] == 1
    reviewed = {**body, "dry_run":False, "confirmation":plan["confirmation"]}
    changed = web.post(url, headers=HEAD, json={**reviewed, "prices":[quote(close="13")]})
    assert changed.status_code == 409 and changed.json()["detail"] == "market_preview_changed"
    with engine.connect() as conn:
        assert not conn.scalar(select(func.count()).select_from(market_daily))
    assert web.post(url, headers=HEAD, json=reviewed).json()["status"] == "saved"
    assert web.post(url, headers=HEAD, json=reviewed).status_code == 409
    assert web.post(url, headers=HEAD, json={**body,"dry_run":False}).json()["status"] == "duplicate"
