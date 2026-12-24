"""Evaluate explicitly structured close triggers without interpreting prose."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from .portfolio import positive_decimal

MAX_PRICE = Decimal("1000000")


def parse_rule(row):
    rule = row.get("condition")
    if not isinstance(rule, dict) or set(rule) - {"field", "op", "price", "within_days", "cancel_price"}:
        return None
    op, days = rule.get("op"), rule.get("within_days")
    if rule.get("field") != "close" or op not in ("gte", "lte") or type(days) is not int or not 1 <= days <= 20:
        return None
    target = positive_decimal(rule.get("price"), MAX_PRICE, 4)
    cancel = positive_decimal(rule.get("cancel_price"), MAX_PRICE, 4)
    if target is None or ("cancel_price" in rule and (cancel is None or
            (cancel >= target if op == "gte" else cancel <= target))):
        return None
    return op, days, target, cancel


def evaluate_condition(row, item, origin, calendar, effective, prices, for_date):
    rule = parse_rule(row)
    if not rule or item["type"] != "stock" or item["direction"] not in ("bullish", "bearish"):
        return {"status": "unsupported"}
    if calendar.get(origin.isoformat()) == 0:
        return {"status": "calendar_closed"}
    if item["timing"] == "calendar_unknown":
        gap = item["missing_calendar_date"]
        return {"status": "calendar_missing", "missing_date": gap} if gap else {"status": "waiting"}
    if item["timing"] != "on_time":
        return {"status": "not_prospective"}
    op, within, target, cancel = rule
    symbol = (item["market"], item["code"])
    result = {"status": "waiting", "op": op, "price": str(target), "within_days": within,
              "cancel_price": str(cancel) if cancel is not None else None}
    count = 0
    for step in range(1, 367):
        day = origin + timedelta(days=step)
        if day > effective:
            return result
        ds = day.isoformat()
        opened = calendar.get(ds)
        if opened not in (0, 1):
            return dict(result, status="calendar_missing", missing_date=ds)
        if not opened:
            continue
        count += 1
        close, state, version = prices.get(day, symbol)
        if close is None:
            return dict(result, status=state, missing_date=ds)
        if cancel is not None and (close <= cancel if op == "gte" else close >= cancel):
            return dict(result, status="cancelled", event_date=ds, event_close=str(close))
        reached = close >= target if op == "gte" else close <= target
        if reached:
            targets, gap = for_date(day)
            outcomes = {}
            for horizon in (1, 3, 5, 10, 20):
                date = targets.get(horizon)
                outcome = {"target_date": date.isoformat() if date else None,
                           "direction_result": None, "return_pct": None}
                if date is None:
                    outcome["status"] = "calendar_missing" if gap and gap <= effective else "not_due"
                elif date > effective:
                    outcome["status"] = "not_due"
                else:
                    price, status, v = prices.get(date, symbol)
                    if price is None:
                        outcome["status"] = "target_" + status
                    else:
                        change = ((price / close - 1) * 100).quantize(Decimal(".0001"), rounding=ROUND_HALF_UP)
                        match = (price > close) == (item["direction"] == "bullish")
                        outcome.update(status="evaluated", target_close=str(price), target_version=v,
                            target_source="report" if v else "supplement",
                            return_pct=str(change), direction_result="flat" if close == price else
                            "match" if match else "opposite")
                outcomes[str(horizon)] = outcome
            return dict(result, status="triggered", event_date=ds, event_close=str(close),
                        event_version=version, event_source="report" if version else "supplement",
                        missing_date=gap.isoformat() if gap and gap <= effective else None, results=outcomes)
        if count == within:
            return dict(result, status="expired", event_date=ds)
    return dict(result, status="calendar_missing")


def accumulate(groups, item):
    rule = item.get("condition_check")
    results = rule.get("results", {}) if rule else item["results"]
    mode = "conditional" if rule else "unconditional"
    for h, outcome in results.items():
        grade = outcome["direction_result"]
        if not grade:
            continue
        key = mode, item["direction"], int(h)
        group = groups.setdefault(key, dict(mode=mode, direction=item["direction"], horizon=int(h),
                                            match=0, opposite=0, flat=0, total=0, changes=Decimal(0)))
        group[grade] += 1
        group["total"] += 1
        group["changes"] += Decimal(outcome["return_pct"])


def performance(groups):
    data = []
    for key in sorted(groups):
        entry = groups[key].copy()
        eligible = entry["match"] + entry["opposite"]
        avg = entry.pop("changes") / entry["total"]
        entry["mean_change_pct"] = str(avg.quantize(Decimal(".0001"), rounding=ROUND_HALF_UP))
        entry["hit_rate_pct"] = (str((Decimal(entry["match"] * 100) / eligible)
                                    .quantize(Decimal(".01"), rounding=ROUND_HALF_UP)) if eligible else None)
        data.append(entry)
    return data
