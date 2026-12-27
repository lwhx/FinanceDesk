"""独立分权 MCP 服务：支持由 app 配置中心动态鉴权与吊销，同时兼容旧静态 Bearer 测试模式。"""
import contextvars
from pydantic import StrictBool
from backend.quality_targets import Percent
import hashlib
import os
import secrets

import httpx
from backend.mcp_scoped import explicit_protocol, missing_parameters, PUBLISH_DESCRIPTION, ScopedMCP, publish_receipt
from backend.mcp_permissions import bearer_value, normalize
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from backend.main import LimitBody
from backend.mcp_tokens import read_mcp_bridge_token
from backend.schemas import DailyReport

_current_token_meta: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "financedesk_mcp_token_meta", default=None
)


def create_mcp_app(
    *,
    backend_url: str | None = None,
    static_bearer: str | None = None,
    internal_token: str | None = None,
    bridge_file: str | None = None,
):
    backend = (backend_url or os.environ.get("BACKEND_URL", "http://app:8000")).rstrip("/")
    legacy_bearer = (
        static_bearer if static_bearer is not None else os.environ.get("MCP_BEARER_TOKEN", "")
    ).strip()
    explicit_internal = (
        internal_token if internal_token is not None else os.environ.get("MCP_INTERNAL_TOKEN", "")
    ).strip()
    if legacy_bearer:
        if len(legacy_bearer) < 32:
            raise RuntimeError("MCP_BEARER_TOKEN must be at least 32 characters")
        if explicit_internal and secrets.compare_digest(legacy_bearer, explicit_internal):
            raise RuntimeError("Configure distinct MCP tokens (at least 32 characters)")
    if explicit_internal and len(explicit_internal) < 32:
        raise RuntimeError("MCP_INTERNAL_TOKEN must be at least 32 characters")

    def get_internal_token() -> str:
        if explicit_internal:
            return explicit_internal
        return read_mcp_bridge_token(bridge_file)

    async def dispatch(identity, name, arguments):
        bridge = get_internal_token()
        if not bridge:
            return {"success": False, "error_code": "bridge_token_missing"}
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
                res = await client.post(backend + "/internal/v1/mcp/call",
                    json={"token_hash": identity["digest"], "name": name, "arguments": arguments},
                    headers={"Authorization": "Bearer " + bridge})
                if res.status_code == 200:
                    result = res.json()
                    if isinstance(result, dict) and type(result.get("success")) is bool:
                        return result
        except (httpx.RequestError, ValueError):
            pass
        return {"success": False, "error_code": "backend_unavailable"}

    mcp = ScopedMCP(
        "FinanceDesk", identity=_current_token_meta.get, dispatch=dispatch,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool(description=PUBLISH_DESCRIPTION)
    async def publish_daily_report(report: DailyReport, dry_run: StrictBool = False, require_clean: StrictBool = False,
                                   min_completeness: Percent = 0, min_verified: Percent = 0,
                                   min_indices: Percent = 0, min_sectors: Percent = 0,
                                   min_closes: Percent = 0) -> dict:
        bridge = get_internal_token()
        if not bridge:
            return {
                "success": False,
                "status": "error",
                "error_code": "bridge_token_missing",
                "retryable": True,
            }
        req_headers = {"Authorization": "Bearer " + bridge}
        if missing_parameters.get() is not None:
            req_headers["X-MCP-Missing"] = ",".join(missing_parameters.get())
            req_headers["X-MCP-Session"] = report.report_type
        if explicit_protocol.get():
            req_headers["X-MCP-Protocol"] = "explicit-v1"
        meta = _current_token_meta.get()
        if meta and meta.get("token_id") is not None:
            req_headers["X-MCP-Token-Id"] = str(meta["token_id"])
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
                # A dedicated route fails closed with an older backend that cannot
                # check supplemental quotes under the archive transaction lock.
                path = "/internal/v1/reports/" + ("preview" if dry_run else "publish")
                body = report.model_dump(mode="json")
                if min_completeness or min_verified or min_indices or min_sectors or min_closes:
                    path += "/targets"
                    body = {"report": body, "require_clean": require_clean,
                            "min_completeness": min_completeness, "min_verified": min_verified,
                            "min_indices": min_indices, "min_sectors": min_sectors, "min_closes": min_closes}
                elif require_clean:
                    path += "/strict"
                res = await client.post(
                    backend + path,
                    json=body,
                    headers=req_headers,
                )
            if res.status_code == 200:
                result = res.json()
                if (
                    not isinstance(result, dict)
                    or type(result.get("success")) is not bool
                    or result.get("trade_date") != report.trade_date.isoformat()
                    or result.get("status")
                    not in ("created", "duplicate", "updated", "preview", "rejected", "conflict", "error")
                    or result["success"] != (result["status"] in ("created", "duplicate", "updated", "preview"))
                    or (result["success"] and (type(result.get("version")) is not int or result["version"] < 1))
                ):
                    return {
                        "success": False,
                        "status": "error",
                        "error_code": "backend_invalid_response",
                        "retryable": True,
                    }
                return publish_receipt(result)
            return {
                "success": False,
                "status": "error" if res.status_code >= 500 else "rejected",
                "error_code": "backend_unavailable" if res.status_code >= 500 else "backend_rejected",
                "retryable": res.status_code >= 500,
            }
        except (httpx.RequestError, ValueError):
            return {
                "success": False,
                "status": "error",
                "error_code": "transport_error",
                "retryable": True,
            }

    class DynamicBearerAuth:
        def __init__(self, inner_app):
            self.app = inner_app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await self.app(scope, receive, send)

            original_send = send

            async def send(message):
                if message["type"] == "http.response.start":
                    message["headers"].append((b"cache-control", b"no-store"))
                await original_send(message)

            raw_token = bearer_value(scope["headers"])
            if not raw_token:
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            # 1) 兼容旧版静态 Bearer 环境变量模式
            if legacy_bearer:
                if secrets.compare_digest(raw_token.encode(), legacy_bearer.encode()):
                    ctx_token = _current_token_meta.set({"scopes": ["reports.write"]})
                    try:
                        return await self.app(scope, receive, send)
                    finally:
                        _current_token_meta.reset(ctx_token)
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            # 2) 动态鉴权模式：向 app 后端发送令牌 SHA-256 哈希实时校验（绝不传递明文令牌）
            bridge = get_internal_token()
            if not bridge:
                return await JSONResponse({"error": "mcp_bridge_unavailable"}, status_code=503)(
                    scope, receive, send
                )
            digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            try:
                async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
                    res = await client.post(
                        backend + "/internal/v1/mcp/authorize",
                        json={"token_hash": digest, "supports_scopes": True},
                        headers={"Authorization": "Bearer " + bridge},
                    )
            except httpx.RequestError:
                return await JSONResponse({"error": "backend_unavailable"}, status_code=503)(
                    scope, receive, send
                )

            if res.status_code == 503:
                return await JSONResponse({"error": "mcp_disabled"}, status_code=503)(scope, receive, send)
            if res.status_code != 200:
                return await JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)

            try:
                meta = res.json()
                if (not isinstance(meta, dict) or meta.get("valid") is not True
                        or type(meta.get("token_id")) is not int or meta["token_id"] <= 0):
                    raise ValueError("invalid authorization response")
                # A valid earlier backend omitted scopes and only supported publishing.
                scopes = meta.get("scopes", ["reports.write"])
                if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
                    raise ValueError("invalid scope list")
                scopes = normalize(scopes)
            except ValueError:
                return await JSONResponse({"error": "backend_invalid_response"}, status_code=503)(
                    scope, receive, send
                )
            ctx_token = _current_token_meta.set(
                {"token_id": meta.get("token_id"), "token_name": meta.get("token_name"),
                 "scopes": scopes, "digest": digest}
            )
            try:
                return await self.app(scope, receive, send)
            finally:
                _current_token_meta.reset(ctx_token)

    return DynamicBearerAuth(LimitBody(mcp.streamable_http_app()))


def __getattr__(name: str):
    """延迟创建默认 ASGI 实例，避免仅导入 create_mcp_app 时提前绑定环境变量。"""
    if name == "app":
        return create_mcp_app()
    raise AttributeError(name)
