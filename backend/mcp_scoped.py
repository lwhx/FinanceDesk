"""Request-local discovery and invocation checks. SDK tool caches are not authorization."""
import json

from mcp import types
from mcp.server.fastmcp import FastMCP

from .mcp_permissions import permitted
from .mcp_queries import TOOLS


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
