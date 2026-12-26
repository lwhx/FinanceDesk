"""Read-only weekly/monthly summaries over consistent SQLite snapshots.

No external data, inference of missing calendar dates, or AI generation.
"""
import calendar as month_calendar
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

from sqlalchemy import and_, select
from .db import calendar, versions, trades
from .report_spaces import live_reports as reports
from .schemas import SECTION_NAMES, SH, valid_symbol
from .report_values import RowEvidence, identifier, market_scope, number, series_readings
from .portfolio import LedgerError, active_rows, replay, fmt, snapshot_totals
from .observations import verify_observations

FLOW_FIELDS = ("turnover_cny", "net_inflow_cny")
TURNOVER_FIELDS = ("turnover_cny", "amount_cny")
SENTIMENT_FIELDS = {
    "advance_count": ("advance_count", "up_count"),
    "decline_count": ("decline_count", "down_count"),
    "limit_up_count": ("limit_up_count",),
    "limit_down_count": ("limit_down_count",),
}
EVENT_SECTIONS = ("news", "announcements", "risk_alerts", "market_events")
SERIES_SECTIONS = ("market_indices", "sector_rankings")
QUALITY = ("verified", "partial", "pending", "unverified", "failed", "not_applicable")


def period_bounds(kind, anchor):
    if kind == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=6)
    if kind == "month":
        return anchor.replace(day=1), anchor.replace(day=month_calendar.monthrange(anchor.year, anchor.month)[1])
    raise LedgerError("invalid_period_kind",422)


def date_range(start, end):
    return [start+timedelta(days=i) for i in range(max(0,(end-start).days+1))]


def amount(value, signed=True):
    return number(value,"-999999999999999999" if signed else "0","999999999999999999",2)


def count(value):
    if isinstance(value,bool):
        return None
    if isinstance(value,int) and 0<=value<=100000000:
        return value
    if isinstance(value,str) and re.fullmatch(r"[0-9]{1,9}",value):
        return count(int(value))
    return None


def string(value, maximum=200):
    return value[:maximum].strip() if isinstance(value,str) else ""


def verified(record, section):
    return record["payload"].get("data_quality",{}).get(section,{}).get("status")=="verified"


def decimal_pct(value):
    if value and abs(value) < Decimal("0.00005"):
        # Preserve small non-zero moves which would otherwise display as 0.0000.
        rounded = value.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
        return format(rounded, "f").rstrip("0") if rounded else "0.0000"
    return format(value.quantize(Decimal("0.0001"),rounding=ROUND_HALF_UP),"f")


def compound(values):
    with localcontext() as ctx:
        ctx.prec=128
        factor=Decimal(1)
        for value in values:
            factor*=1+value/100
        return decimal_pct((factor-1)*100)


def series_summary(records, section, expected, calendar_complete):
    per_series = {}
    alternate_name = "index_name" if section == "market_indices" else "sector_name"
    for record in records:
        day = record["trade_date"]
        payload = record["payload"]
        whole_section = verified(record, section)
        grouped = defaultdict(list)
        for row, reading in zip(payload.get(section, []), series_readings(payload, section, day, saved_at=record.get("saved_at"))):
            if reading.key and (whole_section or reading.value is not None):
                grouped[reading.key].append((row, reading))
        for key, entries in grouped.items():
            item = per_series.setdefault(key, {"series_id": key, "name": key, "values": {},
                                               "conflict_days": [], "listed_days": 0})
            item["listed_days"] += 1
            labels = {string(row.get("name")) or string(row.get(alternate_name)) for row, _ in entries}
            labels.discard("")
            if len(labels) == 1:
                item["name"] = next(iter(labels))
            if len(entries) != 1:
                item["conflict_days"].append(day)
                continue
            reading = entries[0][1]
            if reading.value is not None:
                item["values"][day] = reading.value
    items=[]
    for item in per_series.values():
        values=item.pop("values")
        complete=bool(expected) and calendar_complete and len(values)==len(expected)
        items.append({**item,"covered_days":len(values),"expected_days":len(expected) if calendar_complete else None,
                      "observed_return_pct":compound(values.values()) if values else None,
                      "period_return_pct":compound(values.values()) if complete else None,
                      "positive_days":sum(v>0 for v in values.values()),
                      "negative_days":sum(v<0 for v in values.values()),
                      "status":"complete" if complete else "partial" if values else "missing"})
    # Complete series first, ranked by complete-period change; no ranking of sparse samples.
    items.sort(key=lambda x:(x["period_return_pct"] is None,
        -Decimal(x["period_return_pct"]) if x["period_return_pct"] is not None else 0,x["series_id"]))
    return {"series_count":len(items),"complete_count":sum(x["status"]=="complete" for x in items),
            "items":items[:100],"truncated":len(items)>100}


def invalid_amount_unit(row, key):
    # A field-specific unit takes precedence over a shared row unit. Values
    # without an explicit unit already have the *_cny contract (yuan).
    unit_key = key + "_unit" if key + "_unit" in row else "unit"
    if key in row and unit_key in row and row[unit_key] not in ("元", "人民币元", "CNY", "RMB"):
        return unit_key
    return None


def turnover_value(row):
    # Only market_funds has this alias. Never aggregate individual index amounts.
    if any(invalid_amount_unit(row, key) for key in TURNOVER_FIELDS):
        return None
    values = {amount(row[key], signed=False) for key in TURNOVER_FIELDS if key in row}
    return next(iter(values)) if len(values) == 1 else None


def aggregate_problems(payload, section, day, *, saved_at=None):
    return RowEvidence(payload, section, day, saved_at=saved_at).problems(payload.get(section, {}), require_section=True)


def daily_flow(record):
    row=record["payload"].get("market_funds",{})
    day=record["trade_date"]
    if aggregate_problems(record["payload"], "market_funds", day, saved_at=record.get("saved_at")):
        return {"scope":None,"method":None,"turnover_cny":None,"net_inflow_cny":None}
    scope=market_scope(row.get("market_scope"))
    method=identifier(row.get("net_inflow_method"))
    turnover=turnover_value(row) if scope else None
    net = (amount(row.get("net_inflow_cny"))
           if scope and method and not invalid_amount_unit(row, "net_inflow_cny") else None)
    return {"scope":scope,"method":method,"turnover_cny":fmt(turnover) if turnover is not None else None,
            "net_inflow_cny":fmt(net) if net is not None else None}


def flow_totals(days, expected, calendar_complete):
    output={}
    for field in FLOW_FIELDS:
        values=[d["funds"] for d in days if d["funds"][field] is not None]
        definitions={(v["scope"],v["method"] if field=="net_inflow_cny" else None) for v in values}
        consistent=len(definitions)==1
        observed=sum((Decimal(v[field]) for v in values),Decimal(0)) if values and consistent else None
        complete=calendar_complete and bool(expected) and len(values)==len(expected) and consistent
        output[field]={"covered_days":len(values),"expected_days":len(expected) if calendar_complete else None,
            "scope":next(iter(definitions))[0] if consistent else None,
            "method":next(iter(definitions))[1] if consistent else None,
            "observed_sum_cny":fmt(observed) if observed is not None else None,
            "period_sum_cny":fmt(observed) if complete else None,
            "status":"complete" if complete else "definition_conflict" if len(definitions)>1
                else "partial" if values else "missing"}
    return output


def sentiment_counts(row):
    """Return canonical breadth counts and field-only diagnostics for supplied values."""
    result = dict.fromkeys(SENTIMENT_FIELDS)
    issues = []
    for field, aliases in SENTIMENT_FIELDS.items():
        supplied = {key: count(row[key]) for key in aliases if key in row}
        if not supplied:
            continue
        invalid = [key for key, value in supplied.items() if value is None]
        if invalid:
            issues.append(("invalid_count", " / ".join(invalid)))
        elif len(set(supplied.values())) > 1:
            issues.append(("count_conflict", " / ".join(supplied)))
        else:
            result[field] = next(iter(supplied.values()))
    return result, issues


def daily_sentiment(record):
    row = record["payload"].get("market_sentiment", {})
    if aggregate_problems(record["payload"], "market_sentiment", record["trade_date"], saved_at=record.get("saved_at")):
        return dict.fromkeys(SENTIMENT_FIELDS)
    return sentiment_counts(row)[0]


def dragon_summary(records, expected, calendar_complete):
    entries=0
    covered=0
    stocks={}
    for record in records:
        if not verified(record,"dragon_tiger_list"):
            continue
        day=record["trade_date"]
        rows=record["payload"].get("dragon_tiger_list",[])
        # A verified empty list is a valid observation; malformed/mismatched rows are not.
        evidence = RowEvidence(record["payload"], "dragon_tiger_list", day, saved_at=record.get("saved_at"))
        if ((not rows and evidence.problems({}))
                or any(not valid_symbol(row) or evidence.problems(row) for row in rows)):
            continue
        covered+=1
        entries+=len(rows)
        for row in rows:
            key=(row["market"],row["code"])
            item=stocks.setdefault(key,{"market":key[0],"code":key[1],"name":"","dates":set(),"entries":0})
            item["name"]=string(row.get("name")) or item["name"]
            item["dates"].add(day)
            item["entries"]+=1
    ranked=sorted(stocks.values(),key=lambda x:(-len(x["dates"]),x["market"],x["code"]))
    items=[{**row,"appearance_days":len(row["dates"]),"dates":sorted(row["dates"])} for row in ranked[:50]]
    return {"covered_days":covered,"expected_days":len(expected) if calendar_complete else None,
            "complete":calendar_complete and bool(expected) and covered==len(expected),
            "entry_count":entries if covered else None,"unique_stocks":len(stocks) if covered else None,
            "stock_day_count":sum(len(r["dates"]) for r in ranked) if covered else None,
            "items":items,"truncated":len(ranked)>50}


def events_summary(records):
    result={}
    for section in EVENT_SECTIONS:
        items=[]
        total=0
        for record in reversed(records):
            payload=record["payload"]
            quality=payload.get("data_quality",{}).get(section,{}).get("status","unverified")
            for idx,row in enumerate(payload.get(section,[])):
                total+=1
                if len(items)>=30:
                    continue
                items.append({"report_date":record["trade_date"],"version":record["version"],
                    "row_index":idx,"quality":quality,
                    "title":string(row.get("title") or row.get("name") or row.get("risk") or row.get("reason"),300),
                    "summary":string(row.get("summary") or row.get("analysis") or row.get("reason") or row.get("description"),1000),
                    "published_at":string(row.get("published_at"),80),
                    "market":row["market"] if valid_symbol(row) else None,
                    "code":row["code"] if valid_symbol(row) else None,
                    "url":string(row.get("url"),2000)})
        result[section]={"archived_items":total,"items":items,"truncated":total>len(items)}
    return result


def ledger_period(conn,start,end):
    if end<start:
        return {"initialized":False,"buy_count":0,"sell_count":0,"opening_count":0,"fees_cny":None,"realized_pnl_cny":None}
    before=replay(active_rows(conn,through=(start-timedelta(days=1)).isoformat()))
    after=replay(active_rows(conn,through=end.isoformat()))
    entries=Counter(conn.execute(select(trades.c.side).where(trades.c.voided_at.is_(None),
        trades.c.trade_date>=start.isoformat(),trades.c.trade_date<=end.isoformat())).scalars())
    def delta(field):
        return sum((getattr(p,field) for p in after.values()),Decimal(0))-sum(
            (getattr(p,field) for p in before.values()),Decimal(0))
    return {"initialized":bool(after),"buy_count":entries["buy"],"sell_count":entries["sell"],
            "opening_count":entries["opening"],"fees_cny":fmt(delta("fees")) if after else None,
            "realized_pnl_cny":fmt(delta("realized")) if after else None}


def build_period_report(engine,kind,anchor,now=None):
    now=(now or datetime.now(SH)).astimezone(SH)
    if anchor>now.date() or anchor<date(1990,1,1):
        raise LedgerError("invalid_period_date",422)
    start,end=period_bounds(kind,anchor)
    # A current period is elapsed through the most recent possible closed session.
    cutoff=now.date() if now.time()>=time(15,0) else now.date()-timedelta(days=1)
    elapsed=min(end,cutoff)
    elapsed_days=date_range(start,elapsed)
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        calendar_map=dict(conn.execute(select(calendar.c.trade_date,calendar.c.is_open).where(
            calendar.c.trade_date>=start.isoformat(),calendar.c.trade_date<=end.isoformat())).all())
        day_keys=[d.isoformat() for d in elapsed_days]
        expected=[d for d in day_keys if calendar_map.get(d)==1]
        unknown=[d for d in day_keys if calendar_map.get(d) not in (0,1)]
        complete_calendar=not unknown
        join=reports.join(versions,and_(reports.c.trade_date==versions.c.trade_date,
            reports.c.report_type==versions.c.report_type,reports.c.latest_version==versions.c.version))
        raw=conn.execute(select(versions.c.trade_date,versions.c.version,versions.c.payload,
            versions.c.saved_at).select_from(join).where(versions.c.report_type=="daily_market",
            versions.c.trade_date>=start.isoformat(),versions.c.trade_date<=elapsed.isoformat())
            .order_by(versions.c.trade_date)).mappings()
        records=[]
        excluded=[]
        for row in raw:
            if row["trade_date"] not in expected:
                excluded.append({"trade_date":row["trade_date"],"version":row["version"],
                    "reason":"calendar_unknown" if row["trade_date"] in unknown else "calendar_closed"})
                continue
            records.append({"trade_date":row["trade_date"],"version":row["version"],
                            "saved_at":row["saved_at"],"payload":json.loads(row["payload"])})
        report_map={r["trade_date"]:r for r in records}
        missing=[d for d in expected if d not in report_map]
        quality={s:{k:0 for k in (*QUALITY,"report_missing")} for s in SECTION_NAMES}
        daily=[]
        for day in expected:
            record=report_map.get(day)
            if record is None:
                for q in quality.values():
                    q["report_missing"]+=1
                daily.append({"trade_date":day,"version":None,"saved_at":None,"conclusion":"",
                              "conclusion_quality":"report_missing","funds":dict.fromkeys(("scope","method",*FLOW_FIELDS)),
                              "sentiment":dict.fromkeys(SENTIMENT_FIELDS),"portfolio":None})
                continue
            payload=record["payload"]
            for s in SECTION_NAMES:
                status=payload.get("data_quality",{}).get(s,{}).get("status","unverified")
                quality[s][status if status in QUALITY else "unverified"]+=1
            daily.append({"trade_date":day,"version":record["version"],"saved_at":record["saved_at"],
                "conclusion":string(payload.get("market_summary",{}).get("conclusion"),1000),
                "conclusion_quality":payload.get("data_quality",{}).get("market_summary",{}).get("status","unverified"),
                "funds":daily_flow(record),"sentiment":daily_sentiment(record),
                "portfolio":snapshot_totals(payload,day,record["version"],saved_at=record["saved_at"])})
        snapshots=[d["portfolio"] for d in daily if d["portfolio"] is not None]
        daily_pnl=[Decimal(p["daily_pnl_cny"]) for p in snapshots if p["daily_pnl_cny"] is not None]
        full_pnl=complete_calendar and bool(expected) and len(daily_pnl)==len(expected)
        observation={}
        if elapsed>=start:
            # One consistent read transaction for all aggregates; price follow-up may extend beyond the period.
            for typ in ("watch","research"):
                observation[typ]=verify_observations(engine,start,elapsed,now.date(),typ,limit=0,
                    now=now,connection=conn,origin_days=expected)["summary"]
        return {"kind":kind,"start_date":start.isoformat(),"end_date":end.isoformat(),
            "elapsed_through":elapsed.isoformat() if elapsed>=start else None,
            "as_of":now.isoformat(),"period_finished":now.date()>end,
            "coverage":{"calendar_complete":complete_calendar,"elapsed_calendar_days":len(day_keys),
                "known_trading_days":len(expected),"expected_trading_days":len(expected) if complete_calendar else None,
                "archived_days":len(records),"missing_report_dates":missing,"unknown_calendar_dates":unknown,
                "excluded_reports":excluded,"complete":complete_calendar and not missing and bool(expected)},
            "quality":quality,"daily":daily,"indices":series_summary(records,"market_indices",expected,complete_calendar),
            "sectors":series_summary(records,"sector_rankings",expected,complete_calendar),
            "funds":flow_totals(daily,expected,complete_calendar),
            "portfolio":{"first_snapshot":daily[0]["portfolio"] if daily else None,
                "last_snapshot":daily[-1]["portfolio"] if daily else None,
                "daily_pnl_covered_days":len(daily_pnl),
                "observed_snapshot_daily_pnl_cny":fmt(sum(daily_pnl,Decimal(0))) if daily_pnl else None,
                "period_snapshot_daily_pnl_cny":fmt(sum(daily_pnl,Decimal(0))) if full_pnl else None,
                "ledger":ledger_period(conn,start,elapsed)},
            "dragon_tiger":dragon_summary(records,expected,complete_calendar),
            "events":events_summary(records),"observations":observation,
            "policy":{"daily_versions":"latest","opinions":"first_archived_version",
                "price_followup_through":cutoff.isoformat() if elapsed>=start else None,
                "ai_generated":False,"external_calls":False}}
