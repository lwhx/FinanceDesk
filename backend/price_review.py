"""Recheck stored daily supplements on read. Retain original values in the archive."""
import json
from datetime import date, datetime

from .report_values import aware_timestamp, closing_time
from .schemas import SH
from .source_match import matches


BAR_FIELDS = ("open", "high", "low", "close", "volume")
SOURCE_FIELDS = ("provider", "tool", "acquired_at")


def provenance(row):
    keys = [k for k in BAR_FIELDS if row[k] is not None]
    if not row["field_sources"]:
        # Pre-0016 rows only retained the last contributor.
        return {k: {**{name: row[name] for name in SOURCE_FIELDS}, "legacy": True} for k in keys}
    try:
        data = json.loads(row["field_sources"])
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: {name: v for name, v in data[k].items()
                if (name in SOURCE_FIELDS and isinstance(v, str)) or (name == "legacy" and v is True)}
            for k in keys if isinstance(data.get(k), dict)}


def review_supplement(row):
    """Verify the source of each contributed field separately, without a last-writer fallback."""
    sources = provenance(row)
    values = {k: row[k] for k in BAR_FIELDS}
    rejected = []
    cutoff = closing_time(date.fromisoformat(row["trade_date"]))
    now = datetime.now(SH)
    for field, value in values.items():
        if value is None:
            continue
        source = sources.get(field, {})
        at = aware_timestamp(source.get("acquired_at"))
        if not all(source.get(k, "").strip() for k in SOURCE_FIELDS):
            issue = "missing_source"
        elif not matches("stock_daily", row, source):
            issue = "incompatible_source"
        elif not at or not cutoff <= at <= now:
            issue = "invalid_close_time"
        else:
            continue
        rejected.append(dict(field=field, value=value, reason=issue, source=source))
        values[field] = None
    # An invalid close cannot underpin this bar. Keep a valid close even if
    # one contributor to the open / high / low group is no longer eligible.
    if values["close"] is None or not all(values[k] is not None for k in BAR_FIELDS[:3]):
        values.update(open=None, high=None, low=None)
    if values["close"] is None:
        values["volume"] = None
    approved = {k: v for k, v in sources.items() if values[k] is not None}
    return values, approved, rejected
