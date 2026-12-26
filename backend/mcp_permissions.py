"""Single policy for OAuth, managed Bearer tokens and both MCP transports."""
DEFAULT_SCOPE = "reports.write"
SCOPES = {
    DEFAULT_SCOPE: "投递和补更日报（包括测试与预检）",
    "reports.read": "读取正式报告、数据质量、交易日历和服务摘要",
    "portfolio.read": "读取持仓数量、成本和已确认的持仓快照",
    "trades.read": "读取有效交易明细（不含备注）",
    "research.read": "读取个股研究、观察清单和验证结果",
    "market.read": "读取补充行情，另有研究权限时可查询缺口",
    "market.sync": "补入已核实交易日历与未复权日线",
    "portfolio.sync": "确认并保存整份持仓快照（需同时允许读取持仓）",
}

REQUIRES = {
    "publish_daily_report": {DEFAULT_SCOPE},
    "get_portfolio_analysis": {"portfolio.read", "trades.read"},
    "get_portfolio": {"portfolio.read"},
    "get_report_status": {"reports.read"},
    "get_daily_report": {"reports.read"},
    "get_trade_history": {"trades.read"},
    "get_stock_research": {"research.read"},
    "get_pending_observations": {"research.read"},
    "get_research_performance": {"research.read"},
    "get_observation_results": {"research.read"},
    "get_data_quality": {"reports.read"},
    "get_system_health": {"reports.read"},
    "get_trading_calendar": {"reports.read"},
    "get_market_backfill_plan": {"market.read", "research.read"},
    "sync_price_history": {"market.sync"},
    "sync_trading_calendar": {"market.sync"},
    "sync_market_data": {"market.sync"},
    "get_price_history": {"market.read"},
    "get_market_data_gaps": {"market.read", "research.read"},
    "sync_portfolio": {"portfolio.read", "portfolio.sync"},
}


def bearer_value(headers):
    """Read one unambiguous Authorization field on either MCP transport."""
    values = [value for key, value in headers if key.lower() == b"authorization"]
    if len(values) != 1:
        return ""
    auth = values[0]
    if auth[:7].lower() != b"bearer " or len(auth) > 512:
        return ""
    return auth[7:].decode("latin-1").strip()


def normalize(scopes, *, oauth=False):
    values = set(scopes)
    offline = oauth and "offline_access" in values
    if offline:
        values.remove("offline_access")
    if (not values or values - SCOPES.keys() or
            ("portfolio.sync" in values and "portfolio.read" not in values)):
        raise ValueError("invalid_scope")
    result = [name for name in SCOPES if name in values]
    return result + (["offline_access"] if offline else [])


def permitted(name, scopes):
    return name in REQUIRES and REQUIRES[name].issubset(scopes)
