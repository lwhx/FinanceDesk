"""系统配置中心、管理员凭证、MCP 管理、WebDAV 备份与系统监控路由。"""
import base64
from typing import Literal

import tempfile
from .. import local_drill
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StrictBool

from .. import admin_history, report_notifications
from ..mcp_permissions import SCOPES
from ..mcp_tokens import active_count as count_active_tokens, edit_token, create_token, list_tokens, revoke_token
from ..schemas import SH
from ..security import verify_password
from ..settings import BackupSettings, webdav_host_key
from ..webdav_backup import BackupConfig, BackupError, restore_to_file, valid_name
from .deps import (
    COOKIE,
    AppContext,
    browser_write,
    client_key,
    get_ctx,
    is_secure_request,
    require_session,
)

router = APIRouter()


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
    revision: str | None = Field(default=None, min_length=1, max_length=64)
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


class BackupRun(BaseModel):
    revision: str | None = Field(default=None, min_length=1, max_length=64)


class BackupTestInput(BaseModel):
    webdav_url: str | None = Field(default=None, max_length=500)
    webdav_username: str | None = Field(default=None, max_length=200)
    webdav_password: str | None = Field(default=None, max_length=500)
    timeout: int | None = Field(default=None, ge=5, le=300)


class StageRestoreInput(BaseModel):
    filename: str = Field(min_length=1, max_length=128)


class NotifySettingsUpdate(BaseModel):
    revision: str | None = Field(default=None, min_length=1, max_length=64)
    impact_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    enabled: bool | None = None
    serverchan_sendkey: str | None = Field(default=None, max_length=250)
    clear_serverchan: bool = False
    telegram_bot_token: str | None = Field(default=None, max_length=250)
    telegram_chat_id: str | None = Field(default=None, max_length=64)
    clear_telegram: bool = False
    daily_limit: int | None = None
    events: list[str] | None = None
    report_sessions: list[str] | None = Field(default=None, max_length=3)
    report_updates: StrictBool | None = None
    report_excerpt: StrictBool | None = None


class MonitorSettingsUpdate(BaseModel):
    revision: str | None = Field(default=None, min_length=1, max_length=64)
    enabled: bool | None = None
    report_deadline: str | None = Field(default=None, max_length=10)
    pre_market_deadline: str | None = Field(default=None, max_length=10)
    intraday_deadline: str | None = Field(default=None, max_length=10)
    disk_used_pct: int | None = None
    min_free_mib: int | None = None
    rules: dict[str, bool] | None = None


class McpSettingsUpdate(BaseModel):
    enabled: bool | None = None
    public_url: str | None = Field(default=None, max_length=500)


class McpTokenCreate(BaseModel):
    scopes: list[str] | None = Field(default=None, max_length=len(SCOPES))
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)
    current_password: str = Field(max_length=500)


class McpTokenEdit(BaseModel, extra="forbid"):
    revision: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(min_length=1, max_length=len(SCOPES))
    status: Literal["active", "paused"]
    expires_at: str | None = Field(max_length=64)
    current_password: str = Field(max_length=500)


def _staging_root(ctx: AppContext) -> Path:
    root = Path(os.environ.get("FINANCEDESK_BACKUPS_DIR", "/backups")).resolve() / "staging"
    if not root.parent.exists():
        root = Path(ctx.engine.url.database).resolve().parent / "staging"
    return root


def _effective_webdav_config(
    ctx: AppContext,
    override: BackupTestInput | None = None,
    require_key: bool = True,
) -> BackupConfig:
    saved = ctx.settings_store.snapshot().backup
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


@router.get("/api/v1/settings/general", dependencies=[Depends(require_session)])
def get_general_settings(ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.get_general_public()


@router.put("/api/v1/settings/general", dependencies=[Depends(require_session), Depends(browser_write)])
def put_general_settings(body: GeneralUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_general(
        site_name=body.site_name,
        timezone_name=body.timezone,
        web_origin=body.web_origin,
    )


@router.post("/api/v1/settings/admin/username", dependencies=[Depends(require_session), Depends(browser_write)])
def change_admin_username(
    body: AdminUsernameUpdate,
    request: Request,
    response: Response,
    ctx: AppContext = Depends(get_ctx),
):
    if not ctx.credential_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    admin = ctx.settings_store.get_admin()
    if admin is None or not verify_password(body.current_password, admin["password_hash"]):
        raise HTTPException(401, "invalid_credentials")
    new_user = ctx.settings_store.update_admin_username(body.new_username)
    secure = is_secure_request(request)
    response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
    return {"success": True, "username": new_user, "relogin_required": True}


@router.post("/api/v1/settings/admin/password", dependencies=[Depends(require_session), Depends(browser_write)])
def change_admin_password(
    body: AdminPasswordUpdate,
    request: Request,
    response: Response,
    ctx: AppContext = Depends(get_ctx),
):
    if not ctx.credential_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    admin = ctx.settings_store.get_admin()
    if admin is None or not verify_password(body.current_password, admin["password_hash"]):
        raise HTTPException(401, "invalid_credentials")
    ctx.settings_store.update_admin_password(body.new_password)
    secure = is_secure_request(request)
    response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
    return {"success": True, "relogin_required": True}


@router.get("/api/v1/settings/mcp", dependencies=[Depends(require_session)])
def get_mcp_settings(ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.get_mcp_public()


@router.put("/api/v1/settings/mcp", dependencies=[Depends(require_session), Depends(browser_write)])
def put_mcp_settings(body: McpSettingsUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_mcp(enabled=body.enabled, public_url=body.public_url)


@router.get("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session)])
def get_mcp_tokens(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AppContext = Depends(get_ctx),
):
    return list_tokens(ctx.engine, limit=limit, offset=offset)


@router.post("/api/v1/settings/mcp/tokens", dependencies=[Depends(require_session), Depends(browser_write)])
def post_mcp_token(body: McpTokenCreate, request: Request, ctx: AppContext = Depends(get_ctx)):
    _verify_token_admin(ctx, request, body.current_password)
    return create_token(ctx.engine, body.name, expires_in_days=body.expires_in_days, scopes=body.scopes)


def _verify_token_admin(ctx, request, password):
    if not ctx.credential_limiter.allow(client_key(request)):
        raise HTTPException(429, "too_many_attempts")
    admin = ctx.settings_store.get_admin()
    if admin is None or not verify_password(password, admin["password_hash"]):
        raise HTTPException(403, "invalid_current_password")


@router.put("/api/v1/settings/mcp/tokens/{token_id}", dependencies=[Depends(require_session), Depends(browser_write)])
def update_token(token_id: int, body: McpTokenEdit, request: Request, ctx: AppContext = Depends(get_ctx)):
    _verify_token_admin(ctx, request, body.current_password)
    return edit_token(ctx.engine, token_id, **body.model_dump(exclude={"current_password"}))


@router.get("/api/v1/settings/mcp/tokens/{token_id}/history", dependencies=[Depends(require_session)])
def token_history(token_id: int, ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return admin_history.recent(conn, f"bearer.{token_id}")


@router.post("/api/v1/settings/mcp/tokens/{token_id}/revoke", dependencies=[Depends(require_session), Depends(browser_write)])
def post_mcp_token_revoke(token_id: int, ctx: AppContext = Depends(get_ctx)):
    return revoke_token(ctx.engine, token_id)


@router.get("/api/v1/settings/mcp/catalog", dependencies=[Depends(require_session)])
async def mcp_catalog(ctx: AppContext = Depends(get_ctx)):
    from starlette.concurrency import run_in_threadpool

    def observations():
        with ctx.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            return {"usage": ctx.usage.snapshot(conn), "protocol_history": admin_history.recent(conn, "protocol")}

    cfg = ctx.settings_store.snapshot()
    rule = "credential_deadline"
    reminders = {"monitor": bool(cfg.mcp.enabled and cfg.monitor.enabled and cfg.monitor.rules.get(rule)),
                 "subscribed": cfg.notify.enabled and rule in cfg.notify.events}
    return {**await ctx.mcp_diagnostics(), "last_preview": ctx.last_preview, "reminders": reminders,
            **await run_in_threadpool(observations)}


@router.post("/api/v1/settings/mcp/test", dependencies=[Depends(require_session), Depends(browser_write)])
def test_mcp_connection(ctx: AppContext = Depends(get_ctx)):
    enabled = ctx.settings_store.snapshot().mcp.enabled
    with ctx.engine.connect() as conn:
        active_count = count_active_tokens(conn)
    endpoint = ctx.settings_store.snapshot().mcp.public_url or (ctx.current_origin() + "/mcp")
    return {
        "ok": True,
        "reachable": True,
        "mcp_enabled": enabled,
        "active_tokens": active_count,
        "endpoint": endpoint,
        "status_code": 200 if enabled else 503,
        "note": (
            f"内嵌 MCP 网关就绪（路径 {endpoint}），当前有 {active_count} 个有效令牌。"
            if enabled
            else "内嵌 MCP 网关运行中，当前处于停用状态（外部请求将返回 503）。"
        ),
    }


def local_snapshots(root=Path("/backups"), *, live=None, identify=False):
    """Only metadata of nonempty, regular CLI snapshot candidates. Never follow links."""
    try:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            count = 0
            newest = None
            for name, meta in local_drill.candidates(directory, live):
                count += 1
                if newest is None or (meta.st_mtime_ns, name) > newest[:2]:
                    newest = (meta.st_mtime_ns, name, meta)
            result = {"count": count, "latest": int(newest[2].st_mtime) if newest else None}
            if identify and newest:
                _, name, meta = newest
                if local_drill.in_use(directory, name):
                    result["blocked"] = "snapshot_in_use"
                else:
                    result["snapshot"] = local_drill.snapshot_id(meta)
            return result
        finally:
            os.close(directory)
    except OSError:
        return None


@router.post("/api/v1/backups/local-drill", dependencies=[Depends(require_session), Depends(browser_write)])
def local_drill_check(ctx: AppContext = Depends(get_ctx)):
    entry = local_drill.record(ctx.engine)
    if not entry["verified"]:
        raise HTTPException(409, entry["code"])
    return entry


@router.get("/api/v1/backups/readiness", dependencies=[Depends(require_session)])
def backup_readiness(ctx: AppContext = Depends(get_ctx)):
    status = ctx.backup_manager.status()
    with ctx.engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        policy = local_drill.policy(conn)
        local_history = admin_history.recent(conn, "local_restore")
        now = datetime.now(SH)
        local_schedule = local_drill.schedule(policy["interval"], local_history, admin_history.recent(conn, "local_claim"), now)
        drills = admin_history.drills(conn, datetime.now(SH))
    drill = next((item for item in drills["entries"] if item["current"]), None)
    run = next((row for row in status["runs"] if row["current_target"] and row["status"] != "running"), None)
    return {"local": local_snapshots(local_drill.ROOT, live=ctx.engine.url.database, identify=True),
            "checked_at": now.isoformat(), "local_schedule": local_schedule,
            "policy": policy, "local_history": local_history, "configured": status["configured"], "scheduled": status["enabled"],
            "verified": status["target_verified"], "last_run": run["status"] if run else None,
            "restored": drills["last_verified"], "due": drills["due"],
            "failed": bool(drill and not drill["verified"])}


@router.get("/api/v1/backups", dependencies=[Depends(require_session)])
def backup_status(ctx: AppContext = Depends(get_ctx)):
    return ctx.backup_manager.status()


@router.post("/api/v1/backups/run", dependencies=[Depends(require_session), Depends(browser_write)])
def run_backup(body: BackupRun | None = None, ctx: AppContext = Depends(get_ctx)):
    accepted, code = ctx.backup_manager.request(body.revision if body else None)
    if not accepted:
        raise HTTPException(409, code)
    return {"success": True, "status": "queued"}


@router.get("/api/v1/settings/backup", dependencies=[Depends(require_session)])
def get_backup_settings(ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.get_backup_public()


@router.put("/api/v1/settings/backup", dependencies=[Depends(require_session), Depends(browser_write)])
def put_backup_settings(body: BackupSettingsUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_backup(
        revision=body.revision,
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


@router.post("/api/v1/settings/backup/test", dependencies=[Depends(require_session), Depends(browser_write)])
def test_backup_settings(body: BackupTestInput | None = None, ctx: AppContext = Depends(get_ctx)):
    from .. import main as main_mod

    try:
        cfg = _effective_webdav_config(ctx, body, require_key=False)
        return main_mod.test_webdav_connection(cfg)
    except BackupError as exc:
        status = 422 if exc.code in ("invalid_webdav_config", "webdav_password_required_for_new_host") else 502
        raise HTTPException(status, exc.code) from None


@router.get("/api/v1/backups/remote", dependencies=[Depends(require_session)])
def backup_remote_list(ctx: AppContext = Depends(get_ctx)):
    from .. import main as main_mod

    try:
        cfg = _effective_webdav_config(ctx, require_key=False)
        return {"files": main_mod.list_remote_backups(cfg)}
    except BackupError as exc:
        raise HTTPException(409 if exc.code == "invalid_webdav_config" else 502, exc.code) from None


@router.get("/api/v1/backups/verification-history", dependencies=[Depends(require_session)])
def verification_history(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return admin_history.drills(conn, datetime.now(SH))


@router.post("/api/v1/backups/verify", dependencies=[Depends(require_session), Depends(browser_write)])
def backup_verify(body: StageRestoreInput, ctx: AppContext = Depends(get_ctx)):
    """Run the actual offline restore checks without retaining a plaintext copy."""
    if not valid_name(body.filename):
        raise HTTPException(422, "invalid_backup_name")
    revision = ctx.settings_store.snapshot().backup.revision
    verified = False
    try:
        cfg = _effective_webdav_config(ctx, require_key=True)
        with tempfile.TemporaryDirectory(prefix=".fd-check-", dir=_staging_root(ctx).parent) as folder:
            restore_to_file(cfg, body.filename, Path(folder) / "checked.sqlite3")
        verified = True
        return {"verified": True, "filename": body.filename, "checked_at": datetime.now(SH).isoformat()}
    except BackupError as exc:
        raise HTTPException(409 if exc.code == "invalid_webdav_config" else 502, exc.code) from None
    except OSError:
        raise HTTPException(503, "verification_storage_failed") from None
    finally:
        with ctx.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin_history.append(conn, "restore", dict(filename=body.filename, revision=revision, verified=verified))


@router.post("/api/v1/backups/stage-restore", dependencies=[Depends(require_session), Depends(browser_write)])
def backup_stage_restore(body: StageRestoreInput, ctx: AppContext = Depends(get_ctx)):
    if not valid_name(body.filename):
        raise HTTPException(422, "invalid_backup_name")
    try:
        cfg = _effective_webdav_config(ctx, require_key=True)
        staging_root = _staging_root(ctx)
        try:
            tz = ZoneInfo(ctx.settings_store.snapshot().general.timezone)
        except Exception:
            tz = SH
        ts = datetime.now(tz).strftime("%Y%m%d-%H%M%S")
        stem = body.filename.removesuffix(".sqlite3.enc")
        target = staging_root / f"{stem}-restored-{ts}.sqlite3"
        restore_to_file(cfg, body.filename, target)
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
            "note": "已解密并通过 SQLite 完整性、外键及版本校验。请停止容器后将该文件替换宿主机 ./data/financedesk.sqlite3（对应容器 /data/financedesk.sqlite3，保持属主 10001:10001、权限 600）并重启完成恢复；恢复完毕建议清理暂存文件。",
        }
    except BackupError as exc:
        status = 409 if exc.code in ("invalid_webdav_config", "restore_target_exists_or_live") else 502
        if exc.code in ("backup_authentication_failed", "invalid_backup_format", "database_integrity_failed", "unsupported_backup_schema"):
            status = 422
        raise HTTPException(status, exc.code) from None


@router.post("/api/v1/backups/staging/clear", dependencies=[Depends(require_session), Depends(browser_write)])
def backup_staging_clear(ctx: AppContext = Depends(get_ctx)):
    staging_root = _staging_root(ctx)
    removed = 0
    if staging_root.is_dir():
        for f in staging_root.glob("*-restored-*.sqlite3"):
            f.unlink(missing_ok=True)
            removed += 1
    return {"success": True, "removed": removed}


@router.get("/api/v1/monitor", dependencies=[Depends(require_session)])
def monitor_status(ctx: AppContext = Depends(get_ctx)):
    return ctx.monitor.status()


@router.post("/api/v1/monitor/test/{channel}", dependencies=[Depends(require_session), Depends(browser_write)])
def monitor_test(channel: str, ctx: AppContext = Depends(get_ctx)):
    return ctx.monitor.request_test(channel)


@router.get("/api/v1/settings/notifications/report-preview", dependencies=[Depends(require_session)])
def simulate_report(session: Literal["pre_market", "intraday", "post_market"],
                    excerpt: bool = False, ctx: AppContext = Depends(get_ctx)):
    return report_notifications.preview_latest(ctx.engine, session, ctx.current_origin(), excerpt)


@router.get("/api/v1/settings/notifications", dependencies=[Depends(require_session)])
def get_notify_settings(ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.get_notify_public()


@router.post("/api/v1/settings/notifications/preview", dependencies=[Depends(require_session), Depends(browser_write)])
def preview_notify_settings(body: NotifySettingsUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_notify(**body.model_dump(), preview=True)


@router.put("/api/v1/settings/notifications", dependencies=[Depends(require_session), Depends(browser_write)])
def put_notify_settings(body: NotifySettingsUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_notify(**body.model_dump())


@router.get("/api/v1/settings/monitor", dependencies=[Depends(require_session)])
def get_monitor_settings(ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.get_monitor_public()


@router.put("/api/v1/settings/monitor", dependencies=[Depends(require_session), Depends(browser_write)])
def put_monitor_settings(body: MonitorSettingsUpdate, ctx: AppContext = Depends(get_ctx)):
    return ctx.settings_store.update_monitor(
        revision=body.revision,
        enabled=body.enabled,
        report_deadline=body.report_deadline,
        pre_market_deadline=body.pre_market_deadline,
        intraday_deadline=body.intraday_deadline,
        disk_used_pct=body.disk_used_pct,
        min_free_mib=body.min_free_mib,
        rules=body.rules,
    )


class GuardUpdate(BaseModel, extra="forbid"):
    enabled: StrictBool
    expected: StrictBool
    current_password: str = Field(max_length=500)


@router.get("/api/v1/settings/mcp/publish-guard", dependencies=[Depends(require_session)])
def publish_guard(ctx: AppContext = Depends(get_ctx)):
    with ctx.engine.connect() as conn:
        return {"enabled": admin_history.guard_enabled(conn)}


@router.put("/api/v1/settings/mcp/publish-guard", dependencies=[Depends(require_session), Depends(browser_write)])
def change_guard(body: GuardUpdate, request: Request, ctx: AppContext = Depends(get_ctx)):
    _verify_token_admin(ctx, request, body.current_password)
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if admin_history.guard_enabled(conn) != body.expected:
            raise HTTPException(409, "guard_changed")
        admin_history.append(conn, "mcp_guard", {"enabled": body.enabled}, limit=10)
    return {"enabled": body.enabled}


class DrillPolicy(BaseModel, extra="forbid"):
    mode: Literal["local", "webdav", "both"]
    interval: int = Field(strict=True)
    expected: str | None = Field(max_length=64)
    current_password: str = Field(max_length=500)


@router.put("/api/v1/backups/drill-policy", dependencies=[Depends(require_session), Depends(browser_write)])
def save_drill_policy(body: DrillPolicy, request: Request, ctx: AppContext = Depends(get_ctx)):
    if body.interval not in (0, 1, 7, 30):
        raise HTTPException(422, "invalid_interval")
    _verify_token_admin(ctx, request, body.current_password)
    with ctx.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if body.expected != local_drill.policy(conn)["at"]:
            raise HTTPException(409, "policy_changed")
        admin_history.append(conn, "drill_policy", dict(mode=body.mode, interval=body.interval), limit=10)
        return local_drill.policy(conn)
