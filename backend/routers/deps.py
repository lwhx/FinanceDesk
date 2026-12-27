"""路由共享上下文、鉴权依赖、CSRF 防护与来源 IP 提取。"""
import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from ..db import sessions
from ..mcp_usage import ToolUsage
from ..security import LoginLimiter, token_hash

COOKIE = "financedesk_session"


@dataclass
class AppContext:
    engine: Any
    settings_store: Any
    backup_manager: Any
    monitor: Any
    internal_token: str
    env_setup_token: str
    force_origin: str | None
    login_limiter: LoginLimiter
    setup_limiter: LoginLimiter
    credential_limiter: LoginLimiter
    oauth_limiter: LoginLimiter = field(default_factory=lambda: LoginLimiter(limit=60, window_seconds=60))

    mcp_diagnostics: Any = None

    last_preview: dict | None = None
    usage: ToolUsage = field(default_factory=ToolUsage)

    def note_preview(self, result, strict, actor="bridge"):
        # Keep only a public diagnostic in memory, never the draft, credentials or raw headers.
        self.last_preview = dict(at=int(time.time()), actor=actor, strict=strict,
                                 session=result.get("report_type"), test=result.get("is_test"),
                                 success=bool(result.get("success")), code=result.get("error_code"))

    def current_origin(self) -> str:
        return self.force_origin or self.settings_store.snapshot().general.web_origin


def trust_proxy_headers() -> bool:
    return os.environ.get("TRUST_PROXY_HEADERS", "0").strip() == "1"


def trusted_host(request: Request) -> str:
    if trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.headers.get("host", "").split(",")[0].strip()


def trusted_scheme(request: Request) -> str:
    if trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded in ("http", "https"):
            return forwarded
    return request.url.scheme.lower()


def request_origin(request: Request) -> str:
    """基于可信 Host 与协议推导规范 Origin，不采信客户端伪造的 Origin/代理头。"""
    proto = trusted_scheme(request)
    host = trusted_host(request)
    if proto in ("http", "https") and host:
        return f"{proto}://{host}"
    return "http://localhost:18765"


def client_key(request: Request) -> str:
    """提取用于分桶限流的客户端来源键（仅 TRUST_PROXY_HEADERS=1 时采信 X-Forwarded-For）。"""
    if trust_proxy_headers():
        xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if xff:
            return xff[:128]
    if request.client and request.client.host:
        return str(request.client.host)[:128]
    return "unknown"


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def is_secure_request(request: Request) -> bool:
    """判断当前浏览器请求是否经由 HTTPS 访问，用于动态设置 Cookie 的 Secure 属性。"""
    if trusted_scheme(request) == "https":
        return True
    return request.headers.get("origin", "").strip().lower().startswith("https://")


def browser_write(request: Request, ctx: AppContext = Depends(get_ctx)) -> None:
    """同源 CSRF 校验：要求自定义头 X-FinanceDesk=1，且 Origin 匹配配置值或与可信 Host 同源。"""
    if request.headers.get("x-financedesk") != "1":
        raise HTTPException(403, "csrf_rejected")
    req_origin = request.headers.get("origin", "").strip().rstrip("/")
    if not req_origin:
        raise HTTPException(403, "csrf_rejected")
    if req_origin.lower() == ctx.current_origin().lower():
        return
    if ctx.force_origin:
        raise HTTPException(403, "csrf_rejected")
    try:
        parsed_origin = urlsplit(req_origin)
    except ValueError:
        raise HTTPException(403, "csrf_rejected") from None
    host_header = trusted_host(request)
    if (
        parsed_origin.scheme not in ("http", "https")
        or not parsed_origin.netloc
        or not host_header
        or parsed_origin.netloc.lower() != host_header.lower()
    ):
        raise HTTPException(403, "csrf_rejected")


def setup_write(request: Request) -> None:
    if request.headers.get("x-financedesk") != "1":
        raise HTTPException(403, "csrf_rejected")
    req_origin = request.headers.get("origin", "").strip().rstrip("/")
    if not req_origin:
        raise HTTPException(403, "csrf_rejected")
    try:
        parsed_origin = urlsplit(req_origin)
    except ValueError:
        raise HTTPException(403, "csrf_rejected") from None
    host_header = trusted_host(request)
    if parsed_origin.scheme not in ("http", "https") or not parsed_origin.netloc or (host_header and parsed_origin.netloc.lower() != host_header.lower()):
        raise HTTPException(403, "csrf_rejected")


def require_session(request: Request, ctx: AppContext = Depends(get_ctx)) -> str:
    token = request.cookies.get(COOKIE, "")
    if len(token) > 200 or not token:
        raise HTTPException(401, "login_required")
    with ctx.engine.connect() as conn:
        valid = conn.execute(
            select(sessions.c.expires_at).where(sessions.c.token_hash == token_hash(token))
        ).scalar_one_or_none()
    if valid is None or valid <= int(time.time()):
        raise HTTPException(401, "login_required")
    return token


def require_internal(request: Request, ctx: AppContext = Depends(get_ctx)) -> None:
    if not secrets.compare_digest(
        request.headers.get("authorization", "").encode(),
        ("Bearer " + ctx.internal_token).encode(),
    ):
        raise HTTPException(401, "unauthorized")
