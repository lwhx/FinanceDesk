"""Manual, preview-bound revisions of an existing formal report."""
import hashlib
import json
from datetime import date
from itertools import zip_longest

from pydantic import Field, StrictBool

from .crypto import ConfigCrypto, CryptoError
from .portfolio import LedgerError
from .quality_targets import Targets, template_targets
from .report_quality import assess
from .report_spaces import session_name, test_marker
from .schemas import DailyReport, ReportType, SECTION_NAMES


class RepairDraft(Targets):
    trade_date: date
    report_type: ReportType
    version: int = Field(strict=True, ge=1)
    report: DailyReport
    require_clean: StrictBool = False

    def thresholds(self):
        requested = super().thresholds()
        if not self.require_clean:
            return requested
        floor = template_targets(session_name(self.report_type))
        return Targets(**{k: max(getattr(requested, k), getattr(floor, k)) for k in Targets.model_fields})


class RepairConfirmation(RepairDraft):
    confirmation: str = Field(min_length=1, max_length=1024)


def _changed(before, after):
    # Python treats True and 1 as equal. The archived JSON distinguishes them.
    return json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True)


def _fields(before, after):
    # Only field names and one-based row numbers. Do not echo values or arbitrarily
    # large user-supplied keys. Stop at the top level within each record.
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    keys = sorted(before.keys() | after.keys())
    return [key[:80] for key in keys
            if key not in before or key not in after or _changed(before[key], after[key])][:20]


def _changes(previous, payload):
    """Only return module names, statuses and coordinates, never report contents."""
    changes = []
    for key in SECTION_NAMES:
        before, after = previous[key], payload[key]
        old, new = previous["data_quality"][key], payload["data_quality"][key]
        content_changed = _changed(before, after)
        if old == new and not content_changed:
            continue
        entry = {"section": key, "content_changed": content_changed, "quality_changed": old != new,
                 "before_status": old["status"], "after_status": new["status"]}
        if old != new:
            entry["quality_fields"] = _fields(old, new)
        if isinstance(after, dict):
            entry["fields"] = _fields(before, after)
        if isinstance(after, list):
            rows = [i for i, (a, b) in enumerate(zip_longest(before, after), 1) if _changed(a, b)]
            entry["row_fields"] = [
                {"row": i, "fields": _fields(before[i-1], after[i-1])}
                for i in rows[:20] if i <= min(len(before), len(after))
            ]
            entry.update(before_count=len(before), after_count=len(after),
                         changed_count=len(rows), changed_rows=rows[:20])
        changes.append(entry)
    return changes


class RepairCheck:
    """Bind the exact proposal and its server-side assessment to the same base."""
    def __init__(self, crypto: ConfigCrypto, body: RepairDraft):
        if test_marker(body.report.model_dump(mode="json")):
            raise LedgerError("repair_test_not_allowed", 422)
        if (body.trade_date != body.report.trade_date or body.version != body.report.base_version
                or session_name(body.report_type) != session_name(body.report.report_type)):
            raise LedgerError("repair_target_mismatch", 422)
        self.require_clean = body.require_clean
        self.crypto = crypto
        self.confirmation = body.confirmation if isinstance(body, RepairConfirmation) else None

    def check(self, previous, payload, quality, dry_run, *, conn, saved_at):
        # Called inside the archive transaction. A different draft, base, target or
        # changed quality result (e.g. a new conflicting quote) needs a new preview.
        prior = assess(previous, conn, saved_at=saved_at, strict=self.require_clean)
        baseline = {key: prior["statistics"][key] for key in quality["targets"]["rows"]}
        snapshot = json.dumps([previous, payload, quality, baseline, self.require_clean], sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(snapshot.encode()).hexdigest()
        if dry_run:
            return {"confirmation": self.crypto.encrypt("report-repair", fingerprint),
                    "previous_generated_at": previous["generated_at"], "generated_at": payload["generated_at"],
                    "previous_statistics": baseline,
                    "sources_changed": previous["data_sources"] != payload["data_sources"],
                    "changes": _changes(previous, payload)}
        try:
            valid = self.confirmation and self.crypto.decrypt("report-repair", self.confirmation) == fingerprint
        except CryptoError:
            valid = False
        if not valid:
            raise LedgerError("repair_preview_changed")
