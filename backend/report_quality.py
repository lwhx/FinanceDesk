"""Summarize the submitted content only. Never return user-supplied text to MCP."""
from collections import Counter

from .period_reports import daily_flow, series_id, percent, identifier, turnover_value
from .portfolio import closes, archive_quantities
from .schemas import SECTION_NAMES
from .report_spaces import session_name, test_marker


def assess(payload):
    day = payload["trade_date"]
    quality = payload["data_quality"]
    problems = []
    modules = {name: quality[name]["status"] for name in SECTION_NAMES}
    stats = {}
    for section in ("sector_rankings", "market_indices"):
        rows = payload[section]
        keys = [series_id(row, section) for row in rows]
        counts = Counter(keys)
        valid = sum(1 for key, row in zip(keys, rows)
                    if key and counts[key] == 1 and row.get("trade_date", day) == day
                    and percent(row.get("pct_change")) is not None)
        stats[section] = {"total": len(rows), "usable": valid if modules[section] == "verified" else 0}
        if None in counts:
            problems.append(section + ".missing_id")
        if any(k and n > 1 for k, n in counts.items()):
            problems.append(section + ".duplicate_id")
        if any(percent(row.get("pct_change")) is None or row.get("trade_date", day) != day for row in rows):
            problems.append(section + ".invalid_value")
        if rows and modules[section] != "verified":
            problems.append(section + ".unverified")

    funds = payload["market_funds"]
    flow = daily_flow({"payload": payload, "trade_date": day})
    stats["turnover"] = flow["turnover_cny"] is not None
    stats["net_inflow"] = flow["net_inflow_cny"] is not None
    if funds:
        if not identifier(funds.get("market_scope")):
            problems.append("market_funds.missing_scope")
        if modules["market_funds"] != "verified":
            problems.append("market_funds.unverified")
        if funds.get("trade_date", day) != day:
            problems.append("market_funds.wrong_day")
        if turnover_value(funds) is None:
            problems.append("market_funds.invalid_turnover")
        if "net_inflow_cny" in funds and not stats["net_inflow"]:
            problems.append("market_funds.invalid_net_inflow")
    session = session_name(payload.get("report_type", "daily_market"))
    # Early reports can carry quotes and reference prices. They never supply an EOD close.
    stats["closes"] = {"total": 0, "usable": 0}
    if session == "post_market":
        prices = closes(payload, day)
        stocks = {(r["market"], r["code"]) for name in ("stock_daily", "portfolio_snapshot")
                  for r in payload[name]}
        usable = sum(len(values) == 1 for values in prices.values())
        stats["closes"] = {"total": len(stocks), "usable": usable}
        if len(prices) < len(stocks):
            problems.append("closes.missing")
        if usable < len(prices):
            problems.append("closes.conflict")
        if payload["portfolio_snapshot"] and archive_quantities(payload) is None:
            problems.append("portfolio_snapshot.invalid")
    return {"session": session, "closing_archive": session == "post_market" and not test_marker(payload),
            "modules": modules, "counts": dict(Counter(modules.values())),
            "statistics": stats, "warnings": problems}
