from test_archive import engine
from test_oauth import web
from test_market_data import META,quote
from backend.market_data import ingest,MarketBatch
from test_observations import db,daily,save,D1,D2,D3
from backend.main import create_app
from test_archive import HEAD, ORIGIN, TOKEN
from test_reliable_reports import login
from backend.security import password_hash
from fastapi.testclient import TestClient


def test_candles_web_only_and_price_gaps(db):
    save(db,daily(D1,"10"))
    save(db,daily(D3,"13"))
    ingest(db,MarketBatch(**META,prices=[quote(D2,open="11",low="10",high="12"),quote(D3)],dry_run=False),"web")
    app=create_app(engine=db,origin=ORIGIN,internal_token=TOKEN,admin_hash=password_hash("test-password"))
    url="/api/v1/market/chart?market=SZ&code=000001&limit=20&end_date=2026-01-14"
    with TestClient(app) as c:
        assert c.get(url).status_code==401
        login(c)
        data=c.get(url).json()
        assert data["conflicts"]==[D3.isoformat()]
        assert data["items"][0]["bar"]["source"]=="report"
        assert data["items"][0]["bar"]["open"] is None
        assert data["items"][1]["bar"]["high"]=="12.0000"
        assert data["items"][2]["bar"] is None and data["items"][3]["bar"] is None


def test_only_supplemented_symbols_are_searchable_by_code(web,engine):
    ingest(engine,MarketBatch(**META,prices=[quote(code="000823")],dry_run=False),"web")
    assert web.get("/api/v1/stocks?q=000823").json()==[{"market":"SZ","code":"000823","name":""}]
    assert web.get("/api/v1/market/history?market=SZ&code=000823&limit=10").status_code==200
    assert web.get("/api/v1/market/chart?market=SZ&code=000823&limit=501").status_code==422
