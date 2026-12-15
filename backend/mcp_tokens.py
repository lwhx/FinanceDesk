"""动态 MCP Token 管理与容器间桥接密钥工具。"""
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import insert, select, update

from .db import mcp_tokens
from .security import token_hash
from .settings import SettingsError

DEFAULT_BRIDGE_FILE = "/run/bridge/mcp.key"
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
LAST_USED_THROTTLE_SECONDS = 60
MAX_ACTIVE_TOKENS = 50


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def resolve_app_bridge_token(explicit: str | None = None, bridge_file: str | None = None) -> str:
    """为 app 容器解析内部桥接密钥：优先显式参数/旧环境变量，否则自动写入专用桥接卷。"""
    if explicit is not None:
        if len(explicit) < 32:
            raise RuntimeError("MCP_INTERNAL_TOKEN must be at least 32 characters")
        return explicit
    env_internal = os.environ.get("MCP_INTERNAL_TOKEN", "").strip()
    if env_internal:
        if len(env_internal) < 32:
            raise RuntimeError("MCP_INTERNAL_TOKEN must be at least 32 characters")
        return env_internal

    key_path = Path(bridge_file or os.environ.get("MCP_BRIDGE_KEY_FILE", DEFAULT_BRIDGE_FILE))
    token = secrets.token_urlsafe(48)
    try:
        if key_path.parent.is_dir():
            tmp = key_path.with_suffix(".tmp." + secrets.token_hex(6))
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(token)
            os.replace(tmp, key_path)
    except OSError:
        # 本地开发或测试无 /run/bridge 卷时静默回退至进程内存令牌
        pass
    return token


def read_mcp_bridge_token(bridge_file: str | None = None) -> str:
    """供独立 mcp 容器读取当前内部桥接密钥（支持 app 重启刷新）。"""
    env_internal = os.environ.get("MCP_INTERNAL_TOKEN", "").strip()
    if env_internal:
        return env_internal
    key_path = Path(bridge_file or os.environ.get("MCP_BRIDGE_KEY_FILE", DEFAULT_BRIDGE_FILE))
    try:
        text = key_path.read_text(encoding="utf-8").strip()
        if len(text) >= 32:
            return text
    except OSError:
        pass
    return ""


def list_tokens(engine, limit: int = 100, offset: int = 0) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                mcp_tokens.c.id,
                mcp_tokens.c.name,
                mcp_tokens.c.token_prefix,
                mcp_tokens.c.status,
                mcp_tokens.c.created_at,
                mcp_tokens.c.last_used_at,
                mcp_tokens.c.revoked_at,
            )
            .order_by(mcp_tokens.c.id.desc())
            .limit(limit)
            .offset(offset)
        ).mappings()
        return [dict(r) for r in rows]


def create_token(engine, name: str) -> dict:
    clean = (name or "").strip()
    if not clean or len(clean) > 100:
        raise SettingsError("invalid_token_name")
    raw = "fdm_" + secrets.token_urlsafe(48)
    prefix = raw[:12]
    digest = token_hash(raw)
    now = _utc_now().isoformat()
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        active_count = len(
            conn.execute(select(mcp_tokens.c.id).where(mcp_tokens.c.status == "active")).all()
        )
        if active_count >= MAX_ACTIVE_TOKENS:
            raise SettingsError("mcp_token_limit_reached", status=409)
        token_id = conn.execute(
            insert(mcp_tokens).values(
                name=clean,
                token_prefix=prefix,
                token_hash=digest,
                status="active",
                created_at=now,
            )
        ).inserted_primary_key[0]
    return {
        "token": raw,
        "meta": {
            "id": token_id,
            "name": clean,
            "token_prefix": prefix,
            "status": "active",
            "created_at": now,
            "last_used_at": None,
            "revoked_at": None,
        },
    }


def revoke_token(engine, token_id: int) -> dict:
    now = _utc_now().isoformat()
    with engine.begin() as conn:
        row = conn.execute(select(mcp_tokens).where(mcp_tokens.c.id == token_id)).mappings().one_or_none()
        if row is None:
            raise SettingsError("token_not_found", status=404)
        if row["status"] != "revoked":
            conn.execute(
                update(mcp_tokens)
                .where(mcp_tokens.c.id == token_id)
                .values(status="revoked", revoked_at=now)
            )
            revoked_at = now
        else:
            revoked_at = row["revoked_at"]
    return {"id": token_id, "status": "revoked", "revoked_at": revoked_at}


def authorize_token_hash(engine, settings_store, digest: str) -> tuple[str, dict | None]:
    """实时校验 MCP 开关与令牌哈希，返回 ('ok'|'disabled'|'unauthorized', token_info)。"""
    if not settings_store.snapshot().mcp.enabled:
        return "disabled", None
    if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
        return "unauthorized", None
    now = _utc_now()
    with engine.begin() as conn:
        row = conn.execute(
            select(mcp_tokens.c.id, mcp_tokens.c.name, mcp_tokens.c.status, mcp_tokens.c.last_used_at).where(
                mcp_tokens.c.token_hash == digest
            )
        ).mappings().one_or_none()
        if row is None or row["status"] != "active":
            return "unauthorized", None
        should_touch = True
        if row["last_used_at"]:
            try:
                prev = datetime.fromisoformat(row["last_used_at"])
                should_touch = (now - prev).total_seconds() >= LAST_USED_THROTTLE_SECONDS
            except ValueError:
                should_touch = True
        if should_touch:
            conn.execute(
                update(mcp_tokens)
                .where(mcp_tokens.c.id == row["id"])
                .values(last_used_at=now.isoformat())
            )
        return "ok", {"id": row["id"], "name": row["name"]}
