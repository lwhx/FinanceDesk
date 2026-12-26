"""Point-in-time opinion archive and endpoint-close price observations.

No external data requests, no imputed prices, no execution simulation.
"""
import json
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
from sqlalchemy import func, select
from .db import calendar
from .conditions import evaluate_condition, accumulate, performance
from .report_spaces import SESSIONS, formal_versions as versions, session_name, storage_key
from .portfolio import verified_closes, exact_report_record, LedgerError
from .schemas import SH, valid_symbol

HORIZONS = (1, 3, 5, 10, 20)
SECTIONS = {"watch": "tomorrow_watchlist", "research": "stock_research"}
CONDITION_FIELDS = ("trigger", "trigger_condition", "invalidation", "invalidation_condition",
                    "conditions", "condition", "entry_condition", "exit_condition")
PRICE_BASIS = "unadjusted"


def schedule(day, trading_days):
    """Never infer a closed day from missing calendar information."""
    targets = {}
    n = 0
    for step in range(1, 367):
        current = day + timedelta(days=step)
        status = trading_days.get(current.isoformat())
        if status not in (0, 1):
            return targets, current
        if status == 1:
            n += 1
            if n in HORIZONS:
                targets[n] = current
            if n == HORIZONS[-1]:
                return targets, None
    return targets, day + timedelta(days=367)


def archive_timing(record, next_session):
    session = session_name(record["report_type"])
    if session == "post_market" and next_session is None:
        return "calendar_unknown"
    try:
        generated = datetime.fromisoformat(record["generated_at"])
        saved = datetime.fromisoformat(record["saved_at"])
        if generated.utcoffset() is None or saved.utcoffset() is None:
            return "timestamp_unknown"
        # Fixed scoring cutoffs are independent of user-configured delivery reminders.
        if session == "post_market":
            cutoff = datetime.combine(next_session, time(9, 15), tzinfo=SH)
        else:
            day = date.fromisoformat(record["trade_date"])
            cutoff = datetime.combine(day, time(9, 15) if session == "pre_market" else time(10, 15), tzinfo=SH)
            if generated.astimezone(SH).date() != day or saved.astimezone(SH).date() != day:
                return "late"
        return "on_time" if generated < cutoff and saved < cutoff else "late"
    except (ValueError, TypeError):
        return "timestamp_unknown"


def direction_reason(row, timing):
    if timing != "on_time":
        return "archive_not_prospective"
    if row.get("direction") not in ("bullish", "bearish"):
        return "direction_unspecified"
    if row.get("verification_mode") != "unconditional" or any(row.get(k) for k in CONDITION_FIELDS):
        return "conditional_or_unspecified"
    return None


class PriceIndex:
    """Extract prices once per needed day, preserving the latest price version."""
    def __init__(self, conn):
        self.conn = conn
        self.cache = {}

    def get(self, day, key):
        day = day.isoformat()
        if day not in self.cache:
            report, version, saved_at = exact_report_record(self.conn, day)
            prices, archived = verified_closes(self.conn, report, day, saved_at=saved_at)
            self.cache[day] = (prices, archived, version)
        values, archived, version = self.cache[day]
        if key not in archived:
            version = None
        candidates = values.get(key, set())
        if len(candidates) > 1:
            return None, "price_conflict", version
        if not candidates:
            return None, "price_missing", version
        return next(iter(candidates)), "verified", version


def excerpt(value):
    return value[:2000] if isinstance(value, str) else ""


def evaluate(row, record, row_index, origin, targets, gap, effective, prices, kind, origin_open=1):
    is_stock = (kind == "research" or row.get("type") == "stock") and valid_symbol(row)
    key = (row["market"], row["code"]) if is_stock else None
    timing = archive_timing(record, targets.get(1)) if origin_open==1 else "calendar_unknown"
    score_reason = direction_reason(row, timing)
    direction = row.get("direction")
    direction = direction if direction in ("bullish", "bearish", "neutral") else "unspecified"
    baseline, baseline_status, baseline_version = (
        prices.get(origin, key) if is_stock and origin <= effective and origin_open==1
        else (None, "calendar_invalid" if is_stock and origin_open!=1 else "not_due" if is_stock else "unsupported", None))
    outcomes = {}
    for horizon in HORIZONS:
        target = targets.get(horizon)
        result = {"target_date":target.isoformat() if target else None,
                  "target_version":None, "target_close":None, "return_pct":None,
                  "direction_result":None, "score_reason":score_reason}
        if not is_stock:
            result["status"] = "unsupported"
        elif origin_open!=1:
            result["status"] = "base_calendar_invalid"
        elif target is None:
            result["status"] = "calendar_missing" if gap and gap <= effective else "not_due"
        elif target > effective:
            result["status"] = "not_due"
        elif baseline is None:
            result["status"] = "base_" + baseline_status
        else:
            close, status, version = prices.get(target, key)
            result["target_version"] = version
            if close is None:
                result["status"] = "target_" + status
            else:
                with localcontext() as ctx:
                    ctx.prec = 40
                    change = (close / baseline - 1) * 100
                    result["return_pct"] = format(change.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f")
                result["target_close"] = format(close, "f")
                result["target_source"] = "report" if version else "supplement"
                result["status"] = "evaluated"
                if score_reason is None:
                    if close == baseline:
                        result["direction_result"] = "flat"
                    else:
                        matched = (close > baseline) == (direction == "bullish")
                        result["direction_result"] = "match" if matched else "opposite"
        outcomes[str(horizon)] = result
    session = session_name(record["report_type"])
    prefix = "" if session == "post_market" else session + ":"
    return {
        "id":prefix+origin.isoformat()+":"+kind+":"+str(row_index), "report_type":session,
        "origin_date":origin.isoformat(), "origin_version":record["version"], "row_index":row_index,
        "generated_at":record["generated_at"], "saved_at":record["saved_at"],
        "type":"stock" if is_stock else ("sector" if row.get("type")=="sector" else "event"),
        "market":key[0] if key else None, "code":key[1] if key else None,
        "name":excerpt(row.get("name") or row.get("title") or row.get("sector") or (key[1] if key else "")),
        "direction":direction,"timing":timing,
        "reason":excerpt(row.get("reason") or row.get("analysis") or row.get("summary") or row.get("conclusion")),
        "trigger":excerpt(row.get("trigger") or row.get("trigger_condition")),
        "invalidation":excerpt(row.get("invalidation") or row.get("invalidation_condition")),
        "missing_calendar_date": (
            origin.isoformat() if is_stock and origin_open is None and origin <= effective else
            gap.isoformat() if is_stock and origin_open == 1 and gap and gap <= effective else None),
        "base_close":format(baseline,"f") if baseline is not None else None,
        "base_price_status":baseline_status,"base_price_version":baseline_version,
        "base_price_source": ("report" if baseline_version else "supplement") if baseline else None,
        "results":outcomes,
    }


def summarize(summary, item):
    for horizon, result in item["results"].items():
        counts = summary[horizon]
        counts["total"] += 1
        status = result["status"]
        if status == "evaluated":
            counts["evaluated"] += 1
            direction = result["direction_result"]
            if direction is None:
                counts["not_scored"] += 1
            else:
                counts[direction] += 1
        elif status in ("not_due", "unsupported"):
            counts[status] += 1
        else:
            counts["missing"] += 1


def verify_observations(engine, start, end, as_of, kind, limit=50, offset=0,
                        symbol=None, now=None, connection=None, origin_days=None, report_type="daily_market",
                        pending_only=False):
    session = session_name(report_type)
    if session not in SESSIONS:
        raise LedgerError("invalid_report_type", 422)
    key = storage_key(session)
    now = now or datetime.now(SH)
    if kind not in SECTIONS:
        raise LedgerError("invalid_observation_kind",422)
    if (start > end or (end-start).days > 30 or end > as_of or
            as_of > now.date() or start < date(1990,1,1)):
        raise LedgerError("invalid_observation_range",422)
    effective = min(as_of, now.date()-timedelta(days=1)) if now.time() < time(15,0) else as_of
    summary = {str(h):{k:0 for k in ("total","evaluated","not_due","missing","unsupported",
                         "match","opposite","flat","not_scored")} for h in HORIZONS}
    groups, checks = {}, {}
    items, total, report_count = [], 0, 0
    section = SECTIONS[kind]
    with (engine.connect() if connection is None else nullcontext(connection)) as conn:
        if connection is None:
            conn.exec_driver_sql("BEGIN")
        # Two consecutive schedules at most (trigger, then outcome). Share the
        # resulting calendar searches across all symbols on the same date.
        days = dict(conn.execute(select(calendar.c.trade_date, calendar.c.is_open).where(
            calendar.c.trade_date.between(start.isoformat(), (end + timedelta(days=732)).isoformat()))).all())
        schedules = {}
        def for_date(day):
            if day not in schedules:
                schedules[day] = schedule(day, days)
            return schedules[day]
        prices = PriceIndex(conn)
        # A legacy V1 may have been a test. Always use the first formal record,
        # even while a mixed date is waiting for administrator confirmation.
        candidates = versions.alias("candidates")
        first = select(func.min(candidates.c.version)).where(
            candidates.c.trade_date == versions.c.trade_date, candidates.c.report_type == key
        ).correlate(versions).scalar_subquery()
        stmt = select(versions.c.trade_date,versions.c.report_type,versions.c.version,versions.c.payload,
                versions.c.generated_at,versions.c.saved_at).where(
                    versions.c.report_type==key, versions.c.version==first,
                    versions.c.trade_date>=start.isoformat(),versions.c.trade_date<=end.isoformat()
                )
        if origin_days is not None:
            stmt = stmt.where(versions.c.trade_date.in_(origin_days))
        records = conn.execute(stmt.order_by(versions.c.trade_date.desc())).mappings()
        for record in records:
            report_count += 1
            payload = json.loads(record["payload"])
            origin = date.fromisoformat(record["trade_date"])
            targets, gap = for_date(origin)
            quality = payload.get("data_quality",{}).get(section,{}).get("status","unverified")
            for index, row in enumerate(payload.get(section,[])):
                if symbol and (row.get("market"),row.get("code"))!=symbol:
                    continue
                item = evaluate(row,record,index,origin,targets,gap,effective,prices,kind,days.get(origin.isoformat()))
                item["origin_quality"] = quality
                check = None
                if row.get("verification_mode") == "conditional":
                    check = evaluate_condition(row, item, origin, days, effective, prices, for_date)
                    item["condition_check"] = check
                if check:
                    # Raw report-date returns are still visible in the full archive.
                    # Once a rule ends, they must not reopen its monitoring window.
                    unresolved = (check["status"] in ("waiting", "calendar_missing", "price_missing", "price_conflict")
                                  or any(o["status"] != "evaluated" for o in check.get("results", {}).values()))
                else:
                    unresolved = any(o["status"] not in ("evaluated", "unsupported")
                                     for o in item["results"].values())
                if pending_only and not unresolved:
                    continue
                if check:
                    checks[check["status"]] = checks.get(check["status"], 0) + 1
                accumulate(groups, item)
                summarize(summary,item)
                if offset <= total < offset+limit:
                    items.append(item)
                total += 1
    for counts in summary.values():
        denominator = counts["match"] + counts["opposite"]
        counts["hit_rate_pct"] = (format((Decimal(counts["match"])*100/denominator).quantize(
            Decimal("0.01"),rounding=ROUND_HALF_UP),"f") if denominator else None)
    return {"kind":kind,"report_type":session,"start_date":start.isoformat(),"end_date":end.isoformat(),
            "as_of":as_of.isoformat(),"effective_as_of":effective.isoformat(),
            "origin_policy":"first_archived_version","price_policy":"latest_verified_unadjusted_close",
            "horizons":list(HORIZONS),"report_count":report_count,"total":total,
            "offset":offset,"limit":limit,"has_more":offset+len(items)<total,
            "performance":performance(groups), "condition_counts":checks,
            "summary":summary,"items":items}
