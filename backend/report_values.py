"""Resolve archived observations on read, without modifying the submitted evidence."""
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from .source_match import compatible_set
from .schemas import SH, valid_symbol


def closing_time(day):
    return datetime.combine(day, time(15), SH)


def aware_timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value if isinstance(value, datetime) and value.utcoffset() is not None else None


def timely_sources(payload, day, *, saved_at=None, check_now=True, earliest=None):
    """Check instants, including equivalent UTC offsets and later backfills."""
    generated = aware_timestamp(payload.get("generated_at"))
    # A version can never acquire evidence after it was written. A later
    # recheck must apply both that immutable bound and the current time.
    saved = aware_timestamp(saved_at)
    if (generated is None or (saved_at is not None and (saved is None or generated > saved))
            or (check_now and generated > datetime.now(SH))):
        return set()
    return {s["id"] for s in payload.get("data_sources", [])
            if s.get("data_date") == day and (at := aware_timestamp(s.get("acquired_at")))
            and (earliest is None or earliest <= at) and at <= generated}


def closing_sources(payload, day, *, saved_at=None, check_now=True):
    return timely_sources(payload, day, saved_at=saved_at, check_now=check_now,
                          earliest=closing_time(date.fromisoformat(day)))


SNAPSHOT_AMOUNTS = ("market_value_cny", "unrealized_pnl_cny", "daily_pnl_cny")


TIMED_SECTIONS = ("market_indices", "sector_rankings", "market_funds", "market_sentiment",
                  "portfolio_snapshot", "dragon_tiger_list")


class RowEvidence:
    """A partial section never vouches for an individual row or a complete snapshot."""

    def __init__(self, payload, section, day, *, saved_at=None, check_now=True, legacy_times=False):
        self.day = day
        # Today's observations cannot predate the trading day in China. Holdings
        # may have been confirmed earlier. The close has its own 15:00 floor.
        earliest = None if legacy_times or section == "portfolio_snapshot" else (
            datetime.combine(date.fromisoformat(day), time.min, SH))
        self.timely_ids = timely_sources(payload, day, saved_at=saved_at, check_now=check_now,
                                         earliest=earliest)
        quality = payload.get("data_quality", {}).get(section, {})
        self.status = quality.get("status")
        allowed = set(quality.get("source_ids", []))
        if len(allowed) != len(quality.get("source_ids", [])):
            allowed = set()
        self.allowed = allowed
        self.section = section
        self.sources = {s["id"]: s for s in payload.get("data_sources", []) if s["id"] in allowed}
        # A source with a mismatched data date is also ineligible for a
        # same-day quote. A wrong date must not hide a future timestamp.
        self.invalid_times = {s["id"] for s in payload.get("data_sources", [])
                              if s["id"] not in self.timely_ids} if section == "stock_daily" else set()
        self.verified_ids = {s["id"] for s in payload.get("data_sources", [])
                             if s["id"] in allowed and s.get("status") == "verified" and s.get("data_date") == day}
        # Wrong-day sources are already classified as invalid_source_time for early quotes.
        self.quote_refs = {s["id"] for s in payload.get("data_sources", [])
                           if s["id"] in allowed and s.get("status") == "verified"} if section == "stock_daily" else set()
        self.valid_section_sources = bool(allowed) and allowed == self.verified_ids

    def incompatible(self, row, *, quote=False):
        refs = row.get("source_ids", self.allowed)
        if not isinstance(refs, (list, set)):
            return False
        selected = [self.sources[k] for k in refs if isinstance(k, str) and k in self.sources]
        return not compatible_set(self.section, row, selected, quote=quote)

    def invalid_quote_refs(self, row):
        if self.incompatible(row):
            return True
        if "source_ids" not in row:
            return self.status != "verified" or not self.allowed or self.allowed != self.quote_refs
        refs = row["source_ids"]
        return (not isinstance(refs, list) or not refs or len(refs) > len(self.quote_refs)
                or not all(isinstance(ref, str) and ref in self.quote_refs for ref in refs)
                or len(set(refs)) != len(refs))

    def early_quote_time_invalid(self, row):
        # Early reports may include reference prices. Check acquisition time
        # even on a partially verified row, without imposing any EOD rules.
        if not self.invalid_times:
            return False
        refs = row.get("source_ids")
        if not isinstance(refs, list) or not refs:
            return not self.invalid_times.isdisjoint(self.allowed)
        return any(isinstance(ref, str) and ref in self.invalid_times for ref in refs)

    def problems(self, row, *, require_section=False, close_ids=None):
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
        if not problems and self.incompatible(row, quote=close_ids is not None):
            problems.append("unverified_source")
        # A position may be confirmed before the close, but never after generation.
        eligible = self.timely_ids if close_ids is None else close_ids
        if not problems and not eligible.issuperset(row.get("source_ids", self.verified_ids)):
            problems.append("invalid_source_time" if close_ids is None else "invalid_close_time")
        return problems


def dragon_issues(payload, day, *, saved_at=None):
    """Only a whole, verified daily list (including verified zero) establishes coverage."""
    rows = payload.get("dragon_tiger_list", [])
    evidence = RowEvidence(payload, "dragon_tiger_list", day, saved_at=saved_at)
    if not rows and evidence.status == "partial":
        yield None, "partial_list"
    if not rows and evidence.status == "verified":
        for reason in evidence.problems({}):
            yield None, reason
    for index, row in enumerate(rows):
        if evidence.status == "partial":
            yield index, "partial_list"
        if not valid_symbol(row):
            yield index, "invalid_symbol"
        for reason in evidence.problems(row):
            yield index, reason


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


# Daily bars and the supplemental quote API use individual shares or fund
# units. Only explicit volume fields can establish the submitted unit.
VOLUME_FACTORS = {
    "股": 1, "份": 1, "shares": 1, "units": 1,
    "手": 100, "lots": 100, "万股": 10000, "万份": 10000,
}


def report_volume(row):
    """Return the exact integer count and optional (reason, field) diagnostic."""
    observations = set()
    for field in ("volume", "volume_shares"):
        if row.get(field) is None:
            continue
        unit = row.get(field + "_unit", "shares" if field == "volume_shares" else None)
        factor = VOLUME_FACTORS.get(unit) if isinstance(unit, str) else None
        if (not factor or (field == "volume_shares" and factor != 1)
                or (factor == 100 and row.get("lot_size", 100) != 100)):
            return None, ("invalid_volume_unit", field + "_unit")
        amount = number(row[field], 0, 10**15, 8)
        count = amount * factor if amount is not None else None
        if count is None or count > 10**15 or count != count.to_integral_value():
            return None, ("invalid_volume", field)
        observations.add(int(count))
    if len(observations) > 1:
        return None, ("volume_conflict", "volume / volume_shares")
    return next(iter(observations), None), None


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


def series_readings(payload, section, day, *, saved_at=None):
    """One result per input, in source order, shared by quality, periods and notices."""
    rows = payload.get(section, [])
    evidence = RowEvidence(payload, section, day, saved_at=saved_at)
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
