"""In-process Streamable HTTP with per-request independent authorization.

The official SDK validates the dynamic host list before its session handler.
Only publish_daily_report is exposed; browser sessions are not bearer tokens.
"""
from anyio import to_thread
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings,TransportSecurityMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from .schemas import DailyReport
from .settings import SettingsError
from .archive import publish


class MCPGateway:
    def __init__(self,access,engine,origin):
        self.access=access
        # Host/Origin validation is applied below using current saved settings.
        # The SDK's internal static list would otherwise be stale after a web update.
        self.mcp=FastMCP("FinanceDesk",stateless_http=True,json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

        @self.mcp.tool()
        async def publish_daily_report(report: DailyReport) -> dict:
            """Archive a validated daily report. No data retrieval or trading."""
            try:
                result=await to_thread.run_sync(lambda:publish(engine,report,origin,source="mcp"))
                return {k:result.get(k) for k in ("success","status","trade_date","version",
                                                 "report_url","error_code","retryable")}
            except OperationalError:
                return {"success":False,"status":"error","error_code":"database_unavailable","retryable":True}

        self.mcp.streamable_http_app()
        self.manager=self.mcp.session_manager

    async def __call__(self,scope,receive,send):
        request=HTTPConnection(scope)
        auths=request.headers.getlist("authorization")
        token=auths[0][7:] if len(auths)==1 and auths[0].startswith("Bearer ") else ""
        try:
            allowed=await to_thread.run_sync(lambda:self.access.authorize(token))
        except (SettingsError,OperationalError):
            return await JSONResponse({"error":"service_unavailable"},503)(scope,receive,send)
        if not allowed:
            return await JSONResponse({"error":"unauthorized"},401,
                headers={"WWW-Authenticate":"Bearer","Cache-Control":"no-store"})(scope,receive,send)
        security=TransportSecurityMiddleware(TransportSecuritySettings(
            enable_dns_rebinding_protection=True,allowed_hosts=allowed["allowed_hosts"],
            allowed_origins=[]))
        rejection=await security.validate_request(request,is_post=scope["method"]=="POST")
        if rejection is not None:
            return await rejection(scope,receive,send)
        await self.manager.handle_request(scope,receive,send)
