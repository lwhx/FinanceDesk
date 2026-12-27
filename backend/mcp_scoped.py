"""Request-local discovery and invocation checks. SDK tool caches are not authorization."""
import json
from contextvars import ContextVar

from .mcp_usage import profile

from mcp import types
from mcp.server.fastmcp import FastMCP

from . import __version__
from .mcp_permissions import permitted, REQUIRES, SCOPES
from .mcp_queries import TOOLS
from .report_quality import mcp_exclusions
from .quality_targets import Targets


missing_parameters = ContextVar("missing_parameters", default=None)
explicit_protocol = ContextVar("explicit_protocol", default=False)

PUBLISH_DESCRIPTION = """Archive a report. First call dry_run=true (no save or notification).
Check quality.preflight.rates_pct and zero_usable. Inspect quality.exclusions by field
(hint, missing_count, first 20 zero-based indices and missing_indices per reason and field).
Use quality.preflight.next_step. Correct only from verified evidence, then repeat dry_run.
Never invent calendar dates or change verification status to remove a warning.
For strict submissions set require_clean=true on preview and submit. Include data_sources
and substantive market_summary.conclusion or ai_analysis.report_markdown.
Strict checks require at least one verified module with substantive content.
Placeholders and empty verified modules do not count toward strict coverage. Any diagnostic
warning or exclusion returns quality_review_required without publishing. The default
remains advisory. Optional min_completeness and min_verified (integer percent, 0-100,
0 disables) compare non-empty and verified modules against all applicable modules.
Set min_indices, min_sectors, min_closes (same units) to require usable market_indices,
sector_rankings and unique closing symbols. Positive targets require non-empty data.
min_closes is for post_market only. See quality.targets.rows for exact counts and reasons.
Use identical targets on preview and submit. quality_target_missed blocks publication.
Inspect quality.targets gaps and verify evidence before submitting with dry_run=false.
Use report.report_type pre_market (09:00), intraday (10:00) or post_market (20:30,
also daily_market) in Beijing time. Set report.is_test=true for test data.
Example market_indices row {"market":"SH","code":"000001","pct_change":1.2}.
Use a unique series_id or thscode e.g. 881155.TI for sector_rankings.
Percent points, no % suffix. For partial modules each usable row must explicitly have
verification_status=verified, matching trade_date and source_ids of declared, verified
same-day sources. Closing prices require close and price_basis=unadjusted.
Closing evidence must be acquired from 15:00 Beijing on trade_date through generated_at.
The report generation time must not exceed the time of archival or current time.
For stock_daily use volume_shares or volume + volume_unit (shares, units, lots of 100).
If supplying OHLC, include the full candle. Check supplement_conflict against original
sources before submitting. For verified backfills use sync_price_history if authorized."""


def publish_receipt(result):
    # Never pass the original payload through either gateway.
    receipt = {k: result.get(k) for k in (
        "success", "status", "trade_date", "version", "report_url", "error_code",
        "retryable", "is_test", "report_type", "quality", "dry_run", "projected_status",
    )}
    quality = receipt["quality"]
    if isinstance(quality, dict) and "exclusions" in quality:
        groups = mcp_exclusions(quality)
        targets = quality.get("targets") or {}
        failed = [key for key in ("completeness", "verified") if targets.get(key, {}).get("met") is False]
        failed.extend(k for k, v in targets.get("rows", {}).items() if not v["met"])
        plan = {**quality.get("preflight", {}),
                "failed_targets": failed,
                "blocked": result.get("error_code") in ("quality_review_required", "quality_target_missed"),
                "next_step": "review_targets" if result.get("error_code") == "quality_target_missed"
                else "review_fields" if groups or quality.get("warnings") or result.get("error_code") == "quality_review_required"
                else "no_quality_warnings",
                "review_groups": len(groups),
                "missing_groups": sum(bool(g.get("missing_count")) for g in groups)}
        receipt["quality"] = {**quality, "exclusions": groups, "preflight": plan}
    if result.get("error_code") == "mcp_protocol_required":
        receipt["hint"] = "Refresh tools/list. Supply all flags and targets, explicit session and is_test, strict mode and positive applicable thresholds. Preview first."
    if result.get("error_code") in ("quality_review_required", "quality_target_missed", "mcp_protocol_required"):
        return types.CallToolResult(isError=True, structuredContent=receipt,
            content=[types.TextContent(type="text", text=json.dumps(receipt, ensure_ascii=False))])
    return receipt


def publication_types(schema):
    """Compare real SDK types and required flags without returning examples or defaults."""
    result = {}

    def visit(node, path, required, depth):
        if depth > 8 or not isinstance(node, dict):
            result[path] = "invalid"
            return
        ref = node.get("$ref", "")
        if ref.startswith("#/$defs/"):
            name = ref.removeprefix("#/$defs/")
            target = schema.get("$defs", {}).get(name)
            if name == "JsonValue" and target == {}:
                result[path] = "json"
                return
            visit(target, path, required, depth+1)
            return
        types = "|".join(sorted(t.get("type", "?") for t in node.get("anyOf", [node])))
        fmt = node.get("format")
        result[path] = types + (":" + fmt if fmt else "") + ("!" if required else "")
        for name, child in node.get("properties", {}).items():
            visit(child, path+"."+name, name in node.get("required", []), depth+1)
        if "items" in node:
            visit(node["items"], path+"[]", False, depth+1)
        if isinstance(node.get("additionalProperties"), dict):
            visit(node["additionalProperties"], path+".*", False, depth+1)

    for name, node in schema.get("properties", {}).items():
        visit(node, name, name in schema.get("required", []), 0)
    return result


class ScopedMCP(FastMCP):
    def __init__(self, *args, identity, dispatch, **kwargs):
        self.identity = identity
        self.dispatch = dispatch
        super().__init__(*args, **kwargs)
        self._mcp_server.version = __version__

    async def list_tools(self):
        return await self.catalog((self.identity() or {}).get("scopes", ()))

    async def diagnostics(self):
        """Inspect registered schemas locally. No credentials, HTTP requests or tool invocations."""
        tools = await self.catalog(SCOPES)
        schema = next((t.inputSchema for t in tools if t.name == "publish_daily_report"), {})
        report = schema.get("properties", {}).get("report", {})
        ref = report.get("$ref", "")
        if ref.startswith("#/$defs/"):
            report = schema.get("$defs", {}).get(ref.removeprefix("#/$defs/"), {})
        fields = report.get("properties", {})
        flag = fields.get("is_test", {})
        publication = {
            "fields": list(fields), "types": publication_types(schema),
            "report_types": fields.get("report_type", {}).get("enum", []),
            "test_flag": any(t.get("type") == "boolean" for t in flag.get("anyOf", [flag])),
        }
        return {"version": __version__, "publication_schema": publication, "tools": [
            {"name": tool.name, "scopes": sorted(REQUIRES[tool.name]),
             "parameters": list(tool.inputSchema.get("properties", {}))}
            for tool in tools]}

    async def catalog(self, scopes):
        tools = [tool for tool in await super().list_tools() if permitted(tool.name, scopes)]
        for tool in tools:
            if tool.name == "publish_daily_report":
                tool.inputSchema["additionalProperties"] = False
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
            # Never silently publish if a client misspells a safety flag.
            # Check the original JSON before SDK coercion can turn "off" into a write.
            if any(type(arguments[k]) is not bool for k in ("dry_run", "require_clean") if k in arguments):
                result = {"success": False, "error_code": "invalid_boolean",
                          "hint": "Use JSON true or false for dry_run and require_clean."}
            elif set(arguments) - {"report", "dry_run", "require_clean", *Targets.model_fields}:
                result = {"success": False, "error_code": "unexpected_parameter",
                          "hint": "Send report, dry_run, require_clean and the following top-level targets: "
                                  + ", ".join(Targets.model_fields) + ". Refresh tools/list."}
            else:
                missing = profile(arguments)["missing"]
                omitted = missing_parameters.set(missing)
                token = explicit_protocol.set(not missing)
                try:
                    return await super().call_tool(name, arguments)
                finally:
                    explicit_protocol.reset(token)
                    missing_parameters.reset(omitted)
        else:
            result = await self.dispatch(identity, name, arguments)
        return types.CallToolResult(isError=not result["success"], structuredContent=result,
            content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])
