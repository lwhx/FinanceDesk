"""进程内独立鉴权的分权 MCP 网关，挂载于 /mcp，与 Web 会话 Cookie 完全隔离。"""
import contextvars
from pydantic import StrictBool
from backend.quality_targets import Percent, Targets
import hashlib
import json
from datetime import datetime

from starlette.concurrency import run_in_threadpool
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import insert
from sqlalchemy.exc import OperationalError
from starlette.responses import JSONResponse

from . import oauth
from .mcp_scoped import explicit_protocol, PUBLISH_DESCRIPTION, ScopedMCP, publish_receipt
from .mcp_queries import execute
from .mcp_permissions import bearer_value
from .archive import publish
from .db import logs
from .mcp_tokens import authorize_token_hash
from .schemas import DailyReport, SH
from .report_spaces import log_day, log_session, test_marker

_current_token_meta: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "financedesk_inproc_mcp_token_meta", default=None
)
_tool_invoked: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "financedesk_inproc_mcp_tool_invoked", default=False
)


def _record_validation_failure(engine, info: dict, raw: bytes) -> None:
    """当 tools/call 在进入 publish_daily_report 前因 Schema 校验失败时，补记投递日志以驱动审计与监控告警。"""
    try:
        args = json.loads(raw)["params"].get("arguments")
        if not isinstance(args, dict):
            args = {}
        if args.get("dry_run") is True:
            return
        with engine.begin() as conn:
            conn.execute(
                insert(logs).values(
                    saved_at=datetime.now(SH).isoformat(),
                    trade_date=log_day(args.get("report")),
                    status="rejected", is_test=int(test_marker(args.get("report"))),
                    report_type=log_session(args.get("report")),
                    error_code="validation_failed",
                    source="mcp",
                    token_id=info.get("id"),
                    token_name=info.get("name"),
                )
            )
    except OperationalError:
        pass


def _is_publish_tool_call(raw_body: bytes) -> bool:
    try:
        msg = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(msg, dict) or msg.get("method") != "tools/call":
        return False
    params = msg.get("params")
    return isinstance(params, dict) and params.get("name") == "publish_daily_report"


def _response_indicates_error(raw_body: bytes) -> bool:
    try:
        msg = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(msg, dict):
        return False
    if "error" in msg and msg["error"] is not None:
        return True
    result = msg.get("result")
    if not isinstance(result, dict) or not result.get("isError"):
        return False
    structured = result.get("structuredContent")
    # The SDK may invoke tools in a child task. A strict preflight refusal is
    # an intentional read-only result, not a failed JSON schema submission.
    return not (isinstance(structured, dict) and structured.get("error_code") in (
        "quality_review_required", "quality_target_missed", "mcp_protocol_required"))


def build_mcp_gateway(ctx):
    """构建挂载在 /mcp 的分权 Streamable HTTP MCP 子应用及其 session_manager。"""
    def authenticate_request(raw_token):
        # Blocking SQLite reads and last-use writes must not stall the HTTP event loop.
        if raw_token:
            digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            state, info = authorize_token_hash(ctx.engine, ctx.settings_store, digest)
            if state == "disabled":
                return state, None, None
            if state != "ok":
                info = oauth.access_identity(ctx, digest)
            if info:
                return "ok", info, None
        return "unauthorized", None, oauth.challenge(ctx)

    async def dispatch(identity, name, arguments):
        return await run_in_threadpool(execute, ctx, identity, name, arguments)

    mcp = ScopedMCP(
        "FinanceDesk", identity=_current_token_meta.get, dispatch=dispatch,
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool(description=PUBLISH_DESCRIPTION)
    async def publish_daily_report(report: DailyReport, dry_run: StrictBool = False, require_clean: StrictBool = False,
                                   min_completeness: Percent = 0, min_verified: Percent = 0,
                                   min_indices: Percent = 0, min_sectors: Percent = 0,
                                   min_closes: Percent = 0) -> dict:
        _tool_invoked.set(True)
        meta = _current_token_meta.get() or {}
        try:
            result = await run_in_threadpool(
                publish, ctx.engine,
                report,
                ctx.current_origin(),
                source="mcp", dry_run=dry_run, complete_protocol=explicit_protocol.get(), require_clean=require_clean,
                targets=Targets(min_completeness=min_completeness, min_verified=min_verified,
                                min_indices=min_indices, min_sectors=min_sectors, min_closes=min_closes),
                token_id=meta.get("id"),
                token_name=meta.get("name"),
            )
        except OperationalError:
            return {
                "success": False,
                "status": "error",
                "error_code": "database_unavailable",
                "retryable": True,
            }
        if dry_run:
            ctx.note_preview(result, require_clean, meta.get("actor", "mcp"))
        ctx.monitor.after_publish(result)
        # 严格输出白名单字段，绝不回传持仓或其他私密正文
        return publish_receipt(result)

    ctx.mcp_diagnostics = mcp.diagnostics
    inner_app = mcp.streamable_http_app()

    class InProcessBearerAuth:
        """独立 Bearer Token 实时鉴权中间件：完全不读取 Cookie，停用立即 503，吊销/过期立即 401。"""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await self.app(scope, receive, send)

            raw_token = bearer_value(scope["headers"])
            try:
                state, info, challenge = await run_in_threadpool(authenticate_request, raw_token)
            except OperationalError:
                return await JSONResponse({"error": "database_unavailable"}, status_code=503)(scope, receive, send)
            if state == "disabled":
                return await JSONResponse({"error": "mcp_disabled"}, status_code=503)(scope, receive, send)
            if not info:
                return await JSONResponse({"error": "unauthorized"}, status_code=401,
                    headers={"WWW-Authenticate": challenge})(scope, receive, send)

            req_chunks = bytearray()
            res_chunks = bytearray()

            async def observed_receive():
                msg = await receive()
                if msg.get("type") == "http.request":
                    req_chunks.extend(msg.get("body", b""))
                return msg

            async def observed_send(message):
                if message.get("type") == "http.response.body":
                    res_chunks.extend(message.get("body", b""))
                await send(message)

            ctx_token = _current_token_meta.set(info)
            invoked_token = _tool_invoked.set(False)
            try:
                if scope.get("path") == "/mcp/":
                    scope = {**scope, "path": "/mcp"}
                return await self.app(scope, observed_receive, observed_send)
            finally:
                tool_ran = _tool_invoked.get()
                _tool_invoked.reset(invoked_token)
                _current_token_meta.reset(ctx_token)
                if scope.get("method") == "POST" and req_chunks and res_chunks:
                    await run_in_threadpool(ctx.usage.observe_http, ctx.engine, info, req_chunks, res_chunks)
                if (
                    scope.get("method") == "POST"
                    and "reports.write" in info["scopes"]
                    and not tool_ran
                    and _is_publish_tool_call(bytes(req_chunks))
                    and _response_indicates_error(bytes(res_chunks))
                ):
                    await run_in_threadpool(_record_validation_failure, ctx.engine, info, bytes(req_chunks))

    return InProcessBearerAuth(inner_app), mcp.session_manager
