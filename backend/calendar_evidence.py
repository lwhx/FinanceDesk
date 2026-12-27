"""Shared calendar evidence checks for new data and legacy corrections."""
from datetime import datetime, timezone


def named(value):
    key = (value or "").strip().casefold()
    return bool(key and key.strip("-—").strip()) and key not in {
        "未知", "待补", "待核实", "暂无", "unknown", "n/a", "null", "none", "未提供"
    }


def valid_record(record):
    if not named(record["provider"]) or not named(record["tool"]):
        return False
    try:
        when = datetime.fromisoformat(record["acquired_at"])
        return when.tzinfo is not None and when <= datetime.now(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return False
