from datetime import date, datetime
import math
from typing import Annotated, Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, model_validator

SH = ZoneInfo("Asia/Shanghai")
SECTION_NAMES = (
    "market_summary", "market_indices", "market_funds", "sector_rankings",
    "market_sentiment", "portfolio_snapshot", "tomorrow_watchlist",
    "announcements", "dragon_tiger_list", "news", "market_events",
    "stock_daily", "stock_research", "risk_alerts", "ai_analysis",
)
STOCK_SECTIONS = ("portfolio_snapshot", "announcements", "dragon_tiger_list",
                  "stock_daily", "stock_research")
ReportType = Literal["daily_market", "pre_market", "intraday", "post_market"]
Status = Literal["verified", "partial", "pending", "unverified", "failed", "not_applicable"]
Record = dict[str, JsonValue]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    provider: str = Field(min_length=1, max_length=150)
    tool: str = Field(min_length=1, max_length=150)
    data_date: date
    acquired_at: datetime
    status: Status
    symbols: list[Annotated[str, Field(pattern=r"^(SH|SZ|BJ)[0-9]{6}$")]] | None = Field(
        default=None, min_length=1, max_length=500, exclude_if=lambda v: v is None)
    security_type: Literal["stock", "fund", "index"] | None = Field(default=None, exclude_if=lambda v: v is None)
    price_basis: Literal["unadjusted", "adjusted", "nav"] | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def aware(self):
        if self.acquired_at.utcoffset() is None:
            raise ValueError("acquired_at requires timezone offset")
        return self


class Quality(StrictModel):
    status: Status
    source_ids: list[str] = Field(default_factory=list, max_length=100)
    note: str = Field(default="", max_length=2000)


class DailyReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    report_type: ReportType = Field(default="daily_market", description=(
        "Beijing time: pre_market 09:00, intraday 10:00, post_market 20:30. "
        "Legacy daily_market shares the post_market archive."))
    trade_date: date
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    generated_at: datetime
    base_version: int | None = Field(default=None, ge=1)
    is_test: StrictBool | None = Field(default=None, exclude_if=lambda v: v is None)
    market_summary: Record
    market_indices: list[Record] = Field(max_length=100)
    market_funds: Record
    sector_rankings: list[Record] = Field(max_length=300)
    market_sentiment: Record
    portfolio_snapshot: list[Record] = Field(max_length=1000)
    tomorrow_watchlist: list[Record] = Field(max_length=500)
    announcements: list[Record] = Field(max_length=2000)
    dragon_tiger_list: list[Record] = Field(max_length=2000)
    news: list[Record] = Field(max_length=2000)
    market_events: list[Record] = Field(max_length=500)
    stock_daily: list[Record] = Field(max_length=6000)
    stock_research: list[Record] = Field(max_length=1000)
    risk_alerts: list[Record] = Field(max_length=500)
    ai_analysis: Record
    data_sources: list[Source] = Field(max_length=500)
    data_quality: dict[str, Quality]

    @model_validator(mode="after")
    def validate_contract(self):
        if "is_test" in self.market_summary:
            marker = self.market_summary["is_test"]
            if type(marker) is not bool or (self.is_test is not None and self.is_test != marker):
                raise ValueError("is_test must be a consistent boolean")
        if self.generated_at.utcoffset() is None:
            raise ValueError("generated_at requires timezone offset")
        if self.generated_at.astimezone(SH).date() < self.trade_date:
            raise ValueError("generated_at precedes trade_date")
        if self.trade_date > datetime.now(SH).date():
            raise ValueError("future trade_date")
        if set(self.data_quality) != set(SECTION_NAMES):
            raise ValueError("data_quality must cover every section")
        sources = {s.id: s for s in self.data_sources}
        if len(sources) != len(self.data_sources):
            raise ValueError("duplicate source id")
        for name, quality in self.data_quality.items():
            # JsonValue permits arbitrary nested financial records. Reject non-finite
            # values before hashing, indexing or calculating any aggregate.
            pending = [getattr(self, name)]
            while pending:
                value = pending.pop()
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError("non-finite report number")
                if isinstance(value, dict):
                    pending.extend(value.values())
                elif isinstance(value, list):
                    pending.extend(value)
            if any(i not in sources for i in quality.source_ids):
                raise ValueError("unknown source id")
            if quality.status == "verified":
                if not quality.source_ids or any(
                    sources[i].status != "verified" for i in quality.source_ids
                ):
                    raise ValueError("verified section requires verified sources")
                if name in ("market_indices", "market_funds", "market_sentiment",
                            "sector_rankings", "stock_daily", "portfolio_snapshot"):
                    if any(sources[i].data_date != self.trade_date for i in quality.source_ids):
                        raise ValueError("verified daily data has wrong date")
            if quality.status in ("pending", "failed", "not_applicable") and getattr(self, name):
                raise ValueError("unavailable sections must not contain values")
        for section in STOCK_SECTIONS:
            for row in getattr(self, section):
                if not valid_symbol(row):
                    raise ValueError(f"{section} requires market and six-digit string code")
        for row in self.tomorrow_watchlist:
            if row.get("type") not in ("stock", "sector", "event"):
                raise ValueError("observation type must be stock, sector or event")
            if row["type"] == "stock" and not valid_symbol(row):
                raise ValueError("stock observation requires market and code")
        return self


def valid_symbol(row):
    code = row.get("code")
    return (row.get("market") in ("SH", "SZ", "BJ")
            and isinstance(code, str) and len(code) == 6
            and code.isascii() and code.isdigit())
