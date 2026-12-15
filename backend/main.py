import base64
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request, Response, HTTPException, Depends, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from sqlalchemy import and_, select, insert, delete, desc, func, tuple_, case
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from starlette.staticfiles import StaticFiles

from . import __version__
from .db import make_engine, reports, versions, stock_refs, calendar, sessions, logs
from .schemas import DailyReport, SH
from .crypto import ConfigCrypto, CryptoError, generate_master_key, master_key_from_env, parse_master_key
from .settings import (BackupSettings, SettingsStore, SettingsError, validate_origin, webdav_host_key)
from .portfolio import (TradeInput, VoidInput, LedgerError, add_trade, void_trade,
                        list_trades, portfolio, snapshot_history)
from .archive import publish
from .security import password_hash, verify_password, token_hash, LoginLimiter
from .backup_scheduler import BackupManager
from .webdav_backup import (BackupConfig, BackupError, test_webdav_connection,
                            list_remote_backups, restore_to_file, valid_name)
from .mcp_tokens import (resolve_app_bridge_token, list_tokens, create_token,
                         revoke_token, authorize_token_hash)
from .monitoring import Monitor
from .observations import verify_observations
from .period_reports import build_period_report
from .backtest import (DatasetInput, CSVInput, RunInput, parse_csv, import_dataset,
                       dataset_list, run_backtest, run_list, run_detail)

MAX_BODY = 4 * 1024 * 1024
COOKIE = "financedesk_session"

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
                return await JSONResponse({"detail":"payload_too_large"}, 413)(scope, receive, send)
            if not msg.get("more_body"):
                break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type":"http.request", "body":bytes(body), "more_body":False}
            return await receive()
        await self.app(scope, replay, send)

class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=500)

class SetupInput(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=10, max_length=500)
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    web_origin: str | None = Field(default=None, max_length=300)
    site_name: str = Field(default="FinanceDesk", max_length=64)
    setup_token: str | None = Field(default=None, max_length=200)

class GeneralUpdate(BaseModel):
    site_name: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    web_origin: str | None = Field(default=None, max_length=300)

class AdminUsernameUpdate(BaseModel):
    current_password: str = Field(max_length=500)
    new_username: str = Field(min_length=2, max_length=64)

class AdminPasswordUpdate(BaseModel):
    current_password: str = Field(max_length=500)
    new_password: str = Field(min_length=10, max_length=500)

class BackupSettingsUpdate(BaseModel):
    enabled: bool | None = None
    webdav_url: str | None = Field(default=None, max_length=500)
    webdav_username: str | None = Field(default=None, max_length=200)
    webdav_password: str | None = Field(default=None, max_length=500)
    clear_password: bool = False
    encryption_key: str | None = Field(default=None, max_length=200)
    clear_encryption_key: bool = False
    generate_key: bool = False
    schedule_time: str | None = Field(default=None, max_length=10)
    keep: int | None = None
    timeout: int | None = None

class BackupTestInput(BaseModel):
    webdav_url: str | None = Field(default=None, max_length=500)
    webdav_username: str | None = Field(default=None, max_length=200)
    webdav_password: str | None = Field(default=None, max_length=500)
    timeout: int | None = Field(default=None, ge=5, le=300)

class StageRestoreInput(BaseModel):
    filename: str = Field(min_length=1, max_length=128)

class NotifySettingsUpdate(BaseModel):
    enabled: bool | None = None
    serverchan_sendkey: str | None = Field(default=None, max_length=250)
    clear_serverchan: bool = False
    telegram_bot_token: str | None = Field(default=None, max_length=250)
    telegram_chat_id: str | None = Field(default=None, max_length=64)
    clear_telegram: bool = False
    daily_limit: int | None = None
    events: list[str] | None = None

class MonitorSettingsUpdate(BaseModel):
    enabled: bool | None = None
    report_deadline: str | None = Field(default=None, max_length=10)
    disk_used_pct: int | None = None
    min_free_mib: int | None = None
    rules: dict[str, bool] | None = None

class McpSettingsUpdate(BaseModel):
    enabled: bool | None = None
    public_url: str | None = Field(default=None, max_length=500)

class McpTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)

class McpAuthorizeInput(BaseModel):
    token_hash: str = Field(min_length=64, max_length=64)

class CalendarDay(BaseModel):
    trade_date: date
    is_open: bool


def _trust_proxy_headers() -> bool:
    return os.environ.get("TRUST_PROXY_HEADERS", "0").strip() == "1"


def _trusted_host(request: Request) -> str:
    if _trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.headers.get("host", "").split(",")[0].strip()


def _trusted_scheme(request: Request) -> str:
    if _trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded in ("http", "https"):
            return forwarded
    return request.url.scheme.lower()


def _request_origin(request: Request) -> str:
    """基于可信 Host 与协议推导规范 Origin，避免信任客户端伪造的 Origin/代理头。"""
    proto = _trusted_scheme(request)
    host = _trusted_host(request)
    if proto in ("http", "https") and host:
        return f"{proto}://{host}"
    return "http://localhost:8080"


def create_app(engine=None, origin=None, admin_hash=None, internal_token=None,
               master_key=None, setup_token=None, bridge_key_path=None):
    engine = engine or make_engine()
    explicit_legacy_admin = admin_hash is not None
    raw_origin = (origin or os.environ.get("WEB_ORIGIN", "http://localhost:8080")).rstrip("/")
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

    env_setup_token = (setup_token if setup_token is not None else os.environ.get("FINANCEDESK_SETUP_TOKEN", "")).strip()
    if env_setup_token and len(env_setup_token) < 16:
        raise RuntimeError("FINANCEDESK_SETUP_TOKEN must be at least 16 characters")

    # 内部通信令牌：优先显式参数/旧环境变量；否则自动生成并写入桥接卷供 mcp 容器只读挂载。
    resolved_internal_token = resolve_app_bridge_token(internal_token, bridge_file=bridge_key_path)

    if explicit_legacy_admin and not admin_hash.startswith("scrypt:"):
        raise RuntimeError("Configure valid scrypt ADMIN_PASSWORD_HASH")

    settings_store = SettingsStore(engine, crypto, default_origin=default_origin)
    if explicit_legacy_admin:
        # 兼容既有单测显式传入 admin_hash 的调用方式
        settings_store.bootstrap_from_legacy_env({
            "ADMIN_USERNAME": os.environ.get("ADMIN_USERNAME", "admin"),
            "ADMIN_PASSWORD_HASH": admin_hash,
            "WEB_ORIGIN": default_origin,
        })
    else:
        settings_store.bootstrap_from_legacy_env()

    force_origin_raw = os.environ.get("FINANCEDESK_FORCE_ORIGIN", "").strip()
    force_origin = validate_origin(force_origin_raw) if force_origin_raw else None

    def current_origin() -> str:
        return force_origin or settings_store.snapshot().general.web_origin

    limiter = LoginLimiter()
    setup_limiter = LoginLimiter()

    backup_manager = BackupManager(engine, settings_store=settings_store)
    monitor = Monitor(engine, backup_manager, settings_store=settings_store)

    @asynccontextmanager
    async def lifespan(app):
        with engine.connect() as conn:
            conn.execute(select(reports.c.latest_version).limit(1))
        backup_manager.start()
        monitor.start()
        try:
            yield
        finally:
            monitor.stop()
            backup_manager.stop()
            engine.dispose()
    app = FastAPI(title="FinanceDesk", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings_store = settings_store
    app.state.internal_token = resolved_internal_token
    app.add_middleware(LimitBody)

    @app.middleware("http")
    async def headers(request, call_next):
        res = await call_next(request)
        if request.url.path.startswith(("/api/", "/internal/")):
            res.headers["Cache-Control"] = "no-store"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["X-Frame-Options"] = "DENY"
        res.headers["Referrer-Policy"] = "no-referrer"
        return res

    @app.exception_handler(SettingsError)
    async def settings_error(request, exc):
        return JSONResponse({"detail": exc.code}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        # Log only authenticated internal validation failures; never store body or unknown user fields.
        if request.url.path=="/internal/v1/reports/publish" and secrets.compare_digest(
                request.headers.get("authorization","").encode(),("Bearer "+resolved_internal_token).encode()):
            try:
                raw_tid = request.headers.get("x-mcp-token-id", "").strip()
                tid = int(raw_tid) if raw_tid.isdigit() else None
                tname = None
                with engine.begin() as conn:
                    if tid is not None:
                        from .db import mcp_tokens as mcp_tokens_tbl
                        tname = conn.execute(select(mcp_tokens_tbl.c.name).where(mcp_tokens_tbl.c.id == tid)).scalar_one_or_none()
                    conn.execute(insert(logs).values(saved_at=datetime.now(SH).isoformat(),
                        trade_date="unknown",status="rejected",error_code="validation_failed",source="mcp",
                        token_id=tid,token_name=tname))
            except OperationalError:
                pass
        # Never echo input (reports can contain private holdings).
        return JSONResponse({"detail":"validation_failed",
             # Nested dictionary keys may themselves be private user data.
             "fields":[{"location": list(e["loc"][:1]), "type":e["type"]} for e in exc.errors()[:20]]}, 422)

    def browser_write(request: Request):
        if request.headers.get("origin") != current_origin() or request.headers.get("x-financedesk") != "1":
            raise HTTPException(403, "csrf_rejected")

    def setup_write(request: Request):
        if request.headers.get("x-financedesk") != "1":
            raise HTTPException(403, "csrf_rejected")
        req_origin = request.headers.get("origin", "").strip().rstrip("/")
        if not req_origin:
            raise HTTPException(403, "csrf_rejected")
        # 允许首次初始化时从当前浏览器所在可信 Host 提交（仅 TRUST_PROXY_HEADERS=1 时采信 X-Forwarded-Host）
        try:
            parsed_origin = urlsplit(req_origin)
        except ValueError:
            raise HTTPException(403, "csrf_rejected") from None
        host_header = _trusted_host(request)
        if parsed_origin.scheme not in ("http", "https") or not parsed_origin.netloc or (host_header and parsed_origin.netloc != host_header):
            raise HTTPException(403, "csrf_rejected")

    def require_session(request: Request):
        token = request.cookies.get(COOKIE, "")
        if len(token) > 200 or not token:
            raise HTTPException(401, "login_required")
        with engine.connect() as conn:
            valid = conn.execute(select(sessions.c.expires_at).where(
                sessions.c.token_hash == token_hash(token))).scalar_one_or_none()
        if valid is None or valid <= int(time.time()):
            raise HTTPException(401, "login_required")
        return token

    def require_internal(request: Request):
        if not secrets.compare_digest(request.headers.get("authorization", "").encode(),
                                      ("Bearer " + resolved_internal_token).encode()):
            raise HTTPException(401, "unauthorized")

    @app.get("/healthz")
    def health():
        try:
            with engine.connect() as conn:
                conn.execute(select(reports.c.latest_version).limit(1))
        except Exception:
            return JSONResponse({"status":"unavailable"},503)
        return {"status":"ok"}

    @app.get("/api/v1/setup/status")
    def setup_status(request: Request):
        initialized = settings_store.is_initialized()
        snap = settings_store.snapshot().general
        if initialized:
            return {"initialized": True, "require_setup_token": False, "site_name": snap.site_name}
        return {
            "initialized": False,
            "require_setup_token": bool(env_setup_token),
            "site_name": snap.site_name,
            "detected_origin": _request_origin(request),
        }

    @app.post("/api/v1/setup", dependencies=[Depends(setup_write)])
    def setup_complete(body: SetupInput, request: Request):
        if settings_store.is_initialized():
            raise HTTPException(404, "setup_closed")
        if not setup_limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        if env_setup_token:
            provided = (body.setup_token or "").strip()
            if not secrets.compare_digest(provided.encode(), env_setup_token.encode()):
                raise HTTPException(403, "invalid_setup_token")
        target_origin = body.web_origin or _request_origin(request)
        try:
            info = settings_store.create_initial_admin(
                username=body.username,
                password=body.password,
                timezone_name=body.timezone,
                web_origin=target_origin,
                site_name=body.site_name,
            )
        except SettingsError as exc:
            if exc.code == "already_initialized":
                raise HTTPException(404, "setup_closed") from None
            raise
        return {"success": True, **info}

    @app.post("/api/v1/login", dependencies=[Depends(browser_write)])
    def login(body: Login, response: Response):
        if not limiter.allow():
            raise HTTPException(429, "too_many_attempts")
        admin = settings_store.get_admin()
        if admin is None:
            raise HTTPException(409, "setup_required")
        good = verify_password(body.password, admin["password_hash"])
        if not secrets.compare_digest(body.username.encode(), admin["username"].encode()) or not good:
            raise HTTPException(401, "invalid_credentials")
        token = secrets.token_urlsafe(32)
        with engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.expires_at <= int(time.time())))
            conn.execute(insert(sessions).values(token_hash=token_hash(token),
                         expires_at=int(time.time())+86400))
        secure = current_origin().startswith("https://")
        response.set_cookie(COOKIE, token, httponly=True, secure=secure, samesite="strict",
                            max_age=86400, path="/")
        return {"username": admin["username"], "site_name": settings_store.snapshot().general.site_name}

    @app.get("/api/v1/session")
    def session(_=Depends(require_session)):
        admin = settings_store.get_admin()
        snap = settings_store.snapshot().general
        return {
            "username": admin["username"] if admin else "admin",
            "site_name": snap.site_name,
            "timezone": snap.timezone,
        }

    @app.post("/api/v1/logout", dependencies=[Depends(browser_write)])
    def logout(response: Response, token=Depends(require_session)):
        with engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.token_hash==token_hash(token)))
        secure = current_origin().startswith("https://")
        response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return {"success":True}

    @app.get("/api/v1/settings/general", dependencies=[Depends(require_session)])
    def get_general_settings():
        return settings_store.get_general_public()

    @app.put("/api/v1/settings/general", dependencies=[Depends(require_session), Depends(browser_write)])
    def put_general_settings(body: GeneralUpdate):
        return settings_store.update_general(
            site_name=body.site_name,
            timezone_name=body.timezone,
            web_origin=body.web_origin,
        )

    @app.post("/api/v1/settings/admin/username", dependencies=[Depends(require_session), Depends(browser_write)])
    def change_admin_username(body: AdminUsernameUpdate, response: Response):
        admin = settings_store.get_admin()
        if admin is None or not verify_password(body.current_password, admin["password_hash"]):
            raise HTTPException(401, "invalid_credentials")
        new_user = settings_store.update_admin_username(body.new_username)
        secure = current_origin().startswith("https://")
        response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return {"success": True, "username": new_user, "relogin_required": True}

    @app.post("/api/v1/settings/admin/password", dependencies=[Depends(require_session), Depends(browser_write)])
    def change_admin_password(body: AdminPasswordUpdate, response: Response):
        admin = settings_store.get_admin()
        if admin is None or not verify_password(body.current_password, admin["password_hash"]):
            raise HTTPException(401, "invalid_credentials")
        settings_store.update_admin_password(body.new_password)
        secure = current_origin().startswith("https://")
        response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return {"success": True, "relogin_required": True}

    def persist(body, source, token_id=None, token_name=None):
        try:
            return publish(engine, body, current_origin(), source=source,
                           token_id=token_id, token_name=token_name)
        except OperationalError:
            return JSONResponse({"success":False,"status":"error","error_code":"database_unavailable",
                                 "retryable":True}, 503)

    @app.post("/internal/v1/mcp/authorize", dependencies=[Depends(require_internal)])
    def internal_mcp_authorize(body: McpAuthorizeInput):
        state, info = authorize_token_hash(engine, settings_store, body.token_hash)
        if state == "disabled":
            raise HTTPException(503, "mcp_disabled")
        if state != "ok" or info is None:
            raise HTTPException(401, "unauthorized")
        return {"valid": True, "token_id": info["id"], "token_name": info["name"]}

    @app.post("/internal/v1/reports/publish", dependencies=[Depends(require_internal)])
    def internal_publish(body: DailyReport, request: Request):
        raw_tid = request.headers.get("x-mcp-token-id", "").strip()
        tid = int(raw_tid) if raw_tid.isdigit() else None
        tname = None
        if tid is not None:
            from .db import mcp_tokens as mcp_tokens_tbl
            with engine.connect() as conn:
                tname = conn.execute(select(mcp_tokens_tbl.c.name).where(mcp_tokens_tbl.c.id == tid)).scalar_one_or_none()
        return persist(body, "mcp", token_id=tid, token_name=tname)

    @app.get("/api/v1/settings/mcp", dependencies=[Depends(require_session)])
    def get_mcp_settings():
        return settings_store.get_mcp_public()

    @app.put("/api/v1/settings/mcp", dependencies=[Depends(require_session), Depends(browser_write)])
    def put_mcp_settings(body: McpSettingsUpdate):
        return settings_store.update_mcp(enabled=body.enabled, public_url=body.public_url)

    @app.get("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session)])
    def get_mcp_tokens():
        return list_tokens(engine)

    @app.post("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session), Depends(browser_write)])
    def post_mcp_token(body: McpTokenCreate):
        return create_token(engine, body.name)

    @app.post("/api/v1/settings/mcp/tokens/{token_id}/revoke", dependencies=[Depends(require_session), Depends(browser_write)])
    def post_mcp_token_revoke(token_id: int):
        return revoke_token(engine, token_id)

    @app.post("/api/v1/settings/mcp/test", dependencies=[Depends(require_session), Depends(browser_write)])
    def test_mcp_connection():
        import httpx
        mcp_url = os.environ.get("MCP_INTERNAL_URL", "http://mcp:8001/mcp").strip()
        try:
            with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
                res = client.post(mcp_url, json={}, headers={"Content-Type": "application/json"})
            if res.status_code in (401, 503):
                return {
                    "ok": True,
                    "reachable": True,
                    "mcp_enabled": settings_store.snapshot().mcp.enabled,
                    "status_code": res.status_code,
                    "note": "独立 MCP 容器连接正常且鉴权拦截生效。" if res.status_code == 401 else "MCP 容器可达，当前服务处于停用状态。",
                }
            raise HTTPException(502, f"mcp_unexpected_http_{res.status_code}")
        except httpx.HTTPError:
            raise HTTPException(502, "mcp_unreachable") from None

    @app.post("/api/v1/reports/import", dependencies=[Depends(require_session), Depends(browser_write)])
    def import_report(body: DailyReport):
        return persist(body,"manual")

    @app.get("/api/v1/reports", dependencies=[Depends(require_session)])
    def list_reports(limit: int=Query(100, ge=1, le=200), offset: int=Query(0, ge=0),
                     start_date: date | None=None, end_date: date | None=None):
        if start_date and end_date and start_date>end_date:
            raise HTTPException(422,"invalid_date_range")
        stmt=select(reports).where(reports.c.report_type=="daily_market")
        if start_date:
            stmt=stmt.where(reports.c.trade_date>=start_date.isoformat())
        if end_date:
            stmt=stmt.where(reports.c.trade_date<=end_date.isoformat())
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt.order_by(
                reports.c.trade_date.desc()).limit(limit).offset(offset)).mappings()]

    @app.get("/api/v1/reports/{day}", dependencies=[Depends(require_session)])
    def report_detail(day: date, version: int | None=Query(None, ge=1)):
        with engine.connect() as conn:
            current=conn.execute(select(reports.c.latest_version).where(
                reports.c.trade_date==day.isoformat(),reports.c.report_type=="daily_market")).scalar_one_or_none()
            if current is None:
                raise HTTPException(404,"report_not_found")
            row=conn.execute(select(versions).where(
                versions.c.trade_date==day.isoformat(),versions.c.report_type=="daily_market",
                versions.c.version==(version or current))).mappings().one_or_none()
            if row is None:
                raise HTTPException(404,"version_not_found")
            history=conn.execute(select(versions.c.version, versions.c.saved_at).where(
                versions.c.trade_date==day.isoformat(),versions.c.report_type=="daily_market"
            ).order_by(versions.c.version.desc())).mappings().all()
            return {"version":row["version"],"latest_version":current,"saved_at":row["saved_at"],
                    "history":[dict(h) for h in history],"report":json.loads(row["payload"])}

    @app.get("/api/v1/stocks", dependencies=[Depends(require_session)])
    def stocks(q: str=Query(min_length=1,max_length=50),limit: int=Query(50,ge=1,le=100)):
        join=stock_refs.join(reports,and_(stock_refs.c.trade_date==reports.c.trade_date,
             stock_refs.c.report_type==reports.c.report_type,stock_refs.c.version==reports.c.latest_version))
        # One result per security, even if historical names differ.
        ranked=select(stock_refs.c.market,stock_refs.c.code,stock_refs.c.name,
            func.row_number().over(partition_by=(stock_refs.c.market,stock_refs.c.code),
                order_by=(case((stock_refs.c.name=="",1),else_=0),
                          stock_refs.c.trade_date.desc(),stock_refs.c.section,
                          stock_refs.c.row_index)).label("rank")
            ).select_from(join).where(stock_refs.c.code.contains(q,autoescape=True) |
                                     stock_refs.c.name.contains(q,autoescape=True)).subquery()
        with engine.connect() as conn:
            rows=conn.execute(select(ranked.c.market,ranked.c.code,ranked.c.name)
                .where(ranked.c.rank==1).order_by(case((ranked.c.code==q,0),else_=1),
                    ranked.c.market,ranked.c.code).limit(limit)).mappings()
            return [dict(r) for r in rows]

    @app.get("/api/v1/stocks/{market}/{code}", dependencies=[Depends(require_session)])
    def stock_detail(market: str,code: str,limit: int=Query(200,ge=1,le=500),offset: int=Query(0,ge=0)):
        if market not in ("SH","SZ","BJ") or len(code)!=6 or not code.isascii() or not code.isdigit():
            raise HTTPException(400,"invalid_symbol")
        join=stock_refs.join(reports,and_(stock_refs.c.trade_date==reports.c.trade_date,
             stock_refs.c.report_type==reports.c.report_type,stock_refs.c.version==reports.c.latest_version)
            )
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            rows=conn.execute(select(stock_refs.c.trade_date,stock_refs.c.report_type,
                stock_refs.c.section,stock_refs.c.row_index,stock_refs.c.version)
                .select_from(join).where(stock_refs.c.market==market,stock_refs.c.code==code)
                .order_by(stock_refs.c.trade_date.desc(),stock_refs.c.section,stock_refs.c.row_index)
                .limit(limit).offset(offset)).mappings().all()
            keys=list(dict.fromkeys((r["trade_date"],r["report_type"],r["version"]) for r in rows))
            payloads={}
            # Fetch and deserialize each report exactly once, with bounded SQL parameters.
            for i in range(0,len(keys),100):
                for row in conn.execute(select(versions.c.trade_date,versions.c.report_type,
                        versions.c.version,versions.c.payload).where(tuple_(
                        versions.c.trade_date,versions.c.report_type,versions.c.version
                        ).in_(keys[i:i+100]))).mappings():
                    payloads[(row["trade_date"],row["report_type"],row["version"])]=json.loads(row["payload"])
            result=[]
            for r in rows:
                payload=payloads[(r["trade_date"],r["report_type"],r["version"])]
                result.append({"trade_date":r["trade_date"],"section":r["section"],"version":r["version"],
                    "quality":payload["data_quality"][r["section"]],
                    "data":payload[r["section"]][r["row_index"]]})
            return result

    @app.get("/api/v1/publish-logs", dependencies=[Depends(require_session)])
    def publish_logs(limit: int=Query(100,ge=1,le=200)):
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(logs).order_by(logs.c.id.desc()).limit(limit)).mappings()]

    @app.get("/api/v1/calendar", dependencies=[Depends(require_session)])
    def read_calendar(year: int | None=Query(None,ge=1990,le=2100)):
        year=year or datetime.now(SH).year
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(calendar).where(
                calendar.c.trade_date.startswith(str(year))).order_by(calendar.c.trade_date)).mappings()]

    @app.post("/api/v1/calendar", dependencies=[Depends(require_session),Depends(browser_write)])
    def write_calendar(days: list[CalendarDay]):
        if not days or len(days)>2000 or len({d.trade_date for d in days})!=len(days):
            raise HTTPException(422,"invalid_calendar")
        with engine.begin() as conn:
            for day in days:
                stmt=sqlite_insert(calendar).values(trade_date=day.trade_date.isoformat(),is_open=int(day.is_open))
                conn.execute(stmt.on_conflict_do_update(index_elements=[calendar.c.trade_date],
                             set_={"is_open":stmt.excluded.is_open}))
        return {"success":True,"count":len(days)}

    @app.get("/api/v1/backups", dependencies=[Depends(require_session)])
    def backup_status():
        return backup_manager.status()

    @app.post("/api/v1/backups/run", dependencies=[Depends(require_session),Depends(browser_write)])
    def run_backup():
        accepted, code = backup_manager.request()
        if not accepted:
            raise HTTPException(409, code)
        return {"success":True,"status":"queued"}

    def _staging_root() -> Path:
        root = Path(os.environ.get("FINANCEDESK_BACKUPS_DIR", "/backups")).resolve() / "staging"
        if not root.parent.exists():
            root = Path(engine.url.database).resolve().parent / "staging"
        return root

    def _effective_webdav_config(override: BackupTestInput | None = None, require_key: bool = True) -> BackupConfig:
        saved = settings_store.snapshot().backup
        url = (override.webdav_url if override and override.webdav_url is not None else saved.webdav_url).strip()
        user = (override.webdav_username if override and override.webdav_username is not None else saved.webdav_username).strip()
        if override and override.webdav_password is not None:
            pw = override.webdav_password
        else:
            # 严禁将已保存的密码发送至不同的目标主机/端口，防止凭据外泄
            old_host = webdav_host_key(saved.webdav_url)
            new_host = webdav_host_key(url)
            if saved.webdav_password and new_host is not None and old_host is not None and new_host != old_host:
                raise BackupError("webdav_password_required_for_new_host")
            pw = saved.webdav_password
        timeout = override.timeout if override and override.timeout is not None else saved.timeout
        if saved.encryption_key:
            key_str = saved.encryption_key
        elif require_key:
            key_str = ""
        else:
            # 仅测试 WebDAV 连通性时允许尚未生成加密密钥，使用临时占位 32 字节密钥构造 WebDAV 客户端
            key_str = base64.urlsafe_b64encode(b"\x00" * 32).decode("ascii")
        probe = BackupSettings(
            enabled=True,
            webdav_url=url,
            webdav_username=user,
            webdav_password=pw,
            encryption_key=key_str,
            schedule_time=saved.schedule_time,
            keep=saved.keep,
            timeout=timeout,
        )
        return BackupConfig.from_settings(probe)

    @app.get("/api/v1/settings/backup", dependencies=[Depends(require_session)])
    def get_backup_settings():
        return settings_store.get_backup_public()

    @app.put("/api/v1/settings/backup", dependencies=[Depends(require_session), Depends(browser_write)])
    def put_backup_settings(body: BackupSettingsUpdate):
        return settings_store.update_backup(
            enabled=body.enabled,
            webdav_url=body.webdav_url,
            webdav_username=body.webdav_username,
            webdav_password=body.webdav_password,
            clear_password=body.clear_password,
            encryption_key=body.encryption_key,
            clear_encryption_key=body.clear_encryption_key,
            generate_key=body.generate_key,
            schedule_time=body.schedule_time,
            keep=body.keep,
            timeout=body.timeout,
        )

    @app.post("/api/v1/settings/backup/test", dependencies=[Depends(require_session), Depends(browser_write)])
    def test_backup_settings(body: BackupTestInput | None = None):
        try:
            cfg = _effective_webdav_config(body, require_key=False)
            return test_webdav_connection(cfg)
        except BackupError as exc:
            status = 422 if exc.code in ("invalid_webdav_config", "webdav_password_required_for_new_host") else 502
            raise HTTPException(status, exc.code) from None

    @app.get("/api/v1/backups/remote", dependencies=[Depends(require_session)])
    def backup_remote_list():
        try:
            cfg = _effective_webdav_config(require_key=False)
            return {"files": list_remote_backups(cfg)}
        except BackupError as exc:
            raise HTTPException(409 if exc.code == "invalid_webdav_config" else 502, exc.code) from None

    @app.post("/api/v1/backups/stage-restore", dependencies=[Depends(require_session), Depends(browser_write)])
    def backup_stage_restore(body: StageRestoreInput):
        if not valid_name(body.filename):
            raise HTTPException(422, "invalid_backup_name")
        try:
            cfg = _effective_webdav_config(require_key=True)
            staging_root = _staging_root()
            try:
                tz = ZoneInfo(settings_store.snapshot().general.timezone)
            except Exception:
                tz = SH
            ts = datetime.now(tz).strftime("%Y%m%d-%H%M%S")
            stem = body.filename.removesuffix(".sqlite3.enc")
            target = staging_root / f"{stem}-restored-{ts}.sqlite3"
            restore_to_file(cfg, body.filename, target)
            # 仅保留本次最新暂存副本，避免在磁盘堆积多份明文 SQLite 档案
            removed = 0
            if staging_root.is_dir():
                for old in staging_root.glob("*-restored-*.sqlite3"):
                    if old.resolve() != target.resolve():
                        old.unlink(missing_ok=True)
                        removed += 1
            return {
                "success": True,
                "filename": body.filename,
                "staged_path": str(target),
                "cleaned_previous": removed,
                "note": "已解密并通过 SQLite 完整性、外键及版本校验。请停止容器后将该文件替换 /data/financedesk.sqlite3 并重启完成恢复；恢复完毕建议清理暂存文件。",
            }
        except BackupError as exc:
            status = 409 if exc.code in ("invalid_webdav_config", "restore_target_exists_or_live") else 502
            if exc.code in ("backup_authentication_failed", "invalid_backup_format", "database_integrity_failed", "unsupported_backup_schema"):
                status = 422
            raise HTTPException(status, exc.code) from None

    @app.post("/api/v1/backups/staging/clear", dependencies=[Depends(require_session), Depends(browser_write)])
    def backup_staging_clear():
        staging_root = _staging_root()
        removed = 0
        if staging_root.is_dir():
            for f in staging_root.glob("*-restored-*.sqlite3"):
                f.unlink(missing_ok=True)
                removed += 1
        return {"success": True, "removed": removed}

    @app.exception_handler(LedgerError)
    async def ledger_error(request, exc):
        return JSONResponse({"detail":exc.code},exc.status)

    @app.get("/api/v1/trades", dependencies=[Depends(require_session)])
    def trade_list(limit: int=Query(50,ge=1,le=200), offset: int=Query(0,ge=0),
                   market: str | None=None, code: str | None=None, include_voided: bool=True):
        symbol=None
        if market is not None or code is not None:
            if market not in ("SH","SZ","BJ") or not code or len(code)!=6 or not code.isascii() or not code.isdigit():
                raise HTTPException(422,"invalid_symbol")
            symbol=(market,code)
        return list_trades(engine,limit,offset,symbol,include_voided)

    @app.post("/api/v1/trades", dependencies=[Depends(require_session),Depends(browser_write)])
    def trade_create(body: TradeInput):
        return add_trade(engine,body)

    @app.post("/api/v1/trades/{trade_id}/void", dependencies=[Depends(require_session),Depends(browser_write)])
    def trade_void(trade_id: int, body: VoidInput):
        return void_trade(engine,trade_id,body.reason)

    @app.get("/api/v1/portfolio/ledger", dependencies=[Depends(require_session)])
    def ledger_view(as_of: date | None=None, report_version: int | None=Query(None,ge=1)):
        day=as_of or datetime.now(SH).date()
        if day>datetime.now(SH).date():
            raise HTTPException(422,"future_date")
        return portfolio(engine,day.isoformat(),report_version)

    @app.get("/api/v1/portfolio/history", dependencies=[Depends(require_session)])
    def portfolio_history(limit: int=Query(200,ge=1,le=1000), through: date | None=None):
        return snapshot_history(engine,limit,through.isoformat() if through else None)

    @app.get("/api/v1/observations/verify", dependencies=[Depends(require_session)])
    def observation_verification(start_date: date, end_date: date, kind: str="watch",
                                 as_of: date | None=None, limit: int=Query(30,ge=1,le=100),
                                 offset: int=Query(0,ge=0,le=50000),
                                 market: str | None=None, code: str | None=None):
        symbol=None
        if market is not None or code is not None:
            if market not in ("SH","SZ","BJ") or not code or len(code)!=6 or not code.isascii() or not code.isdigit():
                raise HTTPException(422,"invalid_symbol")
            symbol=(market,code)
        return verify_observations(engine,start_date,end_date,as_of or datetime.now(SH).date(),
                                   kind,limit,offset,symbol)

    @app.get("/api/v1/period-reports", dependencies=[Depends(require_session)])
    def period_reports(kind: str="week", anchor: date | None=None):
        return build_period_report(engine,kind,anchor or datetime.now(SH).date())

    @app.get("/api/v1/backtests/datasets", dependencies=[Depends(require_session)])
    def backtest_datasets(limit: int=Query(50,ge=1,le=100), offset: int=Query(0,ge=0)):
        return dataset_list(engine,limit,offset)

    @app.post("/api/v1/backtests/datasets", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_import(body: DatasetInput):
        return import_dataset(engine,body)

    @app.post("/api/v1/backtests/datasets/csv", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_import_csv(body: CSVInput):
        return import_dataset(engine,parse_csv(body))

    @app.get("/api/v1/backtests/runs", dependencies=[Depends(require_session)])
    def backtest_history(limit: int=Query(30,ge=1,le=100), offset: int=Query(0,ge=0)):
        return run_list(engine,limit,offset)

    @app.post("/api/v1/backtests/runs", dependencies=[Depends(require_session),Depends(browser_write)])
    def backtest_create(body: RunInput):
        return run_backtest(engine,body)

    @app.get("/api/v1/backtests/runs/{identity}", dependencies=[Depends(require_session)])
    def backtest_detail(identity: str):
        if len(identity)!=64 or any(c not in "0123456789abcdef" for c in identity):
            raise HTTPException(422,"invalid_backtest_id")
        return run_detail(engine,identity)

    @app.get("/api/v1/monitor", dependencies=[Depends(require_session)])
    def monitor_status():
        return monitor.status()

    @app.post("/api/v1/monitor/test/{channel}", dependencies=[Depends(require_session),Depends(browser_write)])
    def monitor_test(channel: str):
        return monitor.request_test(channel)

    @app.get("/api/v1/settings/notifications", dependencies=[Depends(require_session)])
    def get_notify_settings():
        return settings_store.get_notify_public()

    @app.put("/api/v1/settings/notifications", dependencies=[Depends(require_session), Depends(browser_write)])
    def put_notify_settings(body: NotifySettingsUpdate):
        return settings_store.update_notify(
            enabled=body.enabled,
            serverchan_sendkey=body.serverchan_sendkey,
            clear_serverchan=body.clear_serverchan,
            telegram_bot_token=body.telegram_bot_token,
            telegram_chat_id=body.telegram_chat_id,
            clear_telegram=body.clear_telegram,
            daily_limit=body.daily_limit,
            events=body.events,
        )

    @app.get("/api/v1/settings/monitor", dependencies=[Depends(require_session)])
    def get_monitor_settings():
        return settings_store.get_monitor_public()

    @app.put("/api/v1/settings/monitor", dependencies=[Depends(require_session), Depends(browser_write)])
    def put_monitor_settings(body: MonitorSettingsUpdate):
        return settings_store.update_monitor(
            enabled=body.enabled,
            report_deadline=body.report_deadline,
            disk_used_pct=body.disk_used_pct,
            min_free_mib=body.min_free_mib,
            rules=body.rules,
        )

    dist=Path(os.environ.get("FINANCEDESK_STATIC","frontend/dist")).resolve()
    if (dist/"index.html").is_file():
        if (dist/"assets").is_dir():
            app.mount("/assets",StaticFiles(directory=dist/"assets"),name="assets")
        @app.get("/{path:path}")
        def frontend(path:str):
            if path.split("/")[0] in ("api","internal","healthz"):
                raise HTTPException(404)
            return FileResponse(dist/"index.html", headers={"Cache-Control":"no-cache"})
    return app
