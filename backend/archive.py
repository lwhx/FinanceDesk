import hashlib
import json
from datetime import datetime, timezone
from sqlalchemy import and_, select, insert, update
from .db import reports, versions, stock_refs, calendar, logs, legacy_tests, scheduled_reports
from .report_quality import assess, template_verdict
from .report_values import SNAPSHOT_AMOUNTS, TIMED_SECTIONS, RowEvidence, aware_timestamp, closing_sources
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


def _quote_hash(payload, digest, *, saved_at=None):
    """Only changes in a cited quote's closing eligibility affect deduplication."""
    if session_name(payload.get("report_type", LIVE)) != "post_market":
        return digest
    sections = ("stock_daily", "portfolio_snapshot")
    if not any(payload.get(section) for section in sections):
        return digest
    day = payload["trade_date"]
    # Persist a deterministic signature, independent of the wall clock on retries.
    ids = closing_sources(payload, day, check_now=False, saved_at=saved_at)
    # v1.1.6 signatures had no write-time bound. Use a distinct namespace so an
    # earlier version with an ineligible future quote cannot mask its correction.
    if saved_at is not None:
        digest = "timed-close-v2/" + digest
    late_or_early = []
    for section in sections:
        evidence = RowEvidence(payload, section, day)
        for index, row in enumerate(payload.get(section, [])):
            if row.get("close") is not None and "invalid_close_time" in evidence.problems(row, close_ids=ids):
                late_or_early.append((section, index))
    return hashlib.sha256((digest + json.dumps(late_or_early)).encode()).hexdigest()


def _timed_sections(payload, *, legacy_118=False):
    for section in TIMED_SECTIONS:
        status = payload["data_quality"][section]["status"]
        # A verified empty snapshot/list is itself a statistical observation.
        if (status in ("verified", "partial") and payload[section]
                or status == "verified" and section in ("portfolio_snapshot", "dragon_tiger_list")):
            yield section
    if (not legacy_118 and payload.get("stock_daily")
            and session_name(payload.get("report_type", LIVE)) != "post_market"):
        yield "stock_daily"


def _evidence_hash(payload, legacy, *, saved_at, legacy_118=False, legacy_119=False):
    """Hash the change in eligibility, not harmless timestamp churn or timezone notation."""
    digest = _quote_hash(payload, legacy, saved_at=saved_at)
    sections = list(_timed_sections(payload, legacy_118=legacy_118))
    if not sections:
        return digest
    excluded = []
    for section in sections:
        evidence = RowEvidence(payload, section, payload["trade_date"], saved_at=saved_at,
                               check_now=False, legacy_times=legacy_118)
        rows = payload[section]
        for index, row in enumerate((rows or [{}]) if isinstance(rows, list) else [rows]):
            invalid = (evidence.early_quote_time_invalid(row) if section == "stock_daily"
                       else "invalid_source_time" in evidence.problems(row))
            if invalid:
                excluded.append((section, index))
    # A previously accepted pre-day source can now be repaired. Do not let
    # its stored signature collide with a freshly validated observation.
    namespace = "timed-evidence-v3/" if legacy_118 else "timed-evidence-v4/"
    if not (legacy_118 or legacy_119) and any(
        row.get("close") is None and any(row.get(key) is not None for key in SNAPSHOT_AMOUNTS)
        for row in payload["portfolio_snapshot"]
    ) and session_name(payload.get("report_type", LIVE)) == "post_market":
        # Distinguish corrections of amount-only evidence from retries of older versions.
        namespace = "timed-amount-v1/"
        day = payload["trade_date"]
        eligible = closing_sources(payload, day, saved_at=saved_at, check_now=False)
        evidence = RowEvidence(payload, "portfolio_snapshot", day, check_now=False)
        for index, row in enumerate(payload["portfolio_snapshot"]):
            if (row.get("close") is None and any(row.get(key) is not None for key in SNAPSHOT_AMOUNTS)
                    and "invalid_close_time" in evidence.problems(row, close_ids=eligible)):
                excluded.append(("snapshot_amount", index))
    return hashlib.sha256((namespace + digest + json.dumps(excluded)).encode()).hexdigest()


def canonical_hash(payload, *, saved_at=None):
    """Omitting saved_at reproduces the unbounded v1.1.6 signature."""
    legacy = _legacy_hash(payload)
    return (_quote_hash(payload, legacy) if saved_at is None
            else _evidence_hash(payload, legacy, saved_at=saved_at))


def _future_retry(conn, key, generated, payload, legacy):
    """Compare instants without losing precision to SQLite's date conversions."""
    v = versions.c
    for row in conn.execute(select(v.version, v.saved_at, v.generated_at).where(key)):
        saved = aware_timestamp(row.saved_at)
        if saved is None or generated <= saved or generated != aware_timestamp(row.generated_at):
            continue
        previous = json.loads(conn.scalar(select(v.payload).where(key, v.version == row.version)))
        if (_legacy_hash(previous) == legacy
                and {s["id"]: aware_timestamp(s.get("acquired_at")) for s in previous["data_sources"]}
                == {s["id"]: aware_timestamp(s["acquired_at"]) for s in payload["data_sources"]}):
            return row
    return None


def protocol_ready(report, explicit, strict, targets):
    from .quality_targets import guarded_targets
    return (explicit and strict and report.is_test is False
            and report.report_type in ("pre_market", "intraday", "post_market")
            and targets is not None and guarded_targets(report.report_type, targets.model_dump()))


def publish(engine, report: DailyReport, origin: str, source: str="unknown",
            token_id: int | None=None, token_name: str | None=None, dry_run: bool=False,
            *, backfill: bool=False, require_clean: bool=False, targets=None, repair=None, complete_protocol=False):
    payload = report.model_dump(mode="json")
    day = report.trade_date.isoformat()
    is_test = test_marker(payload)
    session = session_name(report.report_type)
    kind = storage_key(session, is_test)
    legacy = _legacy_hash(payload)
    key = and_(reports.c.trade_date == day, reports.c.report_type == kind)
    version_key = and_(versions.c.trade_date == day, versions.c.report_type == kind)
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if dry_run else "BEGIN IMMEDIATE")
        guarded = False
        if source == "mcp" and not is_test:
            from .admin_history import guard_enabled
            guarded = guard_enabled(conn)
            if guarded and not dry_run and not protocol_ready(report, complete_protocol, require_clean, targets):
                return {"success": False, "status": "rejected", "dry_run": True,
                        "projected_status": None, "error_code": "mcp_protocol_required",
                        "retryable": False, "report_url": None, "version": None,
                        "is_test": False, "report_type": session, "quality": None, "trade_date": day}
        # Use the same SQLite snapshot (write lock for submissions) for the
        # quality decision and insert, even if the client already did a dry run.
        saved_at = now()
        digest = _evidence_hash(payload, legacy, saved_at=saved_at)
        current = conn.execute(select(reports.c.latest_version).where(key)).scalar_one_or_none()
        replay = None
        if current is not None and digest != legacy:
            replay = _future_retry(conn, version_key, report.generated_at, payload, legacy)
        quality = assess(payload, conn, targets=targets, saved_at=replay.saved_at if replay else saved_at,
                         archived=current is not None, strict=require_clean,
                         evidence_rows=repair is not None and require_clean)
        below_target = not quality["targets"]["met"]
        # Keep ordinary old-client submissions compatible. Explicit row evidence
        # is mandatory for checklist repairs and opt-in protected MCP reports.
        if require_clean and (repair is not None or guarded):
            quality["acceptance"] = template_verdict(quality)
            needs_review = not quality["acceptance"]["met"]
        else:
            needs_review = require_clean and (quality["warnings"] or quality["exclusions"])
        if below_target or needs_review:
            return {"success": False, "status": "rejected", "dry_run": True,
                    "projected_status": None,
                    "error_code": "quality_target_missed" if below_target else "quality_review_required",
                    "retryable": False, "report_url": None, "version": None,
                    "is_test": is_test, "report_type": session, "quality": quality, "trade_date": day}

        def result(status, version=None, code=None):
            if repair is not None and status == "duplicate":
                status, code = "rejected", "repair_duplicate"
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
        if repair is not None and (is_test or current is None or current != report.base_version):
            return result("conflict", current, "base_version_mismatch")
        if backfill or repair is not None:
            if backfill and (is_test or current is not None or report.base_version is not None):
                return result("conflict", current, "backfill_requires_first_version")
            # Recheck under the archive write lock. An appointment can be made after preview.
            c = scheduled_reports.c
            if conn.scalar(select(c.id).where(c.trade_date == day, c.report_type == session,
                                              c.status.in_(("pending", "running"))).limit(1)):
                return result("conflict", code="schedule_slot_busy")
        if replay is not None:
            return result("duplicate", replay.version)
        duplicate = conn.execute(select(versions.c.version).where(
            version_key, versions.c.content_hash == digest)).scalar_one_or_none()
        if duplicate is not None:
            return result("duplicate", duplicate)
        if digest != legacy and current is not None:
            # Read pre-v1.1.10 versions in place. Compare the eligibility they
            # actually had at write time, keeping all legacy formats intact.
            old_hashes = {legacy, _quote_hash(payload, legacy),
                          _quote_hash(payload, legacy, saved_at=saved_at),
                          _evidence_hash(payload, legacy, saved_at=saved_at, legacy_119=True),
                          _evidence_hash(payload, legacy, saved_at=saved_at, legacy_118=True)}
            for old in conn.execute(select(versions.c.version, versions.c.payload, versions.c.saved_at)
                                    .where(version_key, versions.c.content_hash.in_(old_hashes))):
                if _evidence_hash(json.loads(old.payload), legacy, saved_at=old.saved_at) == digest:
                    return result("duplicate", old.version)
        open_day = conn.execute(select(calendar.c.is_open).where(
            calendar.c.trade_date == day)).scalar_one_or_none()
        if open_day != 1:
            return result("rejected", code="calendar_missing" if open_day is None else "market_closed")
        if current != report.base_version:
            return result("conflict", current, "base_version_mismatch")
        if current is not None:
            prior = conn.execute(select(versions.c.payload, versions.c.saved_at).where(
                version_key, versions.c.version == current)).one()
            previous = json.loads(prior.payload)
            generated = datetime.fromisoformat(previous["generated_at"])
            written = aware_timestamp(prior.saved_at)
            # A future-dated observation cannot set the lower bound for its own
            # repair. The current base version is still required.
            has_quotes = session == "post_market" and any(
                row.get("close") is not None for name in ("stock_daily", "portfolio_snapshot")
                for row in previous.get(name, []))
            fixing_clock = (written is not None and generated > written
                            and report.generated_at <= datetime.fromisoformat(saved_at)
                            and (has_quotes or any(_timed_sections(previous))))
            if report.generated_at <= generated and not fixing_clock:
                return result("conflict", current, "stale_generation")
            for section, old_quality in previous["data_quality"].items():
                new_status = payload["data_quality"][section]["status"]
                if old_quality["status"] == "verified" and new_status != "verified":
                    return result("rejected", current, "verified_section_downgrade")
                if old_quality["status"] == "partial" and new_status not in ("verified", "partial"):
                    return result("rejected", current, "partial_section_downgrade")
        version = (current or 0) + 1
        if repair is not None:
            review = repair.check(previous, payload, quality, dry_run, conn=conn, saved_at=prior.saved_at)
            if dry_run:
                return {**result("updated", version), "repair": review}
        if dry_run:
            return result("created" if current is None else "updated", version)
        if current is None:
            conn.execute(insert(reports).values(trade_date=day, report_type=kind, latest_version=version))
        conn.execute(insert(versions).values(trade_date=day, report_type=kind, version=version,
                     content_hash=digest, generated_at=report.generated_at.isoformat(), saved_at=saved_at,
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
