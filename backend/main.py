"""FinanceDesk FastAPI 应用组装入口（中间件、生命周期、路由挂载与静态托管）。"""
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import insert, select
from sqlalchemy.exc import OperationalError
from starlette.staticfiles import StaticFiles

from . import __version__
from .backup_scheduler import BackupManager
from .crypto import ConfigCrypto, CryptoError, generate_master_key, master_key_from_env, parse_master_key
from .db import logs, make_engine, mcp_tokens, reports
from .mcp_gateway import build_mcp_gateway
from .mcp_tokens import resolve_app_bridge_token
from .monitoring import Monitor
from .oauth import OAuthError
from .report_spaces import log_day, log_session, test_marker
from .portfolio import LedgerError
from .routers import schedule_api, publication_api, market_api, auth_setup, oauth_api, research_api, settings_api, recheck
from .routers.deps import AppContext
from .schemas import SH
from .security import LoginLimiter
from .settings import SettingsError, SettingsStore, validate_origin
from .webdav_backup import list_remote_backups, test_webdav_connection  # noqa: F401 (供路由与测试挂钩)

MAX_BODY = 4 * 1024 * 1024


class LimitBody:
    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body.extend(msg.get("body", b""))
            if len(body) > self.limit:
                return await JSONResponse({"detail": "payload_too_large"}, 413)(scope, receive, send)
            if not msg.get("more_body"):
                break
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def create_app(
    engine=None,
    origin=None,
    admin_hash=None,
    internal_token=None,
    master_key=None,
    setup_token=None,
    bridge_key_path=None,
):
    engine = engine or make_engine()
    explicit_legacy_admin = admin_hash is not None
    raw_origin = (origin or os.environ.get("WEB_ORIGIN", "http://localhost:18765")).rstrip("/")
    try:
        default_origin = validate_origin(raw_origin)
    except SettingsError as exc:
        raise RuntimeError(exc.code) from None

    # 解析主密钥：生产环境强制要求 FINANCEDESK_MASTER_KEY；显式传入 admin_hash 的编程/测试调用允许使用临时密钥。
    if master_key is not None:
        try:
            crypto = ConfigCrypto(parse_master_key(master_key) if isinstance(master_key, str) else master_key)
        except CryptoError as exc:
            raise RuntimeError(exc.code) from None
    else:
        env_master = os.environ.get("FINANCEDESK_MASTER_KEY", "").strip()
        if env_master:
            try:
                crypto = ConfigCrypto(master_key_from_env())
            except CryptoError as exc:
                raise RuntimeError(exc.code) from None
        elif explicit_legacy_admin:
            crypto = ConfigCrypto.from_raw(generate_master_key())
        else:
            raise RuntimeError("Configure FINANCEDESK_MASTER_KEY (generate with: python -m backend.cli keygen)")

    env_setup_token = (
        setup_token if setup_token is not None else os.environ.get("FINANCEDESK_SETUP_TOKEN", "")
    ).strip()
    if env_setup_token and len(env_setup_token) < 16:
        raise RuntimeError("FINANCEDESK_SETUP_TOKEN must be at least 16 characters")

    resolved_internal_token = resolve_app_bridge_token(internal_token, bridge_file=bridge_key_path)

    if explicit_legacy_admin and not admin_hash.startswith("scrypt:"):
        raise RuntimeError("Configure valid scrypt ADMIN_PASSWORD_HASH")

    settings_store = SettingsStore(engine, crypto, default_origin=default_origin)
    if explicit_legacy_admin:
        settings_store.bootstrap_from_legacy_env(
            {
                "ADMIN_USERNAME": os.environ.get("ADMIN_USERNAME", "admin"),
                "ADMIN_PASSWORD_HASH": admin_hash,
                "WEB_ORIGIN": default_origin,
            }
        )
    else:
        settings_store.bootstrap_from_legacy_env()

    force_origin_raw = os.environ.get("FINANCEDESK_FORCE_ORIGIN", "").strip()
    force_origin = validate_origin(force_origin_raw) if force_origin_raw else None

    backup_manager = BackupManager(engine, settings_store=settings_store)
    monitor = Monitor(engine, backup_manager, settings_store=settings_store)
    ctx = AppContext(
        engine=engine,
        settings_store=settings_store,
        backup_manager=backup_manager,
        monitor=monitor,
        internal_token=resolved_internal_token,
        env_setup_token=env_setup_token,
        force_origin=force_origin,
        login_limiter=LoginLimiter(),
        setup_limiter=LoginLimiter(),
        credential_limiter=LoginLimiter(),
    )

    from .scheduled_reports import ScheduleWorker
    schedules = ScheduleWorker(ctx)
    mcp_gateway_app, mcp_session_manager = build_mcp_gateway(ctx)

    @asynccontextmanager
    async def lifespan(app):
        with engine.connect() as conn:
            conn.execute(select(reports.c.latest_version).limit(1))
        backup_manager.start()
        monitor.start()
        schedules.start()
        from .local_drill import start_scheduler
        stop_rehearsals = start_scheduler(engine)
        try:
            async with mcp_session_manager.run():
                yield
        finally:
            stop_rehearsals()
            schedules.stop()
            monitor.stop()
            backup_manager.stop()
            engine.dispose()

    app = FastAPI(
        title="FinanceDesk",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.ctx = ctx
    app.state.settings_store = settings_store
    app.state.internal_token = resolved_internal_token
    class McpDispatchMiddleware:
        """将 /mcp 与 /mcp/ 请求直接路由至独立鉴权 MCP 网关，避免 307 重定向。"""

        def __init__(self, inner, gateway):
            self.inner = inner
            self.gateway = gateway

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and scope.get("path") in ("/mcp", "/mcp/"):
                return await self.gateway(scope, receive, send)
            return await self.inner(scope, receive, send)

    # 中间件按 LIFO 包裹：LimitBody（最外层 4MB 限制）-> headers（安全响应头）-> McpDispatchMiddleware -> 业务路由
    app.add_middleware(McpDispatchMiddleware, gateway=mcp_gateway_app)

    @app.middleware("http")
    async def headers(request, call_next):
        res = await call_next(request)
        if request.url.path.startswith(("/api/", "/internal/", "/mcp", "/oauth/", "/.well-known/")):
            res.headers["Cache-Control"] = "no-store"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["X-Frame-Options"] = "DENY"
        # no-referrer also suppresses Origin on HTML form POSTs in Chromium.
        # Only the consent page needs an origin, never its query string.
        consent_form = request.method == "GET" and request.url.path == "/oauth/authorize"
        res.headers["Referrer-Policy"] = "origin" if consent_form else "no-referrer"
        return res

    app.add_middleware(LimitBody)

    @app.exception_handler(SettingsError)
    async def settings_error(request, exc):
        return JSONResponse({"detail": exc.code}, exc.status)

    @app.exception_handler(LedgerError)
    async def ledger_error(request, exc):
        return JSONResponse({"detail": exc.code}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if request.url.path == "/internal/v1/reports/publish" and secrets.compare_digest(
            request.headers.get("authorization", "").encode(),
            ("Bearer " + resolved_internal_token).encode(),
        ):
            try:
                raw_tid = request.headers.get("x-mcp-token-id", "").strip()
                tid = int(raw_tid) if raw_tid.isdigit() else None
                tname = None
                with engine.begin() as conn:
                    if tid is not None:
                        tname = conn.execute(select(mcp_tokens.c.name).where(mcp_tokens.c.id == tid)).scalar_one_or_none()
                    conn.execute(
                        insert(logs).values(
                            saved_at=datetime.now(SH).isoformat(),
                            trade_date=log_day(exc.body),
                            status="rejected", is_test=int(test_marker(exc.body)),
                            report_type=log_session(exc.body),
                            error_code="validation_failed",
                            source="mcp",
                            token_id=tid,
                            token_name=tname,
                        )
                    )
            except OperationalError:
                pass
        return JSONResponse(
            {
                "detail": "validation_failed",
                "fields": [{"location": list(e["loc"][:1]), "type": e["type"]} for e in exc.errors()[:20]],
            },
            422,
        )

    app.add_exception_handler(OAuthError, oauth_api.oauth_error)
    app.include_router(oauth_api.router)
    app.include_router(auth_setup.router)
    app.include_router(settings_api.router)
    app.include_router(research_api.router)
    app.include_router(market_api.router)
    app.include_router(schedule_api.router)
    app.include_router(publication_api.router)
    app.include_router(recheck.router)

    dist = Path(os.environ.get("FINANCEDESK_STATIC", "frontend/dist")).resolve()
    app.state.web_dist = dist
    if (dist / "index.html").is_file():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}")
        def frontend(path: str):
            if path.split("/")[0] in ("api", "internal", "healthz", "mcp", "oauth", ".well-known"):
                raise HTTPException(404)
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-store"})

    return app
