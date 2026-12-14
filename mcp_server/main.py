"""Standalone write-only MCP server. Static bearer is a local integration proof,
not an OAuth implementation or a verified ChatGPT connector configuration."""
import os
import secrets
import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from backend.schemas import DailyReport
from backend.main import LimitBody

token=os.environ.get("MCP_BEARER_TOKEN","")
internal=os.environ.get("MCP_INTERNAL_TOKEN","")
backend=os.environ.get("BACKEND_URL","http://app:8000")
if min(len(token),len(internal))<32 or secrets.compare_digest(token,internal):
    raise RuntimeError("Configure distinct MCP tokens (at least 32 characters)")
allowed=[h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS",
    "localhost:*,127.0.0.1:*,mcp:8001").split(",") if h.strip()]
security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
    allowed_hosts=allowed,allowed_origins=[])
mcp=FastMCP("FinanceDesk",stateless_http=True,json_response=True,transport_security=security)

@mcp.tool()
async def publish_daily_report(report: DailyReport) -> dict:
    """Archive a validated daily report. Does not fetch data, trade, or read holdings."""
    try:
        async with httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=False) as client:
            res=await client.post(backend+"/internal/v1/reports/publish",
                json=report.model_dump(mode="json"),headers={"Authorization":"Bearer "+internal})
        if res.status_code==200:
            result=res.json()
            if (not isinstance(result,dict) or type(result.get("success")) is not bool
                    or result.get("trade_date")!=report.trade_date.isoformat()
                    or result.get("status") not in ("created","duplicate","updated","rejected","conflict","error")
                    or result["success"]!=(result["status"] in ("created","duplicate","updated"))
                    or (result["success"] and (type(result.get("version")) is not int or result["version"]<1))):
                return {"success":False,"status":"error","error_code":"backend_invalid_response","retryable":True}
            return {k:result.get(k) for k in ("success","status","trade_date","version",
                                             "report_url","error_code","retryable")}
        return {"success":False,"status":"error" if res.status_code>=500 else "rejected",
                "error_code":"backend_unavailable" if res.status_code>=500 else "backend_rejected",
                "retryable":res.status_code>=500}
    except (httpx.RequestError,ValueError):
        return {"success":False,"status":"error","error_code":"transport_error","retryable":True}

class BearerOnly:
    def __init__(self,app):
        self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]=="http":
            headers=dict(scope["headers"])
            auth=headers.get(b"authorization",b"")
            if not secrets.compare_digest(auth,("Bearer "+token).encode()):
                return await JSONResponse({"error":"unauthorized"},status_code=401,
                    headers={"WWW-Authenticate":"Bearer"})(scope,receive,send)
        await self.app(scope,receive,send)

app=BearerOnly(LimitBody(mcp.streamable_http_app()))
