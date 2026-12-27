"""Purpose and declared coverage checks. A matching tool is never proof of a value."""
import re

FUND = re.compile(r"^(SH5|SZ1[568])")
SHARE = re.compile(r"^(SH[69]|SZ[023]|BJ[489])")
# Mirror the candidate rules in repairTools.ts. Prefer purpose over instrument names.
OTHER = re.compile(
    r"special_data|backtest|constituents?|catalog|valuations?|managers?|profile|ipo_|"
    r"diagnostics|tickers?|quota_|offerings?|fund_(?:portfolio|holders|indicators|performance|companies)|"
    r"龙虎榜|持有人|基金经理|成分股|涨停池|估值|研判|交易日历|"
    r"news|announc|disclos|notices?|bulletin|filings?|calendar|research|reports?|"
    r"financial|fundamental|balance_sheet|income_statement|cash_flow|earnings|dividend|"
    r"headlines?|flash|opinion|sentiment|corporate_action|fund_flow|money_flow|"
    r"新闻|资讯|公告|披露|快讯|日历|财务|财报|研报|业绩|分红|资金流|舆情")
NAV = re.compile(r"(^|[^a-z])nav([^a-z]|$)|net_asset_value|净值")
POSITION = re.compile(r"portfolio|holdings?|positions?|ledger|持仓|账本")
INDEX = re.compile(r"index|indices|指数")
SECTOR = re.compile(r"sectors?|industr(y|ies)|boards?|concept|板块|行业|概念")
FUND_TOOL = re.compile(r"fund|基金|etf")
STOCK_TOOL = re.compile(r"a_share|stock|equity|股票|个股")
PRICE = re.compile(r"prices?|quote|market_snapshot|kline|ohlc|行情|收盘")
SECTIONS = ("stock_daily", "portfolio_snapshot", "market_indices", "sector_rankings")


def purpose(source):
    tool = source.get("tool", "").lower()
    if OTHER.search(tool) or NAV.search(tool) or source.get("price_basis") == "nav":
        return "other"
    if POSITION.search(tool):
        return "position"
    if SECTOR.search(tool):
        return "sector"
    if INDEX.search(tool):
        return "index"
    if FUND_TOOL.search(tool):
        return "fund"
    if STOCK_TOOL.search(tool):
        return "stock"
    if PRICE.search(tool):
        return "quote"
    return "legacy"


def matches(section, row, source):
    if section not in SECTIONS:
        return True
    symbol = str(row.get("market", "")) + str(row.get("code", ""))
    if source.get("symbols") and symbol not in source["symbols"]:
        return False
    kind = source.get("security_type")
    role = purpose(source)
    if section in ("market_indices", "sector_rankings"):
        allowed = ("legacy", "index", "quote") if section == "market_indices" else ("legacy", "sector", "index", "quote")
        return kind in (None, "index") and role in allowed
    if role in ("other", "sector", "index") or kind == "index":
        return False
    if role == "position" and section != "portfolio_snapshot":
        return False
    kinds = {role, kind}
    if ("stock" in kinds and ("fund" in kinds or FUND.match(symbol))) or ("fund" in kinds and SHARE.match(symbol)):
        return False
    if source.get("price_basis") and source["price_basis"] != row.get("price_basis"):
        return False
    return True


def compatible_set(section, row, sources, *, quote=False):
    """A position may cite its ledger and its quote together. A ledger alone cannot price it."""
    if not all(matches(section, row, source) for source in sources):
        return False
    if section == "portfolio_snapshot" and quote:
        return any(purpose(source) != "position" for source in sources)
    return True
