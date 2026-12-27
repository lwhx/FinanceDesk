"""Prepare a narrow, read-only repair draft from a pinned formal report."""
import json
from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import Field, StrictBool, ValidationError
from sqlalchemy import select

from .source_match import compatible_set
from .portfolio import LedgerError
from .report_spaces import formal_reports, formal_versions, session_name, storage_key, test_marker
from .report_values import timely_sources, closing_sources
from .schemas import DailyReport, SH, StrictModel, ReportType


class EvidenceSelection(StrictModel):
    trade_date: date
    report_type: ReportType
    version: int = Field(strict=True, ge=1, le=2147483647)
    section: Literal["market_indices", "sector_rankings", "stock_daily", "dragon_tiger_list", "portfolio_snapshot"]
    rows: list[Annotated[int, Field(strict=True, ge=1, le=6000)]] = Field(min_length=1, max_length=500)
    source_ids: list[str] = Field(default_factory=list, max_length=100)
    row_sources: dict[str, Annotated[list[str], Field(min_length=1, max_length=100)]] = Field(
        default_factory=dict, max_length=500)
    reviewed: StrictBool


def prepare(conn, request):
    if not request.reviewed or len(set(request.rows)) != len(request.rows):
        raise LedgerError("evidence_review_required", 422)
    day, kind = request.trade_date.isoformat(), storage_key(request.report_type)
    r, v = formal_reports.c, formal_versions.c
    latest = conn.scalar(select(r.latest_version).where(r.trade_date == day, r.report_type == kind))
    if latest != request.version:
        raise LedgerError("base_version_mismatch")
    stored = conn.execute(select(v.payload, v.saved_at).where(
        v.trade_date == day, v.report_type == kind, v.version == latest)).one_or_none()
    if not stored:
        raise LedgerError("report_unreadable")
    try:
        data = json.loads(stored.payload)
        report = DailyReport.model_validate(data)
    except (TypeError, ValueError, RecursionError):
        raise LedgerError("report_unreadable") from None
    if test_marker(data) or report.trade_date != request.trade_date or storage_key(report.report_type) != kind:
        raise LedgerError("repair_target_mismatch")
    section = request.section
    meta = report.data_quality[section]
    if meta.status not in ("verified", "partial") or len(set(meta.source_ids)) != len(meta.source_ids):
        raise LedgerError("evidence_module_invalid", 422)
    ids = set(request.source_ids)
    eligible = {s.id for s in report.data_sources if s.status == "verified" and s.id in meta.source_ids}
    eligible &= timely_sources(data, day, saved_at=stored.saved_at, earliest=datetime.combine(request.trade_date, time.min, SH))
    if not ids <= eligible or len(ids) != len(request.source_ids):
        raise LedgerError("evidence_source_invalid", 422)
    if not request.row_sources.keys() <= {str(n) for n in request.rows}:
        raise LedgerError("evidence_row_invalid", 422)
    closing = closing_sources(data, day, saved_at=stored.saved_at)
    sources = {s["id"]: s for s in data["data_sources"]}
    changes = []
    for number in request.rows:
        chosen = request.row_sources.get(str(number), request.source_ids)
        ids = set(chosen)
        if not ids or len(ids) != len(chosen) or not ids <= eligible:
            raise LedgerError("evidence_source_invalid", 422)
        if number > len(data[section]):
            raise LedgerError("evidence_row_invalid", 422)
        row = data[section][number - 1]
        if not compatible_set(section, row, [sources[k] for k in ids], quote=row.get("close") is not None):
            raise LedgerError("evidence_incompatible", 422)
        if (section in ("stock_daily", "portfolio_snapshot") and row.get("close") is not None
                and row.get("price_basis") != "unadjusted"):
            raise LedgerError("evidence_basis_required", 422)
        if row.get("trade_date") not in (None, "", day) or row.get("source_ids") not in (None, [], chosen):
            raise LedgerError("evidence_conflict", 422)
        if (session_name(kind) == "post_market" and section in ("stock_daily", "portfolio_snapshot")
                and row.get("close") is not None and not ids <= closing):
            raise LedgerError("evidence_source_invalid", 422)
        values = dict(trade_date=day, source_ids=chosen, verification_status="verified")
        fields = [key for key, value in values.items() if row.get(key) != value]
        if fields:
            change = dict(row=number, fields=fields)
            if request.row_sources:
                change["source_ids"] = chosen
            changes.append(change)
            row.update(values)
    if not changes:
        raise LedgerError("repair_duplicate")
    data.update(generated_at=datetime.now(SH).isoformat(), base_version=latest)
    try:
        DailyReport.model_validate(data)
    except ValidationError:
        raise LedgerError("evidence_row_invalid", 422) from None
    # Keep JSON integers exact, even if the browser cannot represent them.
    return {"raw": json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
            "changes": changes}
