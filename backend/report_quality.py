"""Deterministic publication preflight. No submitted strings or values in diagnostics."""
from collections import Counter, defaultdict

from .period_reports import (
    TURNOVER_FIELDS, amount, daily_flow, invalid_amount_unit, sentiment_counts, turnover_value,
)
from .report_values import PERCENT_FIELDS, UNIT_FIELDS, identifier, market_scope, percent, series_readings
from .portfolio import closes, archive_quantities, share_count
from .schemas import SECTION_NAMES
from .report_spaces import session_name, test_marker


GUIDANCE = {
    "market_indices": "核对 series_id 或 market 与六位 code，涨跌幅按百分数填入 pct_change。",
    "sector_rankings": "核对唯一的 series_id 或六位行业代码加 .TI 的 thscode，涨跌幅填入 pct_change。",
    "closes": "核对当日未复权收盘价 close 和 price_basis=unadjusted。同一证券的多个报价须一致。",
}
FIELDS = {
    "wrong_day": "trade_date", "unverified_source": "source_ids",
    "unverified": "verification_status", "invalid_symbol": "market / code",
    "invalid_basis": "price_basis", "invalid_close": "close", "conflict": "close",
    "invalid_quantity": "quantity", "duplicate_symbol": "market / code",
    "missing_scope": "market_scope", "invalid_turnover": "turnover_cny / amount_cny",
    "invalid_net_inflow": "net_inflow_cny", "missing_method": "net_inflow_method",
}


def preflight(stats):
    """An empty section has unknown coverage. Zero coverage requires submitted records."""
    rates, guidance, zero = {}, {}, []
    for section, hint in GUIDANCE.items():
        if section not in stats:
            continue
        usable, total = stats[section]["usable"], stats[section]["total"]
        rates[section] = round(100 * usable / total, 2) if total else None
        if usable < total:
            guidance[section] = hint
            if not usable:
                zero.append(section)
    result = {"rates_pct": rates, "zero_usable": zero, "guidance": guidance}
    if zero:
        result["warning"] = ("已提交记录但可统计数为零。请按 exclusions 核对字段，部分核实的模块还需逐条提供"
                             " verification_status、trade_date 和 source_ids。只补充有原始证据的内容。")
    return result


def series_field(row, section, reason):
    # Name only protocol fields, even if an untrusted record contains arbitrary keys.
    if reason in ("missing_id", "duplicate_id"):
        if section == "market_indices":
            return "series_id / market / code"
        return "series_id / thscode"
    if reason == "invalid_unit":
        return " / ".join(k for k in UNIT_FIELDS if k in row and row[k] not in ("%", "percent"))
    if reason in ("invalid_value", "alias_conflict"):
        return " / ".join(k for k in PERCENT_FIELDS if k in row and
                          (reason == "alias_conflict" or percent(row[k]) is None)) or "pct_change"
    return FIELDS[reason]


def assess(payload):
    day = payload["trade_date"]
    quality = payload["data_quality"]
    problems = []
    modules = {name: quality[name]["status"] for name in SECTION_NAMES}
    stats = {}
    details = {}
    excluded = defaultdict(list)

    def explain(section, index, reason, field=None):
        if reason == "unverified" and modules[section] not in ("verified", "partial"):
            field = "data_quality." + section + ".status"
        excluded[section, reason, field or FIELDS[reason]].append(index)

    for section in ("sector_rankings", "market_indices"):
        rows = payload[section]
        usable, display_only = [], []
        reasons = Counter()
        for index, reading in enumerate(series_readings(payload, section, day)):
            if reading.value is not None:
                usable.append(index)
            elif modules[section] == "verified" and reading.problems == ("missing_id",):
                display_only.append(index)
            reasons.update(reading.problems)
            for reason in reading.problems:
                explain(section, index, reason, series_field(rows[index], section, reason))
        stats[section] = {"total": len(rows), "usable": len(usable)}
        details[section] = {"usable_indices": usable, "reasons": dict(reasons),
                            "alias_count": sum("pct_change" not in rows[i] for i in usable)}
        if display_only:
            details[section]["display_only_indices"] = display_only
        problems.extend(section + "." + code for code in reasons)

    funds = payload["market_funds"]
    flow = daily_flow({"payload": payload, "trade_date": day})
    stats["turnover"] = flow["turnover_cny"] is not None
    stats["net_inflow"] = flow["net_inflow_cny"] is not None
    if funds:
        bad_units = {key: unit for key in (*TURNOVER_FIELDS, "net_inflow_cny")
                     if (unit := invalid_amount_unit(funds, key))}
        if bad_units:
            problems.append("market_funds.invalid_amount_unit")
            explain("market_funds", 0, "invalid_amount_unit", " / ".join(dict.fromkeys(bad_units.values())))
        for reason, invalid in (
            ("missing_scope", not market_scope(funds.get("market_scope"))),
            ("unverified", modules["market_funds"] != "verified"),
            ("wrong_day", funds.get("trade_date", day) != day),
            ("invalid_turnover", bad_units.keys().isdisjoint(TURNOVER_FIELDS) and turnover_value(funds) is None),
        ):
            if invalid:
                problems.append("market_funds." + reason)
                field = "data_quality.market_funds.status" if reason == "unverified" else None
                explain("market_funds", 0, reason, field)
        if "net_inflow_cny" in funds and not stats["net_inflow"]:
            missing_method = not identifier(funds.get("net_inflow_method"))
            invalid_value = amount(funds["net_inflow_cny"]) is None
            if "net_inflow_cny" not in bad_units or missing_method or invalid_value:
                problems.append("market_funds.invalid_net_inflow")
            if missing_method:
                explain("market_funds", 0, "missing_method")
            if invalid_value:
                explain("market_funds", 0, "invalid_net_inflow")
    _, count_issues = sentiment_counts(payload["market_sentiment"])
    for reason, field in count_issues:
        code = "market_sentiment." + reason
        if code not in problems:
            problems.append(code)
        explain("market_sentiment", 0, reason, field)
    session = session_name(payload.get("report_type", "daily_market"))
    # Early reports can carry quotes and reference prices. They never supply an EOD close.
    stats["closes"] = {"total": 0, "usable": 0}
    if session == "post_market":
        prices = closes(payload, day, explain=explain)
        stocks = {(r["market"], r["code"]) for name in ("stock_daily", "portfolio_snapshot")
                  for r in payload[name]}
        usable = sum(len(values) == 1 for values in prices.values())
        stats["closes"] = {"total": len(stocks), "usable": usable}
        if len(prices) < len(stocks):
            problems.append("closes.missing")
        if usable < len(prices):
            problems.append("closes.conflict")
        snapshot = payload["portfolio_snapshot"]
        if snapshot and archive_quantities(payload) is None:
            problems.append("portfolio_snapshot.invalid")
            symbols = Counter((r["market"], r["code"]) for r in snapshot)
            for index, row in enumerate(snapshot):
                if modules["portfolio_snapshot"] == "partial":
                    explain("portfolio_snapshot", index, "partial_snapshot", "data_quality.portfolio_snapshot.status")
                if share_count(row.get("quantity")) is None:
                    explain("portfolio_snapshot", index, "invalid_quantity")
                if symbols[row["market"], row["code"]] > 1:
                    explain("portfolio_snapshot", index, "duplicate_symbol")
    return {"session": session, "closing_archive": session == "post_market" and not test_marker(payload),
            "preflight": preflight(stats),
            "modules": modules, "counts": dict(Counter(modules.values())),
            "statistics": stats, "rows": details, "warnings": problems,
            "exclusions": [dict(section=section, reason=reason, field=field, count=len(indices), indices=indices)
                           for (section, reason, field), indices in excluded.items()]}


def mcp_exclusions(quality, *, with_prices=True):
    """Bound the response per field, preserving full counts and zero-based coordinates."""
    return [{**item, "indices": item["indices"][:20]} for item in quality.get("exclusions", ())
            if with_prices or item["section"] not in ("portfolio_snapshot", "stock_daily")]
