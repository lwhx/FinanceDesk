"""Compare declared module coverage and usable market rows without rounding."""
import re
import unicodedata
from typing import Annotated

from pydantic import Field

from .schemas import StrictModel

Percent = Annotated[int, Field(strict=True, ge=0, le=100)]


class Targets(StrictModel):
    min_completeness: Percent = 0
    min_verified: Percent = 0
    min_indices: Percent = 0
    min_sectors: Percent = 0
    min_closes: Percent = 0

    def thresholds(self):
        # Do not serialize report contents when extracting goals from a submission.
        return Targets(**{k: getattr(self, k) for k in Targets.model_fields})


def template_targets(session):
    return Targets(min_completeness=1, min_verified=1, min_indices=int(session != "pre_market"),
                   min_sectors=int(session != "pre_market"), min_closes=int(session == "post_market"))


def guarded_targets(session, values):
    required = ["min_completeness", "min_verified"]
    if session in ("intraday", "post_market"):
        required.extend(("min_indices", "min_sectors"))
    if session == "post_market":
        required.append("min_closes")
    return all(type(values.get(k)) is int and 1 <= values[k] <= 100 for k in required)


def meets(usable, total, minimum):
    # A requested target requires actual evidence even for omitted/NA sections.
    return minimum == 0 or (total > 0 and 100 * usable >= minimum * total)


_PLACEHOLDERS = {"待补", "待补充", "待更新", "待填写", "待核实", "占位", "暂无", "暂无数据", "无数据", "无",
                 "未提供", "未填写", "待生成", "空", "todo", "tbd", "pending", "na", "null", "none", "placeholder"}


def substantive(text):
    if not isinstance(text, str):
        return False
    stripped = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()
    return bool(stripped) and stripped not in _PLACEHOLDERS


def has_content(value):
    # Status, dates and references alone do not constitute a report.
    if isinstance(value, dict):
        return any(has_content(v) for k, v in value.items()
                   if k not in {"is_test", "verification_status", "source_ids", "trade_date"})
    if isinstance(value, list):
        return any(has_content(v) for v in value)
    return substantive(value) if isinstance(value, str) else value is not None and not isinstance(value, bool)


def coverage_targets(payload, modules, targets: Targets, *, stats=None, session=None, strict=False):
    applicable = {k: v for k, v in modules.items() if v != "not_applicable"}
    missing = [k for k in applicable if not payload.get(k)]
    unverified = [k for k, v in applicable.items() if v != "verified"]
    declared_empty = [k for k in applicable if modules[k] == "verified" and not has_content(payload.get(k))]
    if strict:
        missing = [k for k in applicable if not has_content(payload.get(k))]
        unverified = [k for k in applicable if modules[k] != "verified" or k in missing]
    total = len(applicable)

    def metric(gaps, minimum):
        usable = total - len(gaps)
        return {"total": total, "usable": usable, "minimum": minimum, "gaps": gaps,
                "met": meets(usable, total, minimum)}

    complete = metric(missing, targets.min_completeness)
    verified = metric(unverified, targets.min_verified)
    result = {"completeness": complete, "verified": verified, "met": complete["met"] and verified["met"],
              "verified_empty": declared_empty}
    rows = {}
    for key, minimum in (("market_indices", targets.min_indices), ("sector_rankings", targets.min_sectors),
                         ("closes", targets.min_closes)):
        counts = (stats or {}).get(key, {"usable": 0, "total": 0})
        sections = ("stock_daily", "portfolio_snapshot") if key == "closes" else (key,)
        reason = None
        if minimum:
            if key == "closes" and session != "post_market":
                reason = "post_market_only"
            elif all(modules.get(k) == "not_applicable" for k in sections):
                reason = "not_applicable"
            elif not counts["total"]:
                reason = "no_data"
            elif not meets(counts["usable"], counts["total"], minimum):
                reason = "insufficient_coverage"
        if reason is not None:
            result["met"] = False
        rows[key] = {**counts, "minimum": minimum, "met": reason is None, "reason": reason}
    result["rows"] = rows
    return result
