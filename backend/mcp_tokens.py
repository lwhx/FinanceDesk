"""动态 MCP Token 管理（支持有效期、吊销、上限控制与容器间桥接密钥）。"""
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import insert, select, update

from . import admin_history
from .db import app_settings, mcp_tokens
from .mcp_permissions import DEFAULT_SCOPE, normalize
from .security import token_hash
from .settings import SettingsError

DEFAULT_BRIDGE_FILE = "/run/bridge/mcp.key"
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
LAST_USED_THROTTLE_SECONDS = 60
MAX_ACTIVE_TOKENS = 50


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_expired(expires_at: str | None, now: datetime) -> bool:
    if not expires_at:
        return False
    try:
        return datetime.fromisoformat(expires_at) <= now
    except (ValueError, TypeError):
        return True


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


def _history_key(token_id):
    return f"bearer.{token_id}"


def _state(row):
    return {k: row[k] for k in ("name", "scopes", "status", "expires_at")}


def _audit(conn, token_id, before, after):
    revision = secrets.token_hex(16)
    admin_history.append(conn, _history_key(token_id), dict(
        revision=revision, before=before, after=after))
    return revision


def _revision(conn, token_id):
    history = admin_history.recent(conn, _history_key(token_id))
    return history[0]["revision"] if history else "initial"


def _validate(name, scopes):
    try:
        permissions = normalize(scopes)
    except ValueError:
        raise SettingsError("invalid_scope") from None
    clean = (name or "").strip()
    if not clean or len(clean) > 100 or any(ord(c) < 32 for c in clean):
        raise SettingsError("invalid_token_name")
    return clean, permissions


def active_count(conn, now=None):
    now = now or _utc_now()
    deadlines = conn.scalars(select(mcp_tokens.c.expires_at).where(mcp_tokens.c.status == "active"))
    return sum(not _is_expired(at, now) for at in deadlines)


def _check_limit(conn, now):
    if active_count(conn, now) >= MAX_ACTIVE_TOKENS:
        raise SettingsError("mcp_token_limit_reached", status=409)


def edit_token(engine, token_id, *, revision, name, scopes, status, expires_at):
    clean, permissions = _validate(name, scopes)
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        row = conn.execute(select(mcp_tokens).where(mcp_tokens.c.id == token_id)).mappings().first()
        if not row:
            raise SettingsError("token_not_found", status=404)
        if row["status"] not in ("active", "paused") or row["revoked_at"] or row["kind"] not in ("bearer", "legacy_bearer"):
            raise SettingsError("token_not_editable", status=409)
        if revision != _revision(conn, token_id):
            raise SettingsError("stale_token", status=409)
        if status not in ("active", "paused"):
            raise SettingsError("invalid_token_status")
        now = _utc_now()
        if expires_at is not None and expires_at != row["expires_at"]:
            try:
                deadline = datetime.fromisoformat(expires_at)
                if not now < deadline <= now + timedelta(days=3650):
                    raise ValueError
                expires_at = deadline.astimezone(timezone.utc).isoformat()
            except (ValueError, TypeError, OverflowError):
                raise SettingsError("invalid_token_expiry") from None
        if status == "active" and (row["status"] != "active" or _is_expired(row["expires_at"], now)):
            if _is_expired(expires_at, now):
                raise SettingsError("invalid_token_expiry")
            _check_limit(conn, now)
        values = dict(name=clean, scopes=" ".join(permissions), status=status, expires_at=expires_at)
        if _state(row) != values:
            conn.execute(update(mcp_tokens).where(mcp_tokens.c.id == token_id).values(**values))
            revision = _audit(conn, token_id, _state(row), values)
    return {"id": token_id, "revision": revision}


def list_tokens(engine, limit: int = 100, offset: int = 0) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    now = _utc_now()
    with engine.connect() as conn:
        # Read metadata and the optimistic lock value from the same SQLite snapshot.
        conn.exec_driver_sql("BEGIN")
        rows = conn.execute(
            select(
                mcp_tokens.c.id,
                mcp_tokens.c.legacy_id,
                mcp_tokens.c.name,
                mcp_tokens.c.scopes,
                mcp_tokens.c.kind,
                mcp_tokens.c.token_prefix,
                mcp_tokens.c.status,
                mcp_tokens.c.created_at,
                mcp_tokens.c.expires_at,
                mcp_tokens.c.last_used_at,
                mcp_tokens.c.revoked_at,
            )
            .order_by(mcp_tokens.c.id.desc())
            .limit(limit)
            .offset(offset)
        ).mappings()
        rows = list(rows)
        keys = [_history_key(r["id"]) for r in rows]
        revisions = {k: json.loads(v)[0]["revision"] for k, v in conn.execute(
            select(app_settings.c.key, app_settings.c.value).where(
                app_settings.c.key.in_(["history." + key for key in keys])))}
        result = []
        for r in rows:
            item = dict(r, revision=revisions.get("history." + _history_key(r["id"]), "initial"))
            item["scopes"] = item["scopes"].split()
            item["expired"] = item["status"] != "revoked" and _is_expired(item["expires_at"], now)
            result.append(item)
        return result


def create_token(engine, name: str, expires_in_days: int | None = 90, *, scopes=None) -> dict:
    clean, scopes = _validate(name, [DEFAULT_SCOPE] if scopes is None else scopes)
    if expires_in_days is not None:
        if isinstance(expires_in_days, bool) or not isinstance(expires_in_days, int) or not 1 <= expires_in_days <= 3650:
            raise SettingsError("invalid_token_expiry")
    raw = "fdm_" + secrets.token_urlsafe(48)
    prefix = raw[:12]
    digest = token_hash(raw)
    now = _utc_now()
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(days=expires_in_days)).isoformat() if expires_in_days is not None else None
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        _check_limit(conn, now)
        token_id = conn.execute(
            insert(mcp_tokens).values(
                name=clean, scopes=" ".join(scopes),
                kind="bearer",
                token_prefix=prefix,
                token_hash=digest,
                status="active",
                created_at=now_iso,
                expires_at=expires_iso,
            )
        ).inserted_primary_key[0]
        revision = _audit(conn, token_id, None, dict(name=clean, scopes=" ".join(scopes),
                                                     status="active", expires_at=expires_iso))
    return {
        "token": raw,
        "meta": {
            "id": token_id,
            "legacy_id": None, "revision": revision,
            "name": clean, "scopes": scopes,
            "kind": "bearer",
            "token_prefix": prefix,
            "status": "active",
            "expired": False,
            "created_at": now_iso,
            "expires_at": expires_iso,
            "last_used_at": None,
            "revoked_at": None,
        },
    }


def revoke_token(engine, token_id: int) -> dict:
    now = _utc_now().isoformat()
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        row = conn.execute(select(mcp_tokens).where(mcp_tokens.c.id == token_id)).mappings().one_or_none()
        if row is None:
            raise SettingsError("token_not_found", status=404)
        if row["status"] != "revoked":
            conn.execute(
                update(mcp_tokens)
                .where(mcp_tokens.c.id == token_id)
                .values(status="revoked", revoked_at=now)
            )
            _audit(conn, token_id, _state(row), dict(_state(row), status="revoked"))
            revoked_at = now
        else:
            revoked_at = row["revoked_at"]
    return {"id": token_id, "status": "revoked", "revoked_at": revoked_at}


def authorize_token_hash(engine, settings_store, digest: str) -> tuple[str, dict | None]:
    """实时校验 MCP 开关、令牌哈希、吊销状态及有效期，返回 ('ok'|'disabled'|'unauthorized', token_info)。"""
    if not settings_store.snapshot().mcp.enabled:
        return "disabled", None
    if not isinstance(digest, str) or not HEX64_RE.fullmatch(digest):
        return "unauthorized", None
    now = _utc_now()
    with engine.begin() as conn:
        row = conn.execute(
            select(
                mcp_tokens.c.id,
                mcp_tokens.c.name,
                mcp_tokens.c.scopes,
                mcp_tokens.c.status,
                mcp_tokens.c.expires_at,
                mcp_tokens.c.last_used_at,
            ).where(mcp_tokens.c.token_hash == digest)
        ).mappings().one_or_none()
        if row is None or row["status"] != "active" or _is_expired(row["expires_at"], now):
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
        try:
            scopes = normalize(row["scopes"].split())
        except ValueError:
            return "unauthorized", None
        return "ok", {"id": row["id"], "name": row["name"], "scopes": scopes,
                      "actor": f"bearer:{row['id']}"}
