import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import and_, select, insert, update
from .db import reports, versions, stock_refs, calendar, logs, legacy_tests, scheduled_reports
from .report_quality import assess
from .report_values import RowEvidence, closing_sources
from .report_notifications import queue_report
from .report_spaces import LIVE, session_name, storage_key, test_marker
from .schemas import DailyReport, STOCK_SECTIONS, valid_symbol


def now():
    return datetime.now(timezone.utc).isoformat()


def _legacy_hash(payload):
    business = {k: v for k, v in payload.items() if k not in ("generated_at", "base_version", "is_test")}
    if business.get("report_type") == "post_market":
        business["report_type"] = LIVE
    # Up to v1.1.5 the digest excluded acquisition times unconditionally.
    business["data_sources"] = [
        {k: v for k, v in source.items() if k != "acquired_at"}
        for source in sorted(business["data_sources"], key=lambda s: s["id"])
    ]
    encoded = json.dumps(business, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _quote_hash(payload, digest):
    """Only changes in a cited quote's closing eligibility affect deduplication."""
    if session_name(payload.get("report_type", LIVE)) != "post_market":
        return digest
    sections = ("stock_daily", "portfolio_snapshot")
    if not any(payload.get(section) for section in sections):
        return digest
    day = payload["trade_date"]
    # Persist a deterministic signature, independent of the wall clock on retries.
    ids = closing_sources(payload, day, check_now=False)
    late_or_early = []
    for section in sections:
        evidence = RowEvidence(payload, section, day)
        for index, row in enumerate(payload.get(section, [])):
            if row.get("close") is not None and "invalid_close_time" in evidence.problems(row, close_ids=ids):
                late_or_early.append((section, index))
    return hashlib.sha256((digest + json.dumps(late_or_early)).encode()).hexdigest()


def canonical_hash(payload):
    return _quote_hash(payload, _legacy_hash(payload))


def publish(engine, report: DailyReport, origin: str, source: str="unknown",
            token_id: int | None=None, token_name: str | None=None, dry_run: bool=False,
            *, backfill: bool=False, require_clean: bool=False, targets=None):
    payload = report.model_dump(mode="json")
    day = report.trade_date.isoformat()
    is_test = test_marker(payload)
    session = session_name(report.report_type)
    kind = storage_key(session, is_test)
    legacy = _legacy_hash(payload)
    digest = _quote_hash(payload, legacy)
    key = and_(reports.c.trade_date == day, reports.c.report_type == kind)
    version_key = and_(versions.c.trade_date == day, versions.c.report_type == kind)
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if dry_run else "BEGIN IMMEDIATE")
        # Use the same SQLite snapshot (write lock for submissions) for the
        # quality decision and insert, even if the client already did a dry run.
        quality = assess(payload, conn, targets=targets)
        below_target = not quality["targets"]["met"]
        if below_target or (require_clean and (quality["warnings"] or quality["exclusions"])):
            return {"success": False, "status": "rejected", "dry_run": True,
                    "projected_status": None,
                    "error_code": "quality_target_missed" if below_target else "quality_review_required",
                    "retryable": False, "report_url": None, "version": None,
                    "is_test": is_test, "report_type": session, "quality": quality, "trade_date": day}

        def result(status, version=None, code=None):
            if not dry_run:
                conn.execute(insert(logs).values(saved_at=now(), trade_date=day,
                             status=status, version=version, error_code=code, source=source,
                             token_id=token_id, token_name=token_name, is_test=int(is_test), report_type=session))
            success = status in ("created", "duplicate", "updated")
            url = f"{origin}/?date={day}&version={version}"
            if report.report_type != LIVE:
                url += "&report_type=" + session
            if is_test:
                url += "&test=1"
            return {"success": success, "status": "preview" if dry_run and success else status,
                    "dry_run": dry_run, "projected_status": status if dry_run else None,
                    "is_test": is_test, "report_type": session, "quality": quality, "trade_date": day,
                    "version": version, "error_code": code, "retryable": False,
                    "report_url": url if success and not dry_run else None}
        if session == "post_market" and conn.scalar(select(legacy_tests.c.version).where(legacy_tests.c.trade_date == day).limit(1)):
            return result("rejected", code="test_migration_pending")
        current = conn.execute(select(reports.c.latest_version).where(key)).scalar_one_or_none()
        if backfill:
            if is_test or current is not None or report.base_version is not None:
                return result("conflict", current, "backfill_requires_first_version")
            # Recheck under the archive write lock. An appointment can be made after preview.
            c = scheduled_reports.c
            if conn.scalar(select(c.id).where(c.trade_date == day, c.report_type == session,
                                              c.status.in_(("pending", "running"))).limit(1)):
                return result("conflict", code="schedule_slot_busy")
        duplicate = conn.execute(select(versions.c.version).where(
            version_key, versions.c.content_hash == digest)).scalar_one_or_none()
        if duplicate is not None:
            return result("duplicate", duplicate)
        if digest != legacy and current is not None:
            # Read old versions in place. Their stored digest ignored all source
            # times, including a move across the exchange close.
            old = conn.execute(select(versions.c.version, versions.c.payload).where(
                version_key, versions.c.content_hash == legacy)).first()
            if old and _quote_hash(json.loads(old.payload), legacy) == digest:
                return result("duplicate", old.version)
        open_day = conn.execute(select(calendar.c.is_open).where(
            calendar.c.trade_date == day)).scalar_one_or_none()
        if open_day != 1:
            return result("rejected", code="calendar_missing" if open_day is None else "market_closed")
        if current != report.base_version:
            return result("conflict", current, "base_version_mismatch")
        if current is not None:
            previous = json.loads(conn.execute(select(versions.c.payload).where(
                version_key, versions.c.version == current)).scalar_one())
            if report.generated_at <= datetime.fromisoformat(previous["generated_at"]):
                return result("conflict", current, "stale_generation")
            for section, old_quality in previous["data_quality"].items():
                new_status = payload["data_quality"][section]["status"]
                if old_quality["status"] == "verified" and new_status != "verified":
                    return result("rejected", current, "verified_section_downgrade")
                if old_quality["status"] == "partial" and new_status not in ("verified", "partial"):
                    return result("rejected", current, "partial_section_downgrade")
        version = (current or 0) + 1
        if dry_run:
            return result("created" if current is None else "updated", version)
        if current is None:
            conn.execute(insert(reports).values(trade_date=day, report_type=kind, latest_version=version))
        conn.execute(insert(versions).values(trade_date=day, report_type=kind, version=version,
                     content_hash=digest, generated_at=report.generated_at.isoformat(), saved_at=now(),
                     payload=json.dumps(payload, ensure_ascii=False, allow_nan=False)))
        refs = []
        for section in (*STOCK_SECTIONS, "tomorrow_watchlist", "risk_alerts"):
            for idx, row in enumerate(payload[section]):
                if valid_symbol(row):
                    refs.append(dict(trade_date=day, report_type=kind, version=version,
                        section=section, row_index=idx, market=row["market"], code=row["code"],
                        name=str(row.get("name") or "")[:150]))
        if refs:
            conn.execute(insert(stock_refs), refs)
        if current is not None:
            conn.execute(update(reports).where(key).values(latest_version=version))
        if not is_test:
            queue_report(conn, day, session, version, origin)
        return result("created" if current is None else "updated", version)
