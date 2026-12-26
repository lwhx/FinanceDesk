"""Compare declared module coverage and usable market rows without rounding."""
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


def meets(usable, total, minimum):
    # A requested target requires actual evidence even for omitted/NA sections.
    return minimum == 0 or (total > 0 and 100 * usable >= minimum * total)


def coverage_targets(payload, modules, targets: Targets, *, stats=None, session=None):
    applicable = {k: v for k, v in modules.items() if v != "not_applicable"}
    missing = [k for k in applicable if not payload.get(k)]
    unverified = [k for k, v in applicable.items() if v != "verified"]
    total = len(applicable)

    def metric(gaps, minimum):
        usable = total - len(gaps)
        return {"total": total, "usable": usable, "minimum": minimum, "gaps": gaps,
                "met": meets(usable, total, minimum)}

    complete = metric(missing, targets.min_completeness)
    verified = metric(unverified, targets.min_verified)
    result = {"completeness": complete, "verified": verified, "met": complete["met"] and verified["met"],
              "verified_empty": [k for k in missing if modules[k] == "verified"]}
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
