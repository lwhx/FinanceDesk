"""Resolve archived observations on read, without modifying the submitted evidence."""
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal


class RowEvidence:
    """A partial section never vouches for an individual row or a complete snapshot."""

    def __init__(self, payload, section, day):
        self.day = day
        quality = payload.get("data_quality", {}).get(section, {})
        self.status = quality.get("status")
        allowed = set(quality.get("source_ids", []))
        self.verified_ids = {s["id"] for s in payload.get("data_sources", [])
                             if s["id"] in allowed and s["status"] == "verified" and s["data_date"] == day}
        self.valid_section_sources = bool(allowed) and allowed == self.verified_ids

    def problems(self, row, *, require_section=False):
        problems = []
        # A partial list can substantiate individual rows. An aggregate (funds or
        # breadth) still needs a verified section for the entire market.
        individual = self.status == "partial" and not require_section
        if ((self.status != "verified" and not individual)
                or row.get("verification_status", None if individual else "verified") != "verified"):
            problems.append("unverified")
        if row.get("trade_date", None if individual else self.day) != self.day:
            problems.append("wrong_day")
        # Also check inherited sources when reading historical snapshots directly.
        if self.status == "verified" and not self.valid_section_sources:
            problems.append("unverified_source")
        elif individual or "source_ids" in row:
            refs = row.get("source_ids")
            if (not isinstance(refs, list) or not refs or len(refs) > len(self.verified_ids)
                    or not all(isinstance(ref, str) and ref in self.verified_ids for ref in refs)
                    or len(set(refs)) != len(refs)):
                problems.append("unverified_source")
        return problems


def number(value, minimum, maximum, scale=4):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    # Python prints e.g. 0.00001 as 1e-05. Expand only numeric inputs without
    # rounding. Protocol strings still require ordinary decimal notation.
    raw = format(Decimal(str(value)), "f") if isinstance(value, float) else str(value)
    if not re.fullmatch(r"-?[0-9]{1,18}(\.[0-9]{1,8})?", raw):
        return None
    d = Decimal(raw)
    if not Decimal(minimum) <= d <= Decimal(maximum) or d.as_tuple().exponent < -scale:
        return None
    return d


def percent(value):
    return number(value, "-100", "10000", 8)


def identifier(value):
    # Stable namespaced identifier, never derive sector identity from display name.
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}", value):
        return value
    return None


# Known historical spellings only. Do not infer coverage from a free-text note
# or collapse a two-exchange series into one including Beijing.
_MARKET_SCOPES = {
    "沪深": "SH_SZ", "沪深两市": "SH_SZ", "CN:SSE-SZSE": "SH_SZ",
    "沪深北": "SH_SZ_BJ", "沪深京": "SH_SZ_BJ", "沪深北三市": "SH_SZ_BJ",
    "沪深京三市": "SH_SZ_BJ", "CN:SSE-SZSE-BSE": "SH_SZ_BJ",
    "A股": "a-share", "A 股": "a-share", "全部A股": "a-share",
}


def market_scope(value):
    if not isinstance(value, str):
        return None
    scope = value.strip()
    return _MARKET_SCOPES.get(scope) or identifier(scope)


def series_id(row, section):
    key = identifier(row.get("series_id"))
    if key:
        return key
    if section == "sector_rankings" and "series_id" not in row:
        code = row.get("thscode")
        if isinstance(code, str) and re.fullmatch(r"[0-9]{6}\.TI", code, re.IGNORECASE):
            return "ths:" + code.upper()
    if section == "market_indices":
        market, code = row.get("market"), row.get("code")
        if market in ("SH", "SZ", "BJ") and isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code):
            return market + ":" + code
    return None


PERCENT_FIELDS = ("pct_change", "change_pct", "price_change_ratio_pct")
UNIT_FIELDS = ("unit", *(field + "_unit" for field in PERCENT_FIELDS))


@dataclass(frozen=True)
class SeriesReading:
    key: str | None
    value: Decimal | None
    problems: tuple[str, ...]


def series_readings(payload, section, day):
    """One result per input, in source order, shared by quality, periods and notices."""
    rows = payload.get(section, [])
    evidence = RowEvidence(payload, section, day)
    keys = [series_id(row, section) for row in rows]
    counts = Counter(keys)
    for row, key in zip(rows, keys):
        problems = evidence.problems(row)
        if key is None:
            problems.append("missing_id")
        elif counts[key] > 1:
            # Detect ambiguity before removing rows with bad dates, sources or values.
            problems.append("duplicate_id")
        if any(row[field] not in ("%", "percent") for field in UNIT_FIELDS if field in row):
            problems.append("invalid_unit")
        values = {percent(row[field]) for field in PERCENT_FIELDS if field in row}
        if not values or None in values:
            problems.append("invalid_value")
        elif len(values) > 1:
            problems.append("alias_conflict")
        yield SeriesReading(key, None if problems else next(iter(values)), tuple(problems))
