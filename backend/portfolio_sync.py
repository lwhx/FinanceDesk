"""Versioned holdings for MCP and Web. Never manufacture trades or edit a report."""
import hashlib
import hmac
import json
import time
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import Field, StrictBool, field_validator, model_validator
from sqlalchemy import insert, select

from .db import calendar, portfolio_syncs as snapshots
from .portfolio import (PRICE, LedgerError, active_rows, archive_quantities, exact_report_record,
                        cost_price, replay)
from .schemas import SH, StrictModel

PREVIEW_TTL = 600


class Holding(StrictModel):
    market: Literal["SH", "SZ", "BJ"]
    code: str = Field(pattern=r"^[0-9]{6}$")
    name: str = Field(default="", max_length=150)
    asset_type: Literal["stock", "etf"] = "stock"
    industry: str = Field(default="", max_length=60)
    quantity: int = Field(strict=True, gt=0, le=1_000_000_000_000)
    average_cost_cny: str | None = Field(default=None, max_length=24,
                                         description="Exact CNY decimal string, up to 4 decimals. Omit if unknown.")

    @field_validator("average_cost_cny")
    @classmethod
    def price(cls, value):
        if value is None:
            return None
        cost = cost_price(value, Decimal("1001000000"))
        if cost is None:
            raise ValueError("invalid_cost")
        return format(cost.quantize(PRICE), "f")


class PortfolioQuery(StrictModel):
    as_of: date | None = None
    source: Literal["auto", "ledger", "synced", "report"] = "auto"
    version: int | None = Field(default=None, strict=True, ge=1, le=2147483647, description="Only for source=synced")


class SyncInput(StrictModel):
    as_of: date
    source: Literal["provided", "ledger", "report"] = "provided"
    positions: list[Holding] | None = Field(default=None, max_length=1000,
        description="Complete replacement, not a delta. Only supply with source=provided.")
    allow_empty: StrictBool = False
    dry_run: StrictBool = True
    confirmation: str | None = Field(default=None, pattern=r"^[0-9]{1,12}[.][0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_source(self):
        if (self.source == "provided") != (self.positions is not None):
            raise ValueError("provide_full_snapshot_or_use_source")
        if self.positions and len({(p.market, p.code) for p in self.positions}) != len(self.positions):
            raise ValueError("duplicate_symbol")
        return self


def checked_day(value):
    today = datetime.now(SH).date()
    if value and value > today:
        raise LedgerError("future_date", 422)
    return (value or today).isoformat()


def from_ledger(conn, day):
    positions = replay(active_rows(conn, through=day))
    if not positions:
        return None
    return [dict(market=p.market, code=p.code, name=p.name, quantity=p.quantity,
                 asset_type=p.asset_type, industry=p.industry,
                 average_cost_cny=format((p.cost / p.quantity).quantize(PRICE, rounding=ROUND_HALF_UP), "f"))
            for _, p in sorted(positions.items()) if p.quantity]


def from_report(conn, day):
    payload, version, saved_at = exact_report_record(conn, day)
    opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == day))
    quantities = archive_quantities(payload, saved_at=saved_at) if opened == 1 else None
    if quantities is None:
        raise LedgerError("verified_snapshot_required")
    rows = []
    for row in payload["portfolio_snapshot"]:
        qty = quantities[row["market"], row["code"]]
        if not qty:
            continue
        price = row.get("average_cost_cny")
        name = row.get("name", "")
        try:
            holding = Holding(market=row["market"], code=row["code"], quantity=qty,
                              asset_type=row.get("asset_type","stock"), industry=row.get("industry",""),
                              name=name if name is not None else "",
                              average_cost_cny=str(price) if price is not None else None)
        except ValueError:
            raise LedgerError("invalid_report_holding") from None
        rows.append(holding.model_dump())
    return sorted(rows, key=symbol), version


def symbol(row):
    return row["market"] + row["code"]


def latest(conn, day=None, version=None):
    query = select(snapshots)
    if day is not None:
        query = query.where(snapshots.c.as_of <= day)
    if version is not None:
        query = query.where(snapshots.c.version == version)
    return conn.execute(query.order_by(snapshots.c.version.desc()).limit(1)).mappings().first()


def saved_positions(row):
    # Existing snapshots predate asset labels. Normalize in memory without editing history.
    return [{"asset_type": "stock", "industry": "", **p} for p in json.loads(row["positions"])]


def summary(row):
    return {key: row[key] for key in ("version", "as_of", "saved_at", "source", "report_version")}


def read_portfolio(conn, query):
    day = checked_day(query.as_of)
    source = query.source
    if query.version and source != "synced":
        raise LedgerError("version_requires_synced", 422)
    saved = latest(conn, day, query.version)
    ledger = from_ledger(conn, day)
    synced = saved_positions(saved) if saved else None
    if source == "auto":
        source = "ledger" if ledger is not None else "synced"
    selected_day, report_version = day, None
    if source == "report":
        rows, report_version = from_report(conn, day)
    elif source == "ledger":
        rows = ledger
    else:
        rows = synced
        selected_day = saved["as_of"] if saved else None
    comparison = "unavailable"
    if ledger is not None and synced is not None:
        comparison = "matched" if {symbol(p): p["quantity"] for p in ledger} == {
            symbol(p): p["quantity"] for p in synced} else "different"
    return {"status": "available" if rows is not None else "unavailable",
            "source": source, "requested_date": day, "as_of": selected_day,
            "positions": rows, "report_version": report_version, "ledger_initialized": ledger is not None,
            "sync": summary(saved) if saved else None, "quantity_comparison": comparison}


def reconcile(conn, day, version=None):
    """Compare only known quantities from the same reporting day, never assume an absent book is flat."""
    ledger = from_ledger(conn, day)
    snapshot = latest(conn, day)
    current = snapshot and snapshot["as_of"] == day
    payload, report_version, saved_at = exact_report_record(conn, day, version)
    opened = conn.scalar(select(calendar.c.is_open).where(calendar.c.trade_date == day))
    report = archive_quantities(payload, saved_at=saved_at) if opened == 1 and payload else None

    def quantities(rows):
        return {symbol(p): p["quantity"] for p in rows if p["quantity"]} if rows is not None else None

    books = {"ledger": quantities(ledger),
             "synced": quantities(saved_positions(snapshot)) if current else None,
             "report": {m+c: n for (m, c), n in report.items() if n} if report is not None else None}
    symbols = sorted(set().union(*(book or {} for book in books.values())))
    rows = []
    for key in symbols:
        values = {k: b.get(key, 0) if b is not None else None for k, b in books.items()}
        known = [n for n in values.values() if n is not None]
        rows.append(dict(symbol=key, **values, state="different" if len(set(known)) > 1
                         else "matched" if len(known) > 1 else "unknown"))
    return dict(day=day, version=report_version, snapshot=summary(snapshot) if snapshot else None,
                available={k: b is not None for k, b in books.items()}, rows=rows,
                report_state="absent" if not payload else "calendar" if opened != 1
                else "unverified" if report is None else "available")


def changes(previous, proposed):
    old = {symbol(p): p for p in previous}
    new = {symbol(p): p for p in proposed}
    return [{"symbol": k, "before": old.get(k), "after": new.get(k),
             "change": "added" if k not in old else "removed" if k not in new else "changed"}
            for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]


def confirmation(key, expires, *fields):
    data = json.dumps(["portfolio-sync", expires, *fields], sort_keys=True, ensure_ascii=False)
    return f"{expires}." + hmac.new(key.encode(), data.encode(), hashlib.sha256).hexdigest()


def synchronize(ctx, actor, body):
    day = checked_day(body.as_of)
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if body.dry_run else "BEGIN IMMEDIATE")
        saved = latest(conn)
        if saved and day < saved["as_of"]:
            raise LedgerError("older_than_latest_sync")
        last = saved["version"] if saved else 0
        previous = saved_positions(saved) if saved else []
        version = None
        if body.source == "ledger":
            rows = from_ledger(conn, day)
            if rows is None:
                raise LedgerError("ledger_unavailable")
        elif body.source == "report":
            rows, version = from_report(conn, day)
        else:
            rows = sorted([p.model_dump() for p in body.positions], key=symbol)
        if not rows and not body.allow_empty:
            raise LedgerError("explicit_empty_confirmation_required", 422)
        if len(rows) > 1000:
            raise LedgerError("too_many_positions", 422)

        now = int(time.time())
        if not body.dry_run and not body.confirmation:
            raise LedgerError("preview_required")
        expires = now + PREVIEW_TTL if body.dry_run else int(body.confirmation.split(".")[0])
        proof = confirmation(ctx.internal_token, expires, actor, day, body.source, version,
                             body.allow_empty, last, rows)
        result = dict(as_of=day, source=body.source, report_version=version, version=last,
                      position_count=len(rows), dry_run=body.dry_run)
        identical = bool(saved and saved["as_of"] == day and rows == previous)
        if body.dry_run:
            return dict(result, status="preview", changes=changes(previous, rows), identical=identical,
                        confirmation=proof, expires_at=expires)
        digest = hashlib.sha256(body.confirmation.encode()).hexdigest()
        if (identical and saved["confirmation"] == digest and saved["actor"] == actor
                and saved["source"] == body.source and saved["report_version"] == version):
            return dict(result, status="duplicate")
        if expires <= now or not hmac.compare_digest(body.confirmation, proof):
            raise LedgerError("preview_expired_or_changed")
        if identical:
            return dict(result, status="duplicate")
        result["version"] = conn.execute(insert(snapshots).values(
            as_of=day, saved_at=datetime.now(SH).isoformat(), source=body.source, actor=actor,
            report_version=version, positions=json.dumps(rows, ensure_ascii=False),
            confirmation=digest)).inserted_primary_key[0]
        return dict(result, status="saved")
