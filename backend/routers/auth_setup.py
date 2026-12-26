"""健康检查、首次安装向导与会话认证路由。"""
import os
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select

from .. import __version__
from ..db import reports, sessions
from ..deployment import identity, maintenance
from ..release_check import latest
from ..security import token_hash, verify_password
from ..settings import SettingsError
from .deps import (
    COOKIE,
    AppContext,
    browser_write,
    client_key,
    get_ctx,
    is_secure_request,
    request_origin,
    require_session,
    setup_write,
)

router = APIRouter()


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


@router.get("/healthz")
def health(ctx: AppContext = Depends(get_ctx)):
    try:
        with ctx.engine.connect() as conn:
            conn.execute(select(reports.c.latest_version).limit(1))
    except Exception:
        return JSONResponse({"status": "unavailable"}, 503)
    return {"status": "ok"}


@router.get("/api/v1/runtime", dependencies=[Depends(require_session)])
def runtime(request: Request, details: bool = False, ctx: AppContext = Depends(get_ctx)):
    """Keep the original one-field response for older clients."""
    if not details:
        return {"version": __version__}
    return {**identity(request.app.state.web_dist), **maintenance(ctx)}


@router.post("/api/v1/runtime/release", dependencies=[Depends(require_session), Depends(browser_write)])
def check_release():
    return latest()


def _open_setup_allowed() -> bool:
    return os.environ.get("FINANCEDESK_ALLOW_OPEN_SETUP", "0").strip() == "1"


@router.get("/api/v1/setup/status")
def setup_status(request: Request, ctx: AppContext = Depends(get_ctx)):
    initialized = ctx.settings_store.is_initialized()
    snap = ctx.settings_store.snapshot().general
    if initialized:
        return {"initialized": True, "require_setup_token": False, "site_name": snap.site_name}
    return {
        "initialized": False,
        "require_setup_token": bool(ctx.env_setup_token) or not _open_setup_allowed(),
        "site_name": snap.site_name,
        "detected_origin": request_origin(request),
    }


@router.post("/api/v1/setup", dependencies=[Depends(setup_write)])
def setup_complete(body: SetupInput, request: Request, ctx: AppContext = Depends(get_ctx)):
    if ctx.settings_store.is_initialized():
        raise HTTPException(404, "setup_closed")
    if not ctx.setup_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    require_code = bool(ctx.env_setup_token) or not _open_setup_allowed()
    if require_code:
        expected = ctx.env_setup_token or ctx.settings_store.get_setup_code()
        provided = (body.setup_token or "").strip()
        if not provided or not secrets.compare_digest(provided.encode(), expected.encode()):
            raise HTTPException(403, "invalid_setup_token")
    target_origin = body.web_origin or request_origin(request)
    try:
        info = ctx.settings_store.create_initial_admin(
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


@router.post("/api/v1/login", dependencies=[Depends(browser_write)])
def login(body: Login, request: Request, response: Response, ctx: AppContext = Depends(get_ctx)):
    if not ctx.login_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    admin = ctx.settings_store.get_admin()
    if admin is None:
        raise HTTPException(409, "setup_required")
    good = verify_password(body.password, admin["password_hash"])
    if not secrets.compare_digest(body.username.encode(), admin["username"].encode()) or not good:
        raise HTTPException(401, "invalid_credentials")
    token = secrets.token_urlsafe(32)
    with ctx.engine.begin() as conn:
        conn.execute(delete(sessions).where(sessions.c.expires_at <= int(time.time())))
        conn.execute(insert(sessions).values(token_hash=token_hash(token), expires_at=int(time.time()) + 86400))
    secure = is_secure_request(request)
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=86400,
        path="/",
    )
    return {"username": admin["username"], "site_name": ctx.settings_store.snapshot().general.site_name}


@router.get("/api/v1/session")
def session(_=Depends(require_session), ctx: AppContext = Depends(get_ctx)):
    admin = ctx.settings_store.get_admin()
    snap = ctx.settings_store.snapshot().general
    return {
        "username": admin["username"] if admin else "admin",
        "site_name": snap.site_name,
        "timezone": snap.timezone,
    }


@router.post("/api/v1/logout", dependencies=[Depends(browser_write)])
def logout(request: Request, response: Response, token=Depends(require_session), ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.begin() as conn:
        conn.execute(delete(sessions).where(sessions.c.token_hash == token_hash(token)))
    secure = is_secure_request(request)
    response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
    return {"success": True}
