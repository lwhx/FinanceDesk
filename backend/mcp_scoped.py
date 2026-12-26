"""Request-local discovery and invocation checks. SDK tool caches are not authorization."""
import json

from mcp import types
from mcp.server.fastmcp import FastMCP

from .mcp_permissions import permitted
from .mcp_queries import TOOLS
from .report_quality import mcp_exclusions


PUBLISH_DESCRIPTION = """Archive a report. First call dry_run=true (no save or notification).
Check quality.preflight.rates_pct and zero_usable. Inspect quality.exclusions by field
(first 20 zero-based indices per reason and field). Correct only from verified evidence.
Recheck before submitting with dry_run=false. Warnings alone do not block archival.
Use report.report_type pre_market (09:00), intraday (10:00) or post_market (20:30,
also daily_market) in Beijing time. Set report.is_test=true for test data.
Example market_indices row {"market":"SH","code":"000001","pct_change":1.2}.
Use a unique series_id or thscode e.g. 881155.TI for sector_rankings.
Percent points, no % suffix. For partial modules each usable row must explicitly have
verification_status=verified, matching trade_date and source_ids of declared, verified
same-day sources. Closing prices require close and price_basis=unadjusted."""


def publish_receipt(result):
    # Never pass the original payload through either gateway.
    receipt = {k: result.get(k) for k in (
        "success", "status", "trade_date", "version", "report_url", "error_code",
        "retryable", "is_test", "report_type", "quality", "dry_run", "projected_status",
    )}
    quality = receipt["quality"]
    if isinstance(quality, dict) and "exclusions" in quality:
        receipt["quality"] = {**quality, "exclusions": mcp_exclusions(quality)}
    return receipt


class ScopedMCP(FastMCP):
    def __init__(self, *args, identity, dispatch, **kwargs):
        self.identity = identity
        self.dispatch = dispatch
        super().__init__(*args, **kwargs)

    async def list_tools(self):
        scopes = (self.identity() or {}).get("scopes", ())
        tools = [tool for tool in await super().list_tools() if permitted(tool.name, scopes)]
        for name, (model, description) in TOOLS.items():
            if permitted(name, scopes):
                tools.append(types.Tool(name=name, description=description, inputSchema=model.model_json_schema(),
                    annotations=types.ToolAnnotations(readOnlyHint=not name.startswith("sync_"),
                        destructiveHint=False, idempotentHint=True, openWorldHint=False)))
        return tools

    async def call_tool(self, name, arguments):
        identity = self.identity() or {}
        if not permitted(name, identity.get("scopes", ())):
            result = {"success": False, "error_code": "insufficient_scope"}
        elif name == "publish_daily_report":
            return await super().call_tool(name, arguments)
        else:
            result = await self.dispatch(identity, name, arguments)
        return types.CallToolResult(isError=not result["success"], structuredContent=result,
            content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])
