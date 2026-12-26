from datetime import date,datetime,timedelta
from sqlalchemy import insert,delete
from fastapi.testclient import TestClient
import pytest
from backend.db import make_engine,metadata,calendar
from backend.schemas import DailyReport,SH
from backend.period_reports import build_period_report
from backend.report_notifications import market_lines
from backend.report_values import market_scope
from backend.report_quality import assess
from backend.archive import publish
from backend.main import create_app
from backend.security import password_hash
from backend.portfolio import LedgerError,add_trade
from test_archive import report,ORIGIN,HEAD,TOKEN
from test_portfolio import trade

START=date(2026,1,5)
NOW=datetime(2026,1,15,21,tzinfo=SH)

@pytest.fixture
def db(tmp_path):
    e=make_engine(tmp_path/"period.db")
    metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(calendar),[dict(trade_date=(START+timedelta(days=i)).isoformat(),
            is_open=int(i%7<5)) for i in range(40)])
    yield e
    e.dispose()

def daily(day,change="1",scope="a-share",method="vendor-v1",include=True,base=None,hour=20):
    ds=day.isoformat()
    data=report().model_dump(mode="json")
    data.update(trade_date=ds,generated_at=ds+f"T{hour:02d}:30:00+08:00",base_version=base)
    data["data_sources"][0].update(data_date=ds,acquired_at=ds+"T16:00:00+08:00")
    data["market_indices"]=[dict(series_id="SH:000001",name="fixture index",pct_change=change)]
    data["sector_rankings"]=[dict(series_id="vendor:sector-01",name="fixture sector",pct_change="2")]
    data["market_funds"]={"market_scope":scope,"net_inflow_method":method,"turnover_cny":"1000.00","net_inflow_cny":"-5.00"}
    data["market_sentiment"]={"advance_count":200,"decline_count":100,"limit_up_count":5}
    data["portfolio_snapshot"]=[dict(market="SZ",code="000001",quantity=100,close="10.00",price_basis="unadjusted",
        market_value_cny="1000.00",unrealized_pnl_cny="10.00",daily_pnl_cny="2.00")]
    data["dragon_tiger_list"]=[dict(market="SZ",code="000001",name="fixture",reason=x) for x in ("one","two")]
    data["news"]=[dict(title="fixture news")]
    data["tomorrow_watchlist"]=[dict(type="stock",market="SZ",code="000001",direction="bullish")]
    for section in ("market_indices","sector_rankings","market_funds","market_sentiment","portfolio_snapshot","dragon_tiger_list"):
        data["data_quality"][section]={"status":"verified","source_ids":["example"]}
    for section in ("news","tomorrow_watchlist"):
        data["data_quality"][section]={"status":"unverified"}
    if not include:
        data["sector_rankings"]=[]
        data["data_quality"]["sector_rankings"]={"status":"pending"}
    return DailyReport.model_validate(data)

def save(db,day,**kw):
    result=publish(db,daily(day,**kw),ORIGIN)
    assert result["success"],result

def weekly(db,now=NOW):
    return build_period_report(db,"week",START,now)

def test_complete_week_exact_compounding_and_coverage(db):
    for i in range(5):
        save(db,START+timedelta(days=i))
    result=weekly(db)
    assert result["coverage"]["complete"] and result["coverage"]["expected_trading_days"]==5
    assert result["indices"]["items"][0]["period_return_pct"]=="5.1010"
    assert result["sectors"]["items"][0]["period_return_pct"]=="10.4081"
    assert result["funds"]["turnover_cny"]["period_sum_cny"]=="5000.00"
    assert result["funds"]["net_inflow_cny"]["period_sum_cny"]=="-25.00"
    assert result["portfolio"]["period_snapshot_daily_pnl_cny"]=="10.00"
    assert result["dragon_tiger"]["entry_count"]==10
    assert result["dragon_tiger"]["stock_day_count"]==5
    assert result["dragon_tiger"]["unique_stocks"]==1
    assert result["daily"][0]["sentiment"]["limit_down_count"] is None
    assert result["events"]["news"]["archived_items"]==5
    assert result["observations"]["watch"]["1"]["total"]==5
    assert result["policy"]["external_calls"] is False

def test_missing_dates_no_complete_metrics_and_latest_version(db):
    save(db,START,change="1")
    save(db,START,change="2",base=1,hour=21)
    save(db,START+timedelta(days=2),change="3",include=False)
    result=weekly(db)
    assert result["coverage"]["archived_days"]==2
    assert result["coverage"]["missing_report_dates"]==["2026-01-06","2026-01-08","2026-01-09"]
    assert result["indices"]["items"][0]["period_return_pct"] is None
    assert result["indices"]["items"][0]["observed_return_pct"]=="5.0600"
    assert result["quality"]["market_indices"]["report_missing"]==3
    assert result["portfolio"]["period_snapshot_daily_pnl_cny"] is None
    assert result["daily"][0]["version"]==2
    assert result["portfolio"]["last_snapshot"] is None
    assert result["observations"]["watch"]["1"]["total"]==2

def test_unknown_calendar_and_definition_conflict(db):
    for i in range(5):
        save(db,START+timedelta(days=i),scope="other" if i==1 else "a-share")
    with db.begin() as c:
        c.execute(delete(calendar).where(calendar.c.trade_date=="2026-01-07"))
    result=weekly(db)
    assert result["coverage"]["expected_trading_days"] is None
    assert result["coverage"]["unknown_calendar_dates"]==["2026-01-07"]
    assert result["coverage"]["excluded_reports"][0]["trade_date"]=="2026-01-07"
    assert result["indices"]["items"][0]["period_return_pct"] is None
    assert result["funds"]["turnover_cny"]["status"]=="definition_conflict"
    assert result["funds"]["turnover_cny"]["observed_sum_cny"] is None
    assert result["observations"]["watch"]["1"]["total"]==4

def test_month_to_date_and_ledger_delta(db):
    save(db,START)
    add_trade(db,trade(day="2026-01-05",side="buy",quantity=100,price="10",fee="5"))
    add_trade(db,trade(day="2026-01-06",side="sell",quantity=100,price="12",fee="5"))
    result=build_period_report(db,"month",START,datetime(2026,1,7,10,tzinfo=SH))
    assert result["start_date"]=="2026-01-01" and result["end_date"]=="2026-01-31"
    assert result["elapsed_through"]=="2026-01-06"
    assert result["period_finished"] is False
    assert result["portfolio"]["ledger"]["realized_pnl_cny"]=="190.00"
    assert result["portfolio"]["ledger"]["fees_cny"]=="10.00"

def test_empty_period_and_api_auth(db):
    result=weekly(db)
    assert result["coverage"]["archived_days"]==0
    assert result["funds"]["turnover_cny"]["period_sum_cny"] is None
    assert result["dragon_tiger"]["entry_count"] is None
    assert result["portfolio"]["ledger"]["realized_pnl_cny"] is None
    with pytest.raises(LedgerError):
        build_period_report(db,"bad",START,NOW)
    app=create_app(engine=db,origin=ORIGIN,admin_hash=password_hash("test-password"),internal_token=TOKEN)
    path="/api/v1/period-reports?kind=week&anchor=2026-01-05"
    with TestClient(app) as client:
        assert client.get(path,headers={"Authorization":"Bearer "+TOKEN}).status_code==401
        assert client.post("/api/v1/login",headers=HEAD,json={"username":"admin","password":"test-password"}).status_code==200
        assert client.get(path).status_code==200
        assert client.get("/api/v1/period-reports?kind=bad&anchor=2026-01-05").status_code==422


def test_legacy_breadth_and_consistent_scope_across_week_and_month(db):
    scopes = ("沪深两市", "SH_SZ", "CN:SSE-SZSE", "沪深", " 沪深两市 ")
    for i, scope in enumerate(scopes):
        data = daily(START + timedelta(days=i), scope=scope).model_dump(mode="json")
        if i == 0:
            data["market_sentiment"] = {"up_count": 2943, "down_count": "2380",
                                        "limit_up_count": 62, "limit_down_count": 14}
            data["market_funds"]["amount_cny"] = 1000
        elif i == 1:
            data["market_sentiment"].update(advance_count=0, up_count="0", down_count="100")
        result = publish(db, DailyReport.model_validate(data), ORIGIN)
        assert result["success"] and not result["quality"]["warnings"]
        assert result["quality"]["statistics"]["turnover"]
        assert any("1,000.00 元" in line for line in market_lines(data, data["trade_date"]))

    for kind in ("week", "month"):
        result = build_period_report(db, kind, START, NOW)
        assert result["daily"][0]["sentiment"] == {"advance_count": 2943, "decline_count": 2380,
                                                   "limit_up_count": 62, "limit_down_count": 14}
        assert result["daily"][1]["sentiment"]["advance_count"] == 0
        assert result["daily"][1]["sentiment"]["decline_count"] == 100
        turnover = result["funds"]["turnover_cny"]
        assert turnover["scope"] == "SH_SZ" and turnover["observed_sum_cny"] == "5000.00"
        # The fixture starts on Jan 5, so the month has unknown calendar days.
        assert turnover["period_sum_cny"] == ("5000.00" if kind == "week" else None)


def test_identifiers_with_distinct_coverage_or_method_stay_separate(db):
    assert market_scope("沪深京三市") == market_scope("沪深北") == market_scope("CN:SSE-SZSE-BSE") == "SH_SZ_BJ"
    assert market_scope("沪深两市") != market_scope("沪深北三市")
    assert market_scope("A 股") == "a-share"
    assert market_scope("provider:custom") == "provider:custom"
    for invalid in (None, [], {}, "沪深两市（部分股票）", "含北交所", "SH SZ", ""):
        assert market_scope(invalid) is None
    save(db, START, scope="沪深两市")
    save(db, START + timedelta(days=1), scope="CN:SSE-SZSE", method="vendor-v2")
    first = weekly(db)["funds"]
    assert first["turnover_cny"]["observed_sum_cny"] == "2000.00"
    assert first["net_inflow_cny"]["status"] == "definition_conflict"
    save(db, START + timedelta(days=2), scope="沪深京")
    for metric in weekly(db)["funds"].values():
        assert metric["status"] == "definition_conflict" and metric["observed_sum_cny"] is None


def test_legacy_values_still_require_same_day_verified_section(db):
    for i in range(2):
        data = daily(START + timedelta(days=i), scope="沪深两市").model_dump(mode="json")
        data["market_sentiment"] = {"up_count": 2146, "down_count": 3261}
        for section in ("market_funds", "market_sentiment"):
            if i == 0:
                data["data_quality"][section]["status"] = "partial"
            else:
                data[section]["trade_date"] = START.isoformat()
        assert publish(db, DailyReport.model_validate(data), ORIGIN)["success"]
        assert not assess(data)["statistics"]["turnover"]
        assert not any("报告成交额" in line for line in market_lines(data, data["trade_date"]))
    for day in weekly(db)["daily"][:2]:
        assert all(value is None for value in day["sentiment"].values())
        assert day["funds"]["turnover_cny"] is None and day["funds"]["net_inflow_cny"] is None


def test_inconsistent_fund_units_never_inflate_totals_or_notifications(db):
    for i, units in enumerate((
        {"turnover_cny_unit": "亿元"},
        {"amount_cny": "1000", "amount_cny_unit": "USD"},
        {"unit": "万元", "turnover_cny_unit": "元"},
        {"turnover_cny_unit": "人民币元", "net_inflow_cny_unit": "RMB"},
        {"unit": "CNY"},
    )):
        data = daily(START + timedelta(days=i)).model_dump(mode="json")
        data["market_funds"].update(units)
        saved = publish(db, DailyReport.model_validate(data), ORIGIN)
        assert saved["success"]
        stats = saved["quality"]["statistics"]
        assert stats["turnover"] == (i >= 2)
        assert stats["net_inflow"] == (i != 2)
        assert any("报告成交额" in line for line in market_lines(data, data["trade_date"])) == (i >= 2)
    funds = weekly(db)["funds"]
    assert funds["turnover_cny"]["observed_sum_cny"] == "3000.00"
    assert funds["net_inflow_cny"]["observed_sum_cny"] == "-20.00"
    assert all(metric["period_sum_cny"] is None for metric in funds.values())


@pytest.mark.parametrize("evidence,reason", [
    ({"verification_status": "unverified"}, "unverified"),
    ({"source_ids": ["unknown"]}, "unverified_source"),
    ({"source_ids": ["other"]}, "unverified_source"),
    ({"source_ids": ["example", "example"]}, "unverified_source"),
    ({"source_ids": []}, "unverified_source"),
    ({"source_ids": [{}]}, "unverified_source"),
    ({"trade_date": "2026-01-02"}, "wrong_day"),
])
def test_explicit_evidence_overrides_verified_module_for_all_market_rows(db, evidence, reason):
    body = daily(START).model_dump(mode="json")
    body["data_sources"].append({**body["data_sources"][0], "id": "other"})
    for section in ("market_indices", "sector_rankings"):
        body[section][0].update(evidence)
    for section in ("market_funds", "market_sentiment"):
        body[section].update(evidence)
    result = publish(db, DailyReport.model_validate(body), ORIGIN)
    assert result["success"]
    quality = result["quality"]
    for section in ("market_indices", "sector_rankings", "market_funds", "market_sentiment"):
        assert section + "." + reason in quality["warnings"]
    assert not quality["statistics"]["turnover"] and not quality["statistics"]["net_inflow"]
    assert market_lines(body, START.isoformat()) == []
    for kind in ("week", "month"):
        summary = build_period_report(db, kind, START, NOW)
        assert all(x is None for x in summary["daily"][0]["sentiment"].values())
        assert all(x is None for x in summary["daily"][0]["funds"].values())
        assert not summary["indices"]["items"][0]["covered_days"]
        assert not summary["sectors"]["items"][0]["covered_days"]


def test_source_inheritance_and_legacy_names_with_tiny_price_moves(db):
    body = daily(START).model_dump(mode="json")
    body["market_indices"] = [{"market": "SH", "code": "000001", "index_name": "上证指数",
                               "pct_change": 0.00001, "change_pct": "0.00001"}]
    body["sector_rankings"] = [{"thscode": "881001.TI", "sector_name": "芯片",
                                "pct_change": -0.00000001, "change_pct": "-0.00000001"}]
    for section in ("market_funds", "market_sentiment"):
        body[section].update(trade_date=START.isoformat(), verification_status="verified", source_ids=["example"])
    result = publish(db, DailyReport.model_validate(body), ORIGIN)
    assert result["success"] and not result["quality"]["warnings"]
    summary = weekly(db)
    assert summary["daily"][0]["sentiment"]["advance_count"] == 200
    assert summary["funds"]["turnover_cny"]["observed_sum_cny"] == "1000.00"
    for key, name, change in (("indices", "上证指数", "0.00001"), ("sectors", "芯片", "-0.00000001")):
        item = summary[key]["items"][0]
        assert item["name"] == name and item["observed_return_pct"] == change
    for invalid in (0.000000001, "1e-5"):
        body["market_indices"][0]["pct_change"] = invalid
        assert "market_indices.invalid_value" in assess(body)["warnings"]
    # A damaged historical source record cannot silently validate inherited rows.
    body["data_sources"][0]["data_date"] = "2026-01-02"
    assert market_lines(body, START.isoformat()) == []
