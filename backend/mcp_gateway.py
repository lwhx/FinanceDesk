"""进程内独立鉴权的只写 MCP 网关，挂载于 /mcp，与 Web 会话 Cookie 完全隔离。"""
import contextvars
import hashlib
import os

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.exc import OperationalError
from starlette.responses import JSONResponse

from .archive import publish
from .mcp_tokens import authorize_token_hash
from .schemas import DailyReport

_current_token_meta: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "financedesk_inproc_mcp_token_meta", default=None
)


def build_mcp_gateway(ctx, allowed_hosts: list[str] | None = None):
    """构建挂载在 /mcp 的只写 Streamable HTTP MCP 子应用及其 session_manager。"""
    if allowed_hosts is not None:
        hosts = [h.strip() for h in allowed_hosts if h.strip()]
    else:
        hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]

    if hosts and "*" not in hosts:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=[],
        )
    else:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)

    mcp = FastMCP(
        "FinanceDesk",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=security,
    )

    @mcp.tool()
    async def publish_daily_report(report: DailyReport) -> dict:
        """Archive a validated daily report. Does not fetch data, trade, or read holdings."""
        meta = _current_token_meta.get() or {}
        try:
            result = publish(
                ctx.engine,
                report,
                ctx.current_origin(),
                source="mcp",
                token_id=meta.get("token_id"),
                token_name=meta.get("token_name"),
            )
        except OperationalError:
            return {
                "success": False,
                "status": "error",
                "error_code": "database_unavailable",
                "retryable": True,
            }
        # 严格输出白名单字段，绝不回传持仓或其他私密正文
        return {
            k: result.get(k)
            for k in (
                "success",
                "status",
                "trade_date",
                "version",
                "report_url",
                "error_code",
                "retryable",
            )
        }

    inner_app = mcp.streamable_http_app()

    class InProcessBearerAuth:
        """独立 Bearer Token 实时鉴权中间件：完全不读取 Cookie，停用立即 503，吊销/过期立即 401。"""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await self.app(scope, receive, send)

            headers = dict(scope["headers"])
            auth = headers.get(b"authorization", b"")
            if not auth.startswith(b"Bearer ") or len(auth) > 512:
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            raw_token = auth[7:].decode("latin-1", errors="ignore").strip()
            if not raw_token:
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            state, info = authorize_token_hash(ctx.engine, ctx.settings_store, digest)
            if state == "disabled":
                return await JSONResponse({"error": "mcp_disabled"}, status_code=503)(scope, receive, send)
            if state != "ok" or info is None:
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            ctx_token = _current_token_meta.set({"token_id": info["id"], "token_name": info["name"]})
            try:
                if scope.get("path") == "/mcp/":
                    scope = {**scope, "path": "/mcp"}
                return await self.app(scope, receive, send)
            finally:
                _current_token_meta.reset(ctx_token)

    return InProcessBearerAuth(inner_app), mcp.session_manager
