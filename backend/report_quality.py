"""Deterministic publication preflight. No submitted strings or values in diagnostics."""
from collections import Counter, defaultdict

from sqlalchemy import select

from .db import calendar, market_daily
from .price_review import review_supplement

from .period_reports import (
    TURNOVER_FIELDS, aggregate_problems, amount, daily_flow, invalid_amount_unit, sentiment_counts, turnover_value,
)
from .report_values import (aware_timestamp, PERCENT_FIELDS, UNIT_FIELDS, RowEvidence, dragon_issues,
                            identifier, market_scope, percent, series_readings)
from .portfolio import closes, archive_quantities, share_count
from .schemas import SECTION_NAMES
from .quality_targets import Targets, coverage_targets, substantive
from .report_spaces import session_name, test_marker


GUIDANCE = {
    "market_indices": "核对 series_id 或 market 与六位 code，涨跌幅按百分数填入 pct_change。",
    "sector_rankings": "核对唯一的 series_id 或六位行业代码加 .TI 的 thscode，涨跌幅填入 pct_change。",
    "closes": "核对当日未复权收盘价 close 和 price_basis=unadjusted。同一证券的多个报价须一致。",
}
FIELDS = {
    "calendar_closed": "trade_date", "calendar_unknown": "trade_date",
    "invalid_source_time": "data_sources.acquired_at",
    "invalid_close_time": "data_sources.acquired_at",
    "wrong_day": "trade_date", "unverified_source": "source_ids",
    "partial_list": "data_quality.dragon_tiger_list.status",
    "unverified": "verification_status", "invalid_symbol": "market / code",
    "invalid_basis": "price_basis", "invalid_close": "close", "conflict": "close",
    "invalid_ohlc": "open / high / low / close", "incomplete_ohlc": "open / high / low / close",
    "invalid_quantity": "quantity", "duplicate_symbol": "market / code",
    "missing_scope": "market_scope", "invalid_turnover": "turnover_cny / amount_cny",
    "invalid_net_inflow": "net_inflow_cny", "missing_method": "net_inflow_method",
}
REPAIR_HINTS = {
    "calendar_closed": "当前交易日历标记为休市。原报告保留，行情不计入统计和估值，请先核对交易日历。",
    "calendar_unknown": "当前交易日历缺失。原报告保留，行情不计入统计和估值，请先补全交易日历。",
    "invalid_source_time": "核对来源日期及取得时区。当日行情及龙虎榜来源须在交易日北京时间 00:00 起取得。持仓数量可提前确认。来源不得晚于报告生成，生成不得晚于归档或当前时间。",
    "invalid_close_time": "核对来源取得、报告生成和归档的时间及时区。来源须在交易日北京时间 15:00 起至报告生成时取得，生成不得晚于归档或当前时间。",
    "invalid_volume_unit": "按原始来源注明成交量单位。支持股、份、手（每手 100 股或份）、万股、万份。未知单位请保留原始记录并核实。",
    "invalid_volume": "核对成交量，换算为股或份后须为非负整数且不超过 10 的 15 次方。成交量不影响独立核实的价格。",
    "volume_conflict": "核对同一证券的成交量和单位。不同记录或同义字段换算为股或份后须一致，冲突时不采纳成交量。",
    "wrong_day": "核对来源日期，只使用报告交易日的数据。不同日期的记录须另行归档。",
    "unverified_source": "核对 source_ids。每个来源须在本模块声明，已核实、同日且不重复。核对证券代码、用途与口径。新闻、公告、财务资料和基金净值不能作为交易行情。",
    "unverified": "核对记录和模块的原始证据。不能确认时保留未核实状态。",
    "invalid_symbol": "核对市场和六位证券代码，代码须保留前导零。",
    "invalid_basis": "请从原始来源核对未复权收盘价及其 price_basis，不要将复权价直接改标。",
    "invalid_ohlc": "核对该行未复权价格。开盘价和收盘价须在最低价与最高价之间，价格须为正且至多四位小数。",
    "ohlc_conflict": "同一证券有多条单独有效的报价。请核对所列行的冲突字段及来源，开高低不参与绘图。收盘价单独判断。",
    "incomplete_ohlc": "开盘、最高、最低价须同时提供。只有收盘依据时只填收盘价，请勿推算其他价格。",
    "supplement_conflict": "与当日已补录的行情冲突。请核对来源、交易日、复权口径和成交量单位。收盘价冲突影响估值，成交量冲突仅排除争议成交量。",
    "invalid_close": "补充当日有效收盘价，须大于零且至多四位小数。",
    "conflict": "核对个股行情与持仓快照中同一证券的收盘价和报价口径。",
    "invalid_quantity": "核对该日持仓数量，须为非负整数。",
    "duplicate_symbol": "核对持仓记录，同一市场及代码只保留一条已确认的数量。",
    "partial_snapshot": "逐项核对整份持仓快照，部分核实仅能作为独立报价。",
    "partial_list": "龙虎榜按完整交易日统计。请核对全榜及每条记录的来源，部分核实的清单不计入覆盖天数。",
    "missing_scope": "按来源实际覆盖范围填写 market_scope，区分沪深两市和沪深京三市。",
    "invalid_turnover": "核对以元计的非负成交额。turnover_cny 和 amount_cny 同时填写时须一致。",
    "invalid_net_inflow": "按原始净流入口径填入以元计的有符号金额。",
    "missing_method": "补充标明提供方与计算口径的稳定净流入方法标识。",
    "invalid_amount_unit": "按来源确认金额并换算为人民币元，同时核对单位字段。",
    "invalid_count": "从当日市场统计核对涨跌家数，只填写非负整数。",
    "count_conflict": "核对同一指标的新旧字段，确认统计范围和家数一致。",
    "duplicate_id": "核对同日重复序列，按实际指标和口径使用唯一稳定标识。",
    "invalid_unit": "确认涨跌幅按百分数填写，单位使用 % 或 percent。",
    "invalid_value": "填入不带百分号的涨跌幅，最多八位小数。核对所有已提交的同义字段。",
    "alias_conflict": "核对涨跌幅的单位和口径，同义字段数值须一致。",
}


def missing_input(row, reason, field):
    """Distinguish absent inputs from supplied values rejected by validation."""
    def blank(key):
        value = row.get(key)
        return value is None or value == [] or (isinstance(value, str) and not value.strip())

    if reason in ("calendar_closed", "calendar_unknown") or field.startswith(("data_quality.", "data_sources.")):
        return False  # A declared module status cannot be repaired by filling row fields.
    if reason == "missing_id":
        alternative_missing = blank("thscode") if "thscode" in field else blank("market") or blank("code")
        return blank("series_id") and alternative_missing
    if reason == "invalid_turnover":
        supplied = [key for key in TURNOVER_FIELDS if key in row]
        return not supplied or any(blank(key) for key in supplied)
    return any(blank(key) for key in field.split(" / "))


def exclusion(payload, section, reason, field, indices):
    """Diagnostics contain only known protocol names, coordinates and static guidance."""
    rows = payload[section]
    if not isinstance(rows, list):
        rows = [rows]
    missing = [i for i in indices if missing_input(rows[i], reason, field)]
    hint = GUIDANCE[section] if reason == "missing_id" else REPAIR_HINTS[reason]
    return dict(section=section, reason=reason, field=field, hint=hint,
                count=len(indices), indices=indices, missing_count=len(missing), missing_indices=missing)


TARGET_GUIDANCE = {
    "post_market_only": "仅盘后复盘统计收盘价。核对时段，盘前和开盘分析不应设置收盘价目标。",
    "not_applicable": "模块标为不适用。请核对时段和数据来源，不要直接修改核实状态。",
    "no_data": "没有可核对的记录，请从原始来源补全数据并重新预检。",
}


def preflight(stats, targets=None):
    """An empty section has unknown coverage. Zero coverage requires submitted records."""
    rates, guidance, zero = {}, {}, []
    for section, hint in GUIDANCE.items():
        if section not in stats:
            continue
        usable, total = stats[section]["usable"], stats[section]["total"]
        rates[section] = 100 * usable / total if total else None
        reason = targets["rows"][section]["reason"] if targets else None
        if reason in TARGET_GUIDANCE:
            guidance[section] = TARGET_GUIDANCE[reason]
        elif usable < total:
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


def assess(payload, conn=None, *, targets=None, saved_at=None, archived=True, strict=False, evidence_rows=False):
    day = payload["trade_date"]
    quality = payload["data_quality"]
    problems = []
    if strict:
        if not payload.get("data_sources"):
            problems.append("data_sources.no_sources")
        texts = [payload.get(module, {}).get(key) for module in ("market_summary", "ai_analysis")
                 for key in ("conclusion", "summary", "report_markdown", "text")]
        if not any(substantive(text) for text in texts):
            problems.append("market_summary.placeholder" if any(isinstance(t, str) and t.strip() for t in texts)
                            else "market_summary.empty_body")
    for section, metadata in payload["data_quality"].items():
        refs = metadata.get("source_ids") or []
        if len(refs) != len(set(refs)):
            problems.append(section + ".duplicate_source")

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
        for index, reading in enumerate(series_readings(payload, section, day, saved_at=saved_at)):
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

    for section in ("market_funds", "market_sentiment"):
        if payload[section]:
            for reason in aggregate_problems(payload, section, day, saved_at=saved_at):
                problems.append(section + "." + reason)
                field = f"data_quality.{section}.status" if reason == "unverified" and modules[section] != "verified" else None
                explain(section, 0, reason, field)

    def flag(section, index, reason):
        code = section + "." + reason
        if code not in problems:
            problems.append(code)
        if index is not None:
            explain(section, index, reason)

    if strict:
        # Explicit evidence on a row must not contradict a verified module.
        # Preserve the existing inheritance rules for legacy aggregate sources.
        late_sections = []
        sources = {s["id"]: s for s in payload["data_sources"]}
        generated = aware_timestamp(payload.get("generated_at"))
        unusable = {key for key, src in sources.items() if not all(
            substantive(src.get(k)) for k in ("provider", "tool", "id"))}
        late = {key for key, src in sources.items() if not generated
                or not (at := aware_timestamp(src.get("acquired_at"))) or at > generated}
        for section, metadata in quality.items():
            allowed = set(metadata.get("source_ids", ()))
            if allowed & unusable:
                flag(section, None, "placeholder_source")
            if metadata["status"] == "verified" and allowed & late:
                # Keep detailed time exclusions on affected quote rows. A single
                # source may also be cited by several aggregate sections.
                late_sections.append(section)
            rows = payload[section] if isinstance(payload[section], list) else [payload[section]]
            for i, row in enumerate(rows):
                if row.get("verification_status") == "verified" or metadata["status"] == "verified":
                    refs = row.get("source_ids", metadata.get("source_ids") if metadata["status"] == "verified" else None)
                    if (not isinstance(refs, list) or not refs or len(refs) > len(allowed)
                            or any(not isinstance(k, str) or k not in allowed or k in unusable
                                   or sources[k]["status"] != "verified" for k in refs)
                            or len(set(refs)) != len(refs)):
                        flag(section, i, "unverified_source")
                    elif metadata["status"] != "verified" and late.intersection(refs):
                        flag(section, i, "invalid_source_time")
                    if "verification_status" in row and row["verification_status"] != "verified":
                        flag(section, i, "unverified")
                if section in ("stock_daily", "portfolio_snapshot") and any(
                        row.get(k) is not None for k in ("open", "high", "low", "close")):
                    if row.get("price_basis") != "unadjusted":
                        flag(section, i, "invalid_basis")

    for index, reason in dragon_issues(payload, day, saved_at=saved_at):
        flag("dragon_tiger_list", index, reason)
    snapshot = payload["portfolio_snapshot"]
    evidence = RowEvidence(payload, "portfolio_snapshot", day, saved_at=saved_at)
    if not snapshot and "invalid_source_time" in evidence.problems({}):
        flag("portfolio_snapshot", None, "invalid_source_time")
    for index, row in enumerate(snapshot):
        if "invalid_source_time" in evidence.problems(row):
            flag("portfolio_snapshot", index, "invalid_source_time")

    funds = payload["market_funds"]
    flow = daily_flow({"payload": payload, "trade_date": day, "saved_at": saved_at})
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
            ("invalid_turnover", bad_units.keys().isdisjoint(TURNOVER_FIELDS) and turnover_value(funds) is None),
        ):
            if invalid:
                problems.append("market_funds." + reason)
                explain("market_funds", 0, reason)
        if "net_inflow_cny" in funds and not stats["net_inflow"] and "market_funds.invalid_source_time" not in problems:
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
    if session != "post_market" and payload["stock_daily"]:
        evidence = RowEvidence(payload, "stock_daily", day, saved_at=saved_at)
        for index, row in enumerate(payload["stock_daily"]):
            # Only a verified section can supply omitted metadata. Keep a
            # prior reference price in a distinct field on today's observation.
            inherit = evidence.status == "verified"
            if (evidence.status not in ("partial", "verified")
                    or row.get("verification_status", "verified" if inherit else None) != "verified"):
                flag("stock_daily", index, "unverified")
            if row.get("trade_date", day if inherit else None) != day:
                flag("stock_daily", index, "wrong_day")
            if evidence.invalid_quote_refs(row):
                flag("stock_daily", index, "unverified_source")
            if evidence.early_quote_time_invalid(row):
                flag("stock_daily", index, "invalid_source_time")
    if session == "post_market":
        supplements = {}
        if conn is not None and not test_marker(payload) and (payload["stock_daily"] or payload["portfolio_snapshot"]):
            c = market_daily.c
            stmt = select(market_daily).where(c.trade_date == day)
            symbols = {(r["market"], r["code"]) for name in ("stock_daily", "portfolio_snapshot")
                       for r in payload[name]}
            supplements = {(row["market"], row["code"]): review_supplement(row)[0]
                           for row in conn.execute(stmt).mappings() if (row["market"], row["code"]) in symbols}
        prices = closes(payload, day, explain=explain, supplements=supplements, saved_at=saved_at)
        for reason in ("incomplete_ohlc", "invalid_ohlc", "ohlc_conflict", "invalid_close_time", "invalid_volume_unit",
                       "invalid_volume", "volume_conflict", "supplement_conflict"):
            if any(r == reason for _, r, _ in excluded):
                problems.append("closes." + reason)
        stocks = {(r["market"], r["code"]) for name in ("stock_daily", "portfolio_snapshot")
                  for r in payload[name]}
        usable = sum(len(values) == 1 for values in prices.values())
        stats["closes"] = {"total": len(stocks), "usable": usable}
        if len(prices) < len(stocks):
            problems.append("closes.missing")
        if usable < len(prices):
            problems.append("closes.conflict")
        if snapshot and archive_quantities(payload, saved_at=saved_at) is None:
            problems.append("portfolio_snapshot.invalid")
            symbols = Counter((r["market"], r["code"]) for r in snapshot)
            for index, row in enumerate(snapshot):
                if modules["portfolio_snapshot"] == "partial":
                    explain("portfolio_snapshot", index, "partial_snapshot", "data_quality.portfolio_snapshot.status")
                if share_count(row.get("quantity")) is None:
                    explain("portfolio_snapshot", index, "invalid_quantity")
                if symbols[row["market"], row["code"]] > 1:
                    explain("portfolio_snapshot", index, "duplicate_symbol")
    if archived and conn is not None:
        opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == day))
        if opened != 1:
            reason = "calendar_closed" if opened == 0 else "calendar_unknown"
            problems.append("calendar." + reason)
            # Keep submitted totals and declared verification unchanged. A
            # subsequent calendar correction can make this version usable again.
            for section, detail in details.items():
                stats[section]["usable"] = 0
                detail.update(usable_indices=[], alias_count=0)
                detail.pop("display_only_indices", None)
                if payload[section]:
                    detail["reasons"][reason] = len(payload[section])
            stats["closes"]["usable"] = 0
            stats["turnover"] = stats["net_inflow"] = False
            for section in (*details, "market_funds", "market_sentiment", "dragon_tiger_list",
                            "portfolio_snapshot", "stock_daily"):
                rows = payload[section]
                if rows:
                    for index in range(len(rows) if isinstance(rows, list) else 1):
                        explain(section, index, reason)
    if strict and not any(key.endswith(".invalid_source_time") for key in problems):
        for section in late_sections:
            flag(section, None, "invalid_source_time")
    goals = coverage_targets(payload, modules, targets or Targets(), stats=stats, session=session, strict=strict)
    if strict and not goals["verified"]["usable"] and not goals["verified_empty"]:
        problems.append("data_quality.no_verified_content")
    if strict and goals["verified_empty"] and not goals["verified"]["usable"]:
        problems.append("data_quality.only_empty_verified")
    plan = preflight(stats, goals)
    plan["row_checks"] = [
        {"section": s, "field": field, "reason": reason, "count": len(set(indices)),
         "first_row": min(indices)+1, "hint": REPAIR_HINTS.get(reason, GUIDANCE.get(s, "核对原始来源"))}
        for (s, reason, field), indices in excluded.items() if indices
    ][:20]
    plan["row_number_base"] = 1
    # Legacy valuation may inherit verified module metadata. Keep this distinct
    # from the explicit evidence required by the current publication checklist.
    plan["explicit_evidence"] = []
    plan["inherited_rows"] = 0
    for section in ("market_indices", "sector_rankings", "stock_daily", "portfolio_snapshot"):
        rows = payload.get(section)
        if not isinstance(rows, list):
            continue
        evidence_fields = ("verification_status", "source_ids", "trade_date")
        if modules.get(section) == "verified":
            plan["inherited_rows"] += sum(
                isinstance(row, dict) and any(k not in row for k in evidence_fields) for row in rows)
        for key in evidence_fields:
            absent = [i+1 for i, row in enumerate(rows) if isinstance(row, dict) and not row.get(key)]
            if absent:
                item = dict(section=section, field=key, count=len(absent), first_row=absent[0])
                if evidence_rows:  # Per-report admin details only, never lists or MCP.
                    item["row_numbers"] = absent
                plan["explicit_evidence"].append(item)
    plan["evidence_missing"] = sum(item["count"] for item in plan["explicit_evidence"])
    if plan["evidence_missing"]:
        plan["evidence_hint"] = "逐行证据缺失，兼容投递成功仍不满足严格入库验收，请根据原始来源补齐后重新预检。"
    return {"session": session, "closing_archive": session == "post_market" and not test_marker(payload),
            "preflight": plan, "targets": goals,
            "modules": modules, "counts": dict(Counter(modules.values())),
            "statistics": stats, "rows": details, "warnings": problems,
            "exclusions": [exclusion(payload, section, reason, field, list(dict.fromkeys(indices)))
                           for (section, reason, field), indices in excluded.items()]}


def template_verdict(check):
    """One bounded, content-free verdict shared by archives and strict revisions."""
    goals, plan = check["targets"], check["preflight"]
    missing = plan["evidence_missing"]
    return dict(met=goals["met"] and not (check["warnings"] or check["exclusions"] or missing),
                thresholds_met=goals["met"], warnings=len(check["warnings"]), exclusions=len(check["exclusions"]),
                failed=[k for k, v in goals["rows"].items() if not v["met"]],
                zero_usable=plan["zero_usable"], empty=len(goals["completeness"]["gaps"]),
                verified=goals["verified"]["usable"], inherited_rows=plan["inherited_rows"],
                evidence_missing=missing)


def mcp_exclusions(quality, *, with_prices=True):
    """Bound the response per field, preserving full counts and zero-based coordinates."""
    return [{**item, "indices": item["indices"][:20], "missing_indices": item.get("missing_indices", [])[:20]}
            for item in quality.get("exclusions", ())
            if with_prices or item["section"] not in ("portfolio_snapshot", "stock_daily")]
