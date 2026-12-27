"""Durable local jobs for explicit, one-time publication of already written reports."""
import hashlib
import json
import re
import time
from datetime import datetime
from threading import Event, Thread
from zoneinfo import ZoneInfo

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError, OperationalError, TimeoutError as PoolTimeout

from .archive import publish
from .crypto import CryptoError
from .db import scheduled_reports as jobs
from .quality_targets import Targets
from .portfolio import LedgerError
from .report_spaces import session_name, test_marker
from .schemas import DailyReport

ACTIVE = ("pending", "running")
LEASE = 120
MAX_ATTEMPTS = 3


def now():
    return int(time.time())


class ScheduleWorker:
    def __init__(self, ctx):
        self.ctx = ctx
        self.stop_event = Event()
        self.thread = None

    def start(self):
        if self.thread is None:
            self.stop_event.clear()
            self.thread = Thread(target=self.loop, daemon=True, name="scheduled-reports")
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=12)
            if not self.thread.is_alive():
                self.thread = None

    def loop(self):
        while not self.stop_event.is_set():
            try:
                if self.tick():
                    continue
            except Exception:
                # A failed DB write leaves the lease recoverable. Never log drafts.
                pass
            self.stop_event.wait(10)

    def tick(self, timestamp=None):
        stamp = now() if timestamp is None else timestamp
        row = claim(self.ctx.engine, stamp)
        if row is None:
            return False
        execute(self.ctx, row, stamp)
        return True


def claim(engine, stamp):
    """One compare-and-set also reclaims work after a crash. No write lock when idle."""
    c = jobs.c
    due = select(jobs).where(c.status.in_(ACTIVE), c.next_attempt <= stamp,
                             c.run_at <= stamp).order_by(c.next_attempt, c.id).limit(1)
    with engine.connect() as conn:
        job = conn.execute(due).mappings().first()
    if not job:
        return None
    lease = dict(status="running", next_attempt=stamp + LEASE, attempts=min(job.attempts + 1, MAX_ATTEMPTS))
    with engine.begin() as conn:
        changed = conn.execute(update(jobs).where(
            c.id == job.id, c.status == job.status, c.attempts == job.attempts,
            c.next_attempt == job.next_attempt).values(**lease)).rowcount
    if changed:
        return {**job, **lease, "exhausted": job.attempts >= MAX_ATTEMPTS}
    return None


def resolve_run_at(value, zone_name, stamp):
    """Only wall times in the configured zone. Reject skipped or ambiguous DST minutes."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:[0-5]\d)?", value):
        raise LedgerError("invalid_schedule_time", 422)
    zone = ZoneInfo(zone_name)
    try:
        parsed = datetime.fromisoformat(value)
        wall = parsed.replace(tzinfo=None)
        choices = set()
        for fold in (0, 1):
            local = wall.replace(tzinfo=zone, fold=fold)
            ts = int(local.timestamp())
            if datetime.fromtimestamp(ts, zone).replace(tzinfo=None) != wall:
                continue
            if parsed.tzinfo is None or parsed.utcoffset() == local.utcoffset():
                choices.add(ts)
    except (ValueError, OverflowError, OSError):
        raise LedgerError("invalid_schedule_time", 422) from None
    if len(choices) != 1:
        raise LedgerError("invalid_schedule_time", 422)
    run_at = choices.pop()
    if not stamp < run_at <= stamp + 7 * 86400:
        raise LedgerError("schedule_out_of_range", 422)
    return run_at


def draft_key(row):
    return f"scheduled-report/{row['id']}/{row['trade_date']}/{row['report_type']}/{row['run_at']}"


def prepare(ctx, body, confirmation=None):
    """Repeat preflight on confirmation; do not store a draft merely for preview."""
    report = body.report
    if test_marker(report.model_dump(mode="json")):
        raise LedgerError("schedule_test_not_allowed", 422)
    if body.timezone != ctx.settings_store.snapshot().general.timezone:
        raise LedgerError("schedule_timezone_changed")
    run_at = resolve_run_at(body.run_at, body.timezone, now())
    if report.generated_at.timestamp() > run_at:
        raise LedgerError("schedule_before_generation", 422)
    targets = body.thresholds()
    receipt = publish(ctx.engine, report, ctx.current_origin(), source="scheduled", dry_run=True,
                      require_clean=body.require_clean, targets=targets)
    if receipt["error_code"] in ("quality_target_missed", "quality_review_required") and confirmation is None:
        return receipt
    if not receipt["success"]:
        raise LedgerError(receipt["error_code"] or "schedule_preflight_failed")
    if receipt["projected_status"] == "duplicate":
        raise LedgerError("schedule_duplicate")
    slot = dict(trade_date=receipt["trade_date"], report_type=receipt["report_type"])
    c = jobs.c
    latest = select(c.id, c.status).where(c.trade_date == slot["trade_date"],
                                         c.report_type == slot["report_type"]).order_by(c.id.desc()).limit(1)
    with ctx.engine.connect() as conn:
        prior = conn.execute(latest).first()
    if prior and prior.status in ACTIVE:
        raise LedgerError("schedule_slot_busy")
    # Bind the exact draft, target, projected version and last task ID to this preview.
    # Replaying an old confirmation after cancellation cannot resurrect a job.
    crypto = ctx.settings_store.crypto
    # Preserve column order in the user-supplied records, as direct imports do.
    draft = {"timezone": body.timezone, "report": report.model_dump(mode="json")}
    if body.require_clean:
        draft["require_clean"] = True
    if targets != Targets():
        # Keep 1.1.6's confirmation format when only module targets are used.
        draft["targets"] = {k: v for k, v in targets.model_dump().items()
                            if v or k in ("min_completeness", "min_verified")}
    raw = json.dumps(draft,
                     separators=(",", ":"), ensure_ascii=False)
    fingerprint = hashlib.sha256(f"{run_at}/{prior.id if prior else 0}/{receipt['version']}/{raw}".encode()).hexdigest()
    if confirmation is None:
        return {**receipt, "run_at": run_at, "timezone": body.timezone,
                "confirmation": crypto.encrypt("schedule-preview", fingerprint)}
    try:
        valid = crypto.decrypt("schedule-preview", confirmation) == fingerprint
    except CryptoError:
        valid = False
    if not valid:
        raise LedgerError("schedule_preview_changed")
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if conn.execute(latest).first() != prior:
            raise LedgerError("schedule_preview_changed")
        stamp = now()
        if run_at <= stamp:
            raise LedgerError("schedule_out_of_range", 422)
        values = dict(**slot, run_at=run_at, created_at=stamp, status="pending", attempts=0, next_attempt=run_at)
        try:
            values["id"] = conn.execute(insert(jobs).values(**values)).inserted_primary_key[0]
        except IntegrityError:
            raise LedgerError("schedule_slot_busy") from None
        conn.execute(update(jobs).where(c.id == values["id"]).values(payload=crypto.encrypt(draft_key(values), raw)))
    return values


def settle(ctx, row, stamp, *, error=None, retry=False, receipt=None):
    """Do not let the former owner of an expired lease overwrite a newer outcome."""
    c = jobs.c
    if error and retry and row["attempts"] < MAX_ATTEMPTS:
        values = dict(status="pending", last_error=error, next_attempt=stamp + 60 * row["attempts"])
    else:
        values = dict(status="failed" if error else "completed", finished_at=stamp,
                      last_error=error, payload=None, result=receipt["status"] if receipt else None,
                      version=receipt["version"] if receipt and receipt["success"] else None)
    with ctx.engine.begin() as conn:
        conn.execute(update(jobs).where(
            c.id == row["id"], c.status == "running", c.attempts == row["attempts"],
            c.next_attempt == row["next_attempt"]).values(**values))


def execute(ctx, row, stamp):
    try:
        raw = ctx.settings_store.crypto.decrypt(draft_key(row), row["payload"])
        draft = json.loads(raw)
        zone = ZoneInfo(draft["timezone"])
        strict = draft.get("require_clean", False)
        if type(strict) is not bool:
            raise ValueError
        targets = Targets.model_validate(draft.get("targets", {}))
        report = DailyReport.model_validate(draft["report"])
        if (test_marker(draft["report"]) or report.trade_date.isoformat() != row["trade_date"]
                or session_name(report.report_type) != row["report_type"]):
            raise ValueError
    except (CryptoError, ValueError, TypeError, KeyError, RecursionError):
        settle(ctx, row, stamp, error="schedule_draft_invalid")
        return

    expired = datetime.fromtimestamp(stamp, zone).date() != datetime.fromtimestamp(row["run_at"], zone).date()
    if expired and row["attempts"] == 1:
        # Nothing was ever dispatched. A later manual import cannot count as our own success.
        settle(ctx, row, stamp, error="schedule_expired")
        return
    try:
        # The archive itself enforces calendar, version, monotonic time and content deduplication.
        # After a crash following commit, even an expired job may acknowledge an existing copy.
        check_only = expired or row["exhausted"]
        receipt = publish(ctx.engine, report, ctx.current_origin(), source="scheduled", dry_run=check_only,
                          require_clean=strict, targets=targets)
    except (OperationalError, PoolTimeout):
        settle(ctx, row, stamp, error="database_unavailable", retry=not expired)
        return
    except Exception:
        settle(ctx, row, stamp, error="schedule_publish_failed")
        return
    if check_only:
        if receipt.get("projected_status") != "duplicate":
            settle(ctx, row, stamp, error="schedule_expired" if expired else "schedule_attempts_exhausted")
            return
        receipt = {**receipt, "status": "duplicate"}
    if not receipt["success"]:
        settle(ctx, row, stamp, error=receipt.get("error_code") or "schedule_publish_failed",
               retry=receipt.get("retryable", False), receipt=receipt)
        return
    settle(ctx, row, stamp, receipt=receipt)
    ctx.monitor.after_publish(receipt)
