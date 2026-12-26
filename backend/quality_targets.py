"""Publication targets use the historical review denominator, never rounded percentages."""
from typing import Annotated

from pydantic import Field

from .schemas import StrictModel

Percent = Annotated[int, Field(strict=True, ge=0, le=100)]


class Targets(StrictModel):
    min_completeness: Percent = 0
    min_verified: Percent = 0


def coverage_targets(payload, modules, targets: Targets):
    applicable = {k: v for k, v in modules.items() if v != "not_applicable"}
    missing = [k for k in applicable if not payload.get(k)]
    unverified = [k for k, v in applicable.items() if v != "verified"]
    total = len(applicable)

    def metric(gaps, minimum):
        usable = total - len(gaps)
        return {"total": total, "usable": usable, "minimum": minimum, "gaps": gaps,
                "met": minimum == 0 or (total > 0 and 100 * usable >= minimum * total)}

    complete = metric(missing, targets.min_completeness)
    verified = metric(unverified, targets.min_verified)
    return {"completeness": complete, "verified": verified, "met": complete["met"] and verified["met"]}
