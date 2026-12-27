"""Calendar and raw daily-bar ingestion. Never fetch data or rewrite reports."""
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool, field_validator, model_validator
from sqlalchemy import and_, bindparam, insert, select, tuple_, update

from .market_revision import mark_market_changed
from .db import calendar, calendar_sources, market_tasks, market_daily as daily
from .portfolio import LedgerError, PRICE_FIELDS, candle_problem, positive_decimal, report_quotes
from .report_spaces import live_reports as reports, live_versions as versions
from .report_values import VOLUME_FACTORS, closing_time
from .schemas import SH, StrictModel
from .calendar_evidence import named
from .source_match import matches
from .price_review import BAR_FIELDS, provenance, review_supplement


class CalendarRange(StrictModel):
    start_date: date
    end_date: date
    coverage: Literal["complete"]
    open_dates: list[date] = Field(min_length=1, max_length=732)

    @model_validator(mode="after")
    def bounded(self):
        if (not 0 <= (self.end_date - self.start_date).days <= 731 or self.start_date.year < 1990
                or self.end_date.year > 2100 or len(set(self.open_dates)) != len(self.open_dates)
                or not all(self.start_date <= day <= self.end_date for day in self.open_dates)):
            raise ValueError("invalid_calendar_range")
        return self

    def expand(self):
        opened = set(self.open_dates)
        days = (self.start_date + timedelta(days=i) for i in range((self.end_date - self.start_date).days + 1))
        return {day.isoformat(): int(day in opened) for day in days}


class Symbol(StrictModel):
    market: Literal["SH", "SZ", "BJ"]
    code: str = Field(pattern=r"^[0-9]{6}$")


class Quote(Symbol):
    trade_date: date
    price_basis: Literal["unadjusted"]
    close: str
    open: str | None = None
    high: str | None = None
    low: str | None = None
    volume: int | None = Field(None, strict=True, ge=0, le=10**15, description="Shares or fund units, not lots")

    @field_validator("open", "high", "low", "close")
    @classmethod
    def normalized(cls, value):
        if value is None:
            return None
        price = positive_decimal(value, Decimal("1000000"), 4)
        if price is None:
            raise ValueError("invalid_price")
        return format(price, ".4f")

    @model_validator(mode="after")
    def candle(self):
        if candle_problem(self.model_dump()):
            raise ValueError("invalid_ohlc")
        return self


class MarketBatch(StrictModel):
    provider: str = Field(min_length=1, max_length=120)
    tool: str = Field(min_length=1, max_length=120)
    acquired_at: datetime
    status: Literal["verified"]
    calendar: CalendarRange | None = None
    prices: list[Quote] = Field(default_factory=list, max_length=2000)
    dry_run: StrictBool = True
    confirmation: str | None = Field(None, pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode="after")
    def verified(self):
        if self.calendar and not (named(self.provider) and named(self.tool)):
            raise ValueError("invalid_calendar_evidence")
        if (not self.provider.strip() or not self.tool.strip() or self.acquired_at.utcoffset() is None
                or self.acquired_at > datetime.now(SH) or not (self.prices or self.calendar)):
            raise ValueError("missing_verified_data")
        if len({(p.market, p.code, p.trade_date) for p in self.prices}) != len(self.prices):
            raise ValueError("duplicate_price")
        if any(not matches("stock_daily", {"market": p.market, "code": p.code},
                           {"tool": self.tool}) for p in self.prices):
            raise ValueError("incompatible_price_source")
        if any(closing_time(p.trade_date) > self.acquired_at for p in self.prices):
            raise ValueError("incomplete_session")
        return self


class History(Symbol):
    start_date: date | None = None
    end_date: date | None = None
    limit: int = Field(120, strict=True, ge=1, le=500)
    offset: int = Field(0, strict=True, ge=0, le=1_000_000)


def existing_quotes(conn, quotes):
    # Three bindings per key. Stay below SQLite's legacy 999-variable limit.
    keys = [(q.market, q.code, q.trade_date.isoformat()) for q in quotes]
    identity = tuple_(daily.c.market, daily.c.code, daily.c.trade_date)
    rows = {}
    for offset in range(0, len(keys), 300):
        stmt = select(daily).where(identity.in_(keys[offset:offset + 300]))
        for row in conn.execute(stmt).mappings():
            rows[row["market"], row["code"], row["trade_date"]] = row
    return rows


def _field_sources(values, meta):
    source = {k: meta[k] for k in ("provider", "tool", "acquired_at")}
    return {k: source for k in BAR_FIELDS if values.get(k) is not None}


def _reports(conn, dates, symbol=None):
    """Read only the latest formal post-market versions, including on mixed test days."""
    from .db import stock_refs
    v, r, ref = versions.c, reports.c, stock_refs.c
    stmt = select(v.trade_date, v.version, v.payload, v.saved_at).join_from(versions, reports, and_(
        v.report_type == r.report_type, v.trade_date == r.trade_date, v.version == r.latest_version))
    if symbol:
        stmt = stmt.where(select(ref.code).where(
            ref.market == symbol.market, ref.code == symbol.code, ref.trade_date == v.trade_date,
            ref.report_type == v.report_type, ref.version == v.version,
            ref.section.in_(("stock_daily", "portfolio_snapshot"))).exists())
    for i in range(0, len(dates), 900):
        for day, version, raw, saved_at in conn.execute(stmt.where(v.trade_date.in_(dates[i:i+900]))):
            yield day, version, json.loads(raw), saved_at


def _archive_prices(conn, quotes):
    """Limit the preview to requested symbols. No per-quote database queries."""
    keys = {(q.market, q.code, q.trade_date.isoformat()) for q in quotes}
    prices = {}
    for day, version, payload, saved_at in _reports(conn, sorted({key[2] for key in keys})):
        for _, _, symbol, values in report_quotes(payload, day, saved_at=saved_at):
            key = (*symbol, day)
            if key in keys:
                prices.setdefault(key, []).append((version, values))
    return prices


def _price_conflicts(values, archived, existing):
    conflicts = []
    for source, rows in (("report", [bar for _, bar in archived]),
                         ("supplement", [existing] if existing else [])):
        fields = [k for k in BAR_FIELDS if values[k] is not None and
                  any(r.get(k) is not None and r[k] != values[k] for r in rows)]
        if fields:
            conflicts.append({k: values[k] for k in ("trade_date", "market", "code")} |
                             {"source": source, "fields": fields})
    return conflicts


def ingest(engine, batch, actor, *, task_id=None):
    days = batch.calendar.expand() if batch.calendar else {}
    meta = dict(provider=batch.provider.strip(), tool=batch.tool.strip(),
                acquired_at=batch.acquired_at.isoformat(), actor=actor)
    conflicts, additions, bars, upgrades = [], [], [], []
    price_conflicts, blocked = [], 0
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN" if batch.dry_run else "BEGIN IMMEDIATE")
        if task_id is not None:
            # Check the task in the same transaction as confirmation and insertion.
            scope = conn.scalar(select(market_tasks.c.scope).where(
                market_tasks.c.id == task_id, market_tasks.c.archived == 0))
            if not scope:
                raise LedgerError("inactive_task", 409)
            task = json.loads(scope)
            allowed = {(s["market"], s["code"]) for s in task["symbols"]}
            if days or any((p.market, p.code) not in allowed or
                           not task["start_date"] <= p.trade_date.isoformat() <= task["end_date"]
                           for p in batch.prices):
                raise LedgerError("outside_task", 422)
        dates = set(days) | {p.trade_date.isoformat() for p in batch.prices}
        known = dict(conn.execute(select(calendar).where(
            calendar.c.trade_date.between(min(dates), max(dates)))).all())
        for ds, opened in days.items():
            if ds not in known:
                additions.append(dict(trade_date=ds, is_open=opened))
                known[ds] = opened
            elif known[ds] != opened:
                # Explicit manual decisions always win. Never replace an existing session.
                conflicts.append(ds)
        existing = existing_quotes(conn, batch.prices)
        archived = _archive_prices(conn, batch.prices)
        for quote in batch.prices:
            ds = quote.trade_date.isoformat()
            if known.get(ds) != 1:
                raise LedgerError("market_closed" if ds in known else "calendar_missing")
            values = quote.model_dump(mode="json", exclude={"price_basis"})
            key = (quote.market, quote.code, ds)
            row = existing.get(key)
            mismatches = _price_conflicts(values, archived.get(key, []), row)
            if mismatches:
                price_conflicts.extend(mismatches)
                blocked += 1
                continue
            if not row:
                bars.append({**values, **meta, "field_sources": json.dumps(_field_sources(values, meta))})
                continue
            missing = {k: values[k] for k in BAR_FIELDS if values[k] is not None and row[k] is None}
            if missing:
                sources = {**provenance(row), **_field_sources(missing, meta)}
                # Supply a uniform shape so all enrichments share one executemany.
                upgrades.append({"k_market": key[0], "k_code": key[1], "k_date": ds,
                    "field_sources": json.dumps(sources),
                    **{k: missing.get(k, row[k]) for k in ("open", "high", "low", "volume")}})
        if blocked and not batch.dry_run:
            raise LedgerError("price_conflict")
        # Confirm the exact preview under the same lock that protects the write.
        # Clients predating preview confirmations retain idempotent direct sync.
        plan = [batch.model_dump(mode="json", exclude={"dry_run", "confirmation"}),
                additions, conflicts, bars, upgrades,
                sorted((key, rows[0][0]) for key, rows in archived.items())]
        if task_id is not None:
            plan.append(task_id)
        confirmation = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if not batch.dry_run:
            if batch.confirmation is not None and confirmation != batch.confirmation:
                raise LedgerError("market_preview_changed", 409)
            if additions:
                conn.execute(insert(calendar), additions)
                conn.execute(insert(calendar_sources), [dict(trade_date=d["trade_date"], **meta) for d in additions])
            if bars:
                conn.execute(insert(daily), bars)
            if upgrades:
                stmt = update(daily).where(daily.c.market == bindparam("k_market"),
                    daily.c.code == bindparam("k_code"), daily.c.trade_date == bindparam("k_date"))
                conn.execute(stmt, upgrades)
            if additions or bars or upgrades:
                mark_market_changed(conn)
    changed = additions or bars or upgrades
    preview = {"confirmation": confirmation} if batch.dry_run and not blocked else {}
    return {**preview, "status": "preview" if batch.dry_run else "saved" if changed else "duplicate",
            "calendar_added": len(additions), "calendar_conflicts": conflicts,
            "price_conflict_count": len(price_conflicts), "price_conflicts": price_conflicts[:50],
            "prices_added": len(bars), "prices_enriched": len(upgrades),
            "prices_unchanged": len(batch.prices) - len(bars) - len(upgrades) - blocked}


def history(conn, q):
    if q.start_date and q.end_date and q.start_date > q.end_date:
        raise LedgerError("invalid_range", 422)
    c = daily.c
    stmt = select(*(col for col in c if col.name != "actor")).join_from(daily, calendar,
        calendar.c.trade_date == c.trade_date).where(
            c.market == q.market, c.code == q.code, calendar.c.is_open == 1)
    if q.start_date:
        stmt = stmt.where(c.trade_date >= q.start_date.isoformat())
    if q.end_date:
        stmt = stmt.where(c.trade_date <= q.end_date.isoformat())
    rows = conn.execute(stmt.order_by(c.trade_date.desc()).offset(q.offset).limit(q.limit+1)).mappings().all()
    items = []
    for row in reversed(rows[:q.limit]):
        values, sources, rejected = review_supplement(row)
        item = {**row, **values, "field_sources": sources}
        if rejected:
            item["excluded_supplement"] = rejected
        items.append(item)
    return {"items": items,
            "price_basis": "unadjusted",
            "has_more": len(rows) > q.limit, "offset": q.offset, "limit": q.limit}


def gaps(query, observation_result):
    """Return just the next blocking dates and due quotes on this page."""
    missing, conflicts, unknown = set(), set(), set()

    def collect(item, day, status):
        key = (day, item["market"], item["code"])
        if status in ("price_missing", "target_price_missing"):
            missing.add(key)
        elif status in ("price_conflict", "target_price_conflict"):
            conflicts.add(key)

    for item in observation_result["items"]:
        if not item["code"]:
            continue
        condition = item.get("condition_check")
        if condition:
            gap = condition.get("missing_date")
            if gap and condition["status"] in ("calendar_missing", "triggered"):
                unknown.add(gap)
            elif gap:
                collect(item, gap, condition["status"])
            results = condition.get("results", {})
        else:
            if item["missing_calendar_date"]:
                unknown.add(item["missing_calendar_date"])
            collect(item, item["origin_date"], item["base_price_status"])
            results = item["results"]
        for outcome in results.values():
            collect(item, outcome["target_date"], outcome["status"])

    def quotes(values):
        return [dict(trade_date=d, market=m, code=c) for d, m, c in sorted(values)]

    return {"unknown_dates": sorted(unknown), "missing_quotes": quotes(missing),
            "conflicting_quotes": quotes(conflicts), "has_more": observation_result["has_more"],
            "offset": query.offset, "limit": query.limit}


def _report_sources(report, section, index, version, sources, values, *, volume_field=None):
    row = report[section][index]
    ids = row.get("source_ids") or report["data_quality"][section]["source_ids"]
    source = dict(section=section, version=version, source_ids=ids, row_index=index)
    fields = ("provider", "tool", "acquired_at")
    if len(ids) == 1:
        source.update({k: sources[ids[0]].get(k) for k in fields})
    else:
        source["contributors"] = [{k: sources[ref].get(k) for k in ("id", *fields)} for ref in ids]
    result = {k: source for k in values}
    if "volume" in values:
        field = volume_field or ("volume" if row.get("volume") is not None else "volume_shares")
        unit = row.get(field + "_unit", "shares")
        result["volume"] = dict(source, original_unit=unit, multiplier=VOLUME_FACTORS[unit], original_field=field)
    return result


def chart(conn, symbol, limit, end, *, start='1990-01-01', include_portfolio=True):
    """Select exact daily closes without inventing intraday extremes or filling missing sessions."""
    dates = list(conn.scalars(select(calendar.c.trade_date).where(
        calendar.c.is_open == 1, calendar.c.trade_date.between(start, end)).order_by(calendar.c.trade_date.desc()).limit(limit)))
    if not dates:
        return {"items": [], "conflicts": [], "volume_conflicts": [],
                "price_basis": "unadjusted", "latest_excluded": None}
    candidates = {d: [] for d in dates}
    stmt = select(daily).where(daily.c.market == symbol.market, daily.c.code == symbol.code,
                               daily.c.trade_date.in_(dates))
    exclusions = {}
    for row in conn.execute(stmt).mappings():
        values, sources, rejected = review_supplement(row)
        if rejected:
            exclusions[row["trade_date"]] = rejected
        if values["close"] is not None:
            candidates[row["trade_date"]].append(dict(source="supplement", field_sources=sources, **values))
    diagnostics = {}
    conflicting_units = {}
    for day, version, report, saved_at in _reports(conn, dates, symbol):
        reasons = set()
        by_section = {}
        diagnostics[day] = (version, reasons, by_section)

        def explain(section, index, reason, field=None):
            reasons.add(reason)
            by_section.setdefault(section, set()).add(reason)
            if reason == "volume_conflict":
                # report_volume has already validated both numeric observations.
                # Preserve the original field/unit, compare in shares.
                row = report[section][index]
                for key in ("volume", "volume_shares"):
                    meta = _report_sources(report, section, index, version, sources,
                                           {"volume": row[key]}, volume_field=key)["volume"]
                    amount = int(Decimal(str(row[key])) * meta["multiplier"])
                    conflicting_units.setdefault(day, []).append(dict(field="volume", value=amount, source=meta))

        # Filter before collecting issues to prevent private holdings and other
        # symbols from affecting even the existence of an exclusion notice.
        sources = {s["id"]: s for s in report.get("data_sources", [])}
        for section, index, _, values in report_quotes(
                report, day, explain, saved_at=saved_at, include_portfolio=include_portfolio,
                symbol=(symbol.market, symbol.code)):
            candidates[day].append(dict(source="report", version=version,
                field_sources=_report_sources(report, section, index, version, sources, values),
                **{k: values.get(k) for k in BAR_FIELDS}))
    conflicts, volume_conflicts, result = [], [], []
    latest_excluded = None
    for ds in reversed(dates):
        bars = candidates[ds]
        version, reasons, by_section = diagnostics.get(ds, (None, set(), {}))
        volumes = [b for b in bars if b["volume"] is not None]
        disputed = "volume_conflict" in reasons or len({b["volume"] for b in volumes}) > 1
        if disputed:
            volume_conflicts.append(ds)
        prices = [k for k in PRICE_FIELDS if len({b[k] for b in bars if b[k] is not None}) > 1]
        if prices:
            conflicts.append(ds)
        # Capture only conflicting, authorized field values, before removing them
        # from a candle. Never include a full report row (quantity, cost, etc.).
        details = conflicting_units.get(ds, [])
        for field in prices + (["volume"] if disputed else []):
            for bar in bars:
                if bar[field] is not None:
                    details.append(dict(field=field, value=bar[field], source=bar["field_sources"][field]))
        if "close" in prices:
            reasons = {"price_conflict"}
            bars = []
        best = max(bars, key=lambda b: b["open"] is not None, default=None)
        if best:
            latest_excluded = None
            if prices:
                # Retain a unanimous close without constructing a candle from
                # incompatible OHLC observations or attributing discarded fields.
                for field in PRICE_FIELDS[:3]:
                    best[field] = None
                    best["field_sources"].pop(field, None)
        elif reasons:
            latest_excluded = {"trade_date": ds, "version": version, "reasons": sorted(reasons)}
            # Keep the legacy union for existing clients. Only expose section
            # attribution when portfolio data was authorized and considered.
            if include_portfolio and by_section and "price_conflict" not in reasons:
                latest_excluded["by_section"] = {key: sorted(group) for key, group in by_section.items()}
            if prices:
                latest_excluded["conflict_fields"] = prices
        item = {"trade_date": ds, "bar": best}
        if details:
            item["conflict_evidence"] = details
        if ds in exclusions:
            item["excluded_supplement"] = exclusions[ds]
        if prices or disputed:
            item["conflict_fields"] = prices + (["volume"] if disputed else [])
        # A disagreement on volume alone never invalidates a verified OHLC bar.
        if len(volumes) > 1:
            item["volume_sources"] = [b["field_sources"]["volume"] for b in volumes]
        if best and disputed:
            best["volume"] = None
            best["field_sources"].pop("volume", None)
        elif best and best["volume"] is None and volumes:
            best["volume"] = volumes[0]["volume"]
            best["field_sources"]["volume"] = volumes[0]["field_sources"]["volume"]
        result.append(item)
    return {"items": result, "conflicts": conflicts, "volume_conflicts": volume_conflicts,
            "price_basis": "unadjusted", "latest_excluded": latest_excluded}


def coverage_gaps(conn, symbol, start, end, now, *, include_portfolio=True):
    """Read calendar and candles in one snapshot. Never infer market holidays."""
    if start.year < 1990 or end > now.date() or not 0 <= (end - start).days < 366:
        raise LedgerError("invalid_range", 422)
    known = dict(conn.execute(select(calendar).where(
        calendar.c.trade_date.between(start.isoformat(), end.isoformat()))).all())
    result = chart(conn, symbol, 366, end.isoformat(), start=start.isoformat(),
                   include_portfolio=include_portfolio)
    bars = {item["trade_date"]: item["bar"] for item in result["items"]}
    conflicts = set(result["conflicts"])
    volume_conflicts = set(result["volume_conflicts"])
    gaps = []
    sessions = complete = 0
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        key = day.isoformat()
        if key not in known:
            gaps.append({"trade_date": key, "reason": "calendar_missing"})
            continue
        if not known[key] or (day == now.date() and now.time() < time(15)):
            continue
        sessions += 1
        if key in volume_conflicts:
            gaps.append({"trade_date": key, "reason": "volume_conflict"})
        if key in conflicts:
            reason = "price_conflict"
        elif not bars.get(key):
            reason = "close_missing"
        elif bars[key]["open"] is None:
            reason = "ohlc_missing"
        else:
            complete += 1
            continue
        gaps.append({"trade_date": key, "reason": reason})
    fields = {item["trade_date"]: item["conflict_fields"] for item in result["items"]
              if item.get("conflict_fields") and (item["trade_date"] < now.date().isoformat() or now.time() >= time(15))}
    return {**symbol.model_dump(), "start_date": start.isoformat(), "end_date": end.isoformat(),
            "sessions": sessions, "complete": complete, "items": gaps,
            **({"conflict_fields": fields} if fields else {})}
