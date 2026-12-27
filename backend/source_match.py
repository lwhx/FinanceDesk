"""Check declared security coverage without inferring verified values from a tool name."""
import re

FUND = re.compile(r"^(SH5|SZ1[568])")
SHARE = re.compile(r"^(SH[69]|SZ[023]|BJ[489])")


def matches(section, row, source):
    if section not in ("stock_daily", "portfolio_snapshot", "market_indices", "sector_rankings"):
        return True
    tool = source.get("tool", "").lower()
    symbol = str(row.get("market", "")) + str(row.get("code", ""))
    if source.get("symbols") and symbol not in source["symbols"]:
        return False
    kind = source.get("security_type")
    if section in ("market_indices", "sector_rankings"):
        return kind in (None, "index") and not re.search(r"fund_|基金|_nav|a_share_prices", tool)
    is_fund = bool(FUND.match(symbol))
    if kind == "index" or (kind == "fund" and SHARE.match(symbol)) or (kind == "stock" and is_fund):
        return False
    if re.search(r"(^|_)nav(_|$)|净值|calendar|日历|_index_|指数", tool):
        return False
    if (not is_fund and SHARE.match(symbol) and re.search(r"fund|基金|etf", tool)
            or is_fund and re.search(r"a_share_prices|个股行情", tool)):
        return False
    if source.get("price_basis") and source["price_basis"] != row.get("price_basis"):
        return False
    return True
