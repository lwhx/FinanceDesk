"""统一配置中心数据库迁移工具：支持从 main(0006/0007) 与功能分支(0006) 无损升级至 0008。"""
import base64
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .crypto import ConfigCrypto, CryptoError, master_key_from_env
from .db import backup_integrity_ok
from .settings import (
    MONITOR_RULE_KEYS,
    SECRET_KEYS,
    SettingsError,
    validate_backup_key,
    validate_hhmm,
    validate_public_url,
    validate_serverchan_key,
    validate_telegram_chat_id,
    validate_telegram_token,
    validate_username,
    validate_webdav_url,
)

UNIFIED_REVISION = "0008_unify_config_center"
LEGACY_FEATURE_REVISION = "0006_settings_and_mcp_tokens"
LEGACY_MAIN_REVISIONS = ("0006_settings", "0007_mcp_tokens")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch_to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()


def create_pre_upgrade_backup(db_file: Path, target="0008") -> Path | None:
    """在跨架构升级前使用 SQLite Online Backup API 生成一致性备份。"""
    if not db_file.is_file() or db_file.stat().st_size == 0:
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = db_file.with_name(f"{db_file.name}.pre-{target}-{ts}.bak")
    counter = 0
    while backup_path.exists():
        counter += 1
        backup_path = db_file.with_name(f"{db_file.name}.pre-{target}-{ts}-{counter}.bak")
    fd = os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    src = dst = None
    try:
        src = sqlite3.connect(db_file.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        dst = sqlite3.connect(backup_path, timeout=10)
        src.backup(dst)
        if not backup_integrity_ok(dst):
            raise RuntimeError("pre_upgrade_backup_integrity_failed")
        return backup_path
    except Exception:
        if dst is not None:
            dst.close()
            dst = None
        backup_path.unlink(missing_ok=True)
        raise
    finally:
        if src is not None:
            src.close()
        if dst is not None:
            dst.close()


def pre_migrate_normalize(engine) -> Path | None:
    """在 Alembic 执行迁移前检测历史分支版本并自动生成升级前一致性备份。"""
    db_file = Path(engine.url.database).resolve()
    if not db_file.is_file():
        return None
    with engine.connect() as conn:
        insp = sa.inspect(conn)
        tables = set(insp.get_table_names())
        if "alembic_version" not in tables:
            return None
        revs = [r[0] for r in conn.execute(sa.text("SELECT version_num FROM alembic_version")).fetchall()]
        if not revs or revs == ["0018_oauth_access_scope"]:
            return None

    stage = {UNIFIED_REVISION: "0009", "0009_chatgpt_oauth": "0010",
             "0010_reliable_reports": "0011", "0011_market_sessions": "0012",
             "0012_mcp_portfolio": "0013",
             "0013_market_data": "0014", "0014_asset_types": "0015",
             "0015_publication_center": "0016", "0016_market_provenance": "0017",
             "0017_market_tasks": "0018"}.get(revs[0], "0008")
    backup_path = create_pre_upgrade_backup(db_file, stage)
    if LEGACY_FEATURE_REVISION in revs:
        # 功能分支旧库已创建部分 0006/0007 等价表；归一化到 0007_mcp_tokens 以便线性进入 0008 幂等升级，避免撞表
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE alembic_version SET version_num = :target WHERE version_num = :old"),
                {"target": "0007_mcp_tokens", "old": LEGACY_FEATURE_REVISION},
            )
    return backup_path


def _read_legacy_settings_key(db_file: Path) -> bytes:
    """读取 main 分支生成的 <db>.settings-key 文件（32 字节原始密钥）。"""
    key_path = db_file.with_name(db_file.name + ".settings-key")
    if not key_path.is_file():
        raise RuntimeError(
            f"Legacy system_settings detected, but settings key file is missing: {key_path}. "
            "Restore the .settings-key file before upgrading; refusing silent reset."
        )
    raw = key_path.read_bytes()
    if len(raw) != 32:
        raise RuntimeError("Legacy .settings-key is invalid (expected 32 bytes); refusing upgrade.")
    return raw


def decode_legacy_system_settings(conn, db_file: Path) -> dict[str, dict[str, Any]]:
    """解密 main 分支 system_settings 表全部记录；密钥缺失或解密失败立即报错中止。"""
    rows = conn.execute(
        sa.text("SELECT name, ciphertext, revision FROM system_settings")
    ).mappings().all()
    if not rows:
        return {}
    legacy_key = _read_legacy_settings_key(db_file)
    aead = AESGCM(legacy_key)
    decoded: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = row["name"]
        revision = row["revision"]
        aad = f"FinanceDesk/settings/v1/{name}/{revision}".encode("utf-8")
        try:
            encrypted = base64.b64decode(row["ciphertext"], validate=True)
            if len(encrypted) < 28:
                raise ValueError("short ciphertext")
            plain = aead.decrypt(encrypted[:12], encrypted[12:], aad)
            obj = json.loads(plain.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("not dict")
            decoded[name] = obj
        except (InvalidTag, ValueError, TypeError) as exc:
            raise RuntimeError(
                f"Failed to decrypt legacy system_settings record '{name}': refusing upgrade."
            ) from exc
    return decoded


def _upsert_app_setting(conn, crypto: ConfigCrypto, key: str, value: Any, now: str) -> None:
    is_secret = 1 if key in SECRET_KEYS else 0
    if is_secret:
        stored = crypto.encrypt(key, str(value)) if value else ""
    else:
        stored = json.dumps(value, ensure_ascii=False)
    conn.execute(
        sa.text(
            "INSERT INTO app_settings (key, value, is_secret, updated_at) "
            "VALUES (:k, :v, :s, :t) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, is_secret=excluded.is_secret, updated_at=excluded.updated_at"
        ),
        {"k": key, "v": stored, "s": is_secret, "t": now},
    )


def _migrate_legacy_settings_records(conn, decoded: dict[str, dict[str, Any]]) -> None:
    """将解密后的 main system_settings 记录转换为统一配置中心格式并重新加密写入。"""
    try:
        crypto = ConfigCrypto(master_key_from_env())
    except CryptoError as exc:
        raise RuntimeError(
            "Legacy system_settings contains data to migrate, but FINANCEDESK_MASTER_KEY is missing or invalid. "
            "Set FINANCEDESK_MASTER_KEY before running upgrade."
        ) from exc

    now = _utc_now()
    admin = decoded.get("admin")
    if admin and admin.get("username") and admin.get("password_hash"):
        exists = conn.execute(sa.text("SELECT id FROM admin_users LIMIT 1")).first()
        if exists is None:
            raw_user = str(admin["username"]).strip()
            try:
                username = validate_username(raw_user)
            except SettingsError:
                username = raw_user[:64] or "admin"
            conn.execute(
                sa.text(
                    "INSERT INTO admin_users (username, password_hash, created_at, updated_at) "
                    "VALUES (:u, :p, :c, :c)"
                ),
                {"u": username, "p": str(admin["password_hash"]), "c": now},
            )

    items: dict[str, Any] = {"system.env_migrated": True}

    wd = decoded.get("webdav")
    if wd:
        enabled = bool(wd.get("enabled", False))
        url = ""
        if wd.get("url"):
            try:
                url = validate_webdav_url(str(wd["url"]))
            except SettingsError:
                enabled = False
        bkey = ""
        if wd.get("key"):
            try:
                bkey = validate_backup_key(str(wd["key"]))
            except SettingsError:
                enabled = False
        user = str(wd.get("username") or "").strip()
        pw = str(wd.get("password") or "")
        if enabled and not (url and user and pw and bkey):
            enabled = False
        items["backup.enabled"] = enabled
        items["backup.webdav_url"] = url
        items["backup.webdav_username"] = user
        items["backup.webdav_password"] = pw
        items["backup.encryption_key"] = bkey
        if wd.get("schedule"):
            try:
                items["backup.schedule_time"] = validate_hhmm(str(wd["schedule"]))
            except SettingsError:
                pass
        for src_k, dst_k, lo, hi in (("keep", "backup.keep", 0, 3650), ("timeout", "backup.timeout", 5, 300)):
            try:
                val = int(wd.get(src_k, lo))
                if lo <= val <= hi:
                    items[dst_k] = val
            except (ValueError, TypeError):
                pass

    mon = decoded.get("monitor")
    if mon:
        items["monitor.enabled"] = bool(mon.get("enabled", True))
        if mon.get("deadline"):
            try:
                items["monitor.report_deadline"] = validate_hhmm(str(mon["deadline"]))
            except SettingsError:
                pass
        for src_k, dst_k, lo, hi in (
            ("disk_used_pct", "monitor.disk_used_pct", 50, 99),
            ("min_free_mib", "monitor.min_free_mib", 0, 1000000),
        ):
            try:
                val = int(mon.get(src_k, lo))
                if lo <= val <= hi:
                    items[dst_k] = val
            except (ValueError, TypeError):
                pass
        items["notify.enabled"] = bool(mon.get("notify", False))
        try:
            dl = int(mon.get("daily_limit", 5))
            if 1 <= dl <= 100:
                items["notify.daily_limit"] = dl
        except (ValueError, TypeError):
            pass
        if isinstance(mon.get("events"), list):
            valid_events = [e for e in mon["events"] if isinstance(e, str) and e in MONITOR_RULE_KEYS]
            items["notify.events"] = valid_events
        if mon.get("serverchan_key"):
            try:
                items["notify.serverchan_sendkey"] = validate_serverchan_key(str(mon["serverchan_key"]))
            except SettingsError:
                pass
        if mon.get("telegram_token") and mon.get("telegram_chat"):
            try:
                items["notify.telegram_bot_token"] = validate_telegram_token(str(mon["telegram_token"]))
                items["notify.telegram_chat_id"] = validate_telegram_chat_id(str(mon["telegram_chat"]))
            except SettingsError:
                pass

    mcp = decoded.get("mcp")
    if mcp:
        items["mcp.enabled"] = bool(mcp.get("enabled", True))
        if mcp.get("public_url"):
            try:
                items["mcp.public_url"] = validate_public_url(str(mcp["public_url"]))
            except SettingsError:
                pass

    for k, v in items.items():
        _upsert_app_setting(conn, crypto, k, v, now)


def migrate_to_unified_0008(conn, db_file: Path | None = None) -> None:
    """在 0008 迁移事务中将任意历史结构无损收敛至统一 Schema。"""
    insp = sa.inspect(conn)
    tables = set(insp.get_table_names())

    # 1. 确保 admin_users 存在
    if "admin_users" not in tables:
        conn.execute(
            sa.text(
                """CREATE TABLE admin_users (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR(100) NOT NULL UNIQUE,
                    password_hash VARCHAR(256) NOT NULL,
                    created_at VARCHAR(40) NOT NULL,
                    updated_at VARCHAR(40) NOT NULL
                )"""
            )
        )

    # 2. 确保 app_settings 存在
    if "app_settings" not in tables:
        conn.execute(
            sa.text(
                """CREATE TABLE app_settings (
                    key VARCHAR(100) NOT NULL PRIMARY KEY,
                    value TEXT NOT NULL,
                    is_secret INTEGER NOT NULL DEFAULT 0,
                    updated_at VARCHAR(40) NOT NULL
                )"""
            )
        )

    # 3. 补齐 publish_logs.token_id 与 publish_logs.token_name
    if "publish_logs" in tables:
        pl_cols = {c["name"] for c in insp.get_columns("publish_logs")}
        if "token_id" not in pl_cols:
            conn.execute(sa.text("ALTER TABLE publish_logs ADD COLUMN token_id INTEGER"))
        if "token_name" not in pl_cols:
            conn.execute(sa.text("ALTER TABLE publish_logs ADD COLUMN token_name VARCHAR(100)"))

    # 4. 统一 mcp_tokens 表结构（区分 main 0007 表与功能分支表）
    if "mcp_tokens" not in tables:
        conn.execute(
            sa.text(
                """CREATE TABLE mcp_tokens (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    legacy_id VARCHAR(40),
                    name VARCHAR(100) NOT NULL,
                    kind VARCHAR(20) NOT NULL DEFAULT 'bearer',
                    token_prefix VARCHAR(16) NOT NULL,
                    token_hash VARCHAR(64) NOT NULL UNIQUE,
                    status VARCHAR(16) NOT NULL,
                    created_at VARCHAR(40) NOT NULL,
                    expires_at VARCHAR(40),
                    last_used_at VARCHAR(40),
                    revoked_at VARCHAR(40)
                )"""
            )
        )
        conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_mcp_tokens_status ON mcp_tokens (status, id)"))
    else:
        tok_cols = {c["name"] for c in insp.get_columns("mcp_tokens")}
        if "token_prefix" not in tok_cols:
            # 识别为 origin/main 0007_mcp_tokens 结构：原地重命名并无损转换
            conn.execute(sa.text("ALTER TABLE mcp_tokens RENAME TO mcp_tokens_legacy_v7"))
            conn.execute(
                sa.text(
                    """CREATE TABLE mcp_tokens (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        legacy_id VARCHAR(40),
                        name VARCHAR(100) NOT NULL,
                        kind VARCHAR(20) NOT NULL DEFAULT 'bearer',
                        token_prefix VARCHAR(16) NOT NULL,
                        token_hash VARCHAR(64) NOT NULL UNIQUE,
                        status VARCHAR(16) NOT NULL,
                        created_at VARCHAR(40) NOT NULL,
                        expires_at VARCHAR(40),
                        last_used_at VARCHAR(40),
                        revoked_at VARCHAR(40)
                    )"""
                )
            )
            conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_mcp_tokens_status ON mcp_tokens (status, id)"))
            legacy_rows = conn.execute(
                sa.text(
                    "SELECT id, name, kind, token_hash, created_at, expires_at, revoked_at, last_used_at "
                    "FROM mcp_tokens_legacy_v7 WHERE kind IN ('bearer', 'legacy_bearer') ORDER BY created_at ASC"
                )
            ).mappings().all()
            for r in legacy_rows:
                revoked_iso = _epoch_to_iso(r["revoked_at"])
                conn.execute(
                    sa.text(
                        """INSERT INTO mcp_tokens
                            (legacy_id, name, kind, token_prefix, token_hash, status,
                             created_at, expires_at, last_used_at, revoked_at)
                           VALUES
                            (:legacy_id, :name, :kind, :prefix, :token_hash, :status,
                             :created_at, :expires_at, :last_used_at, :revoked_at)"""
                    ),
                    {
                        "legacy_id": str(r["id"])[:40],
                        "name": str(r["name"])[:100],
                        "kind": str(r["kind"])[:20],
                        "prefix": "legacy",
                        "token_hash": str(r["token_hash"]),
                        "status": "revoked" if revoked_iso else "active",
                        "created_at": _epoch_to_iso(r["created_at"]) or _utc_now(),
                        "expires_at": _epoch_to_iso(r["expires_at"]),
                        "last_used_at": _epoch_to_iso(r["last_used_at"]),
                        "revoked_at": revoked_iso,
                    },
                )
            conn.execute(sa.text("DROP TABLE mcp_tokens_legacy_v7"))
        else:
            # 识别为功能分支 mcp_tokens 结构：幂等补齐新列
            if "legacy_id" not in tok_cols:
                conn.execute(sa.text("ALTER TABLE mcp_tokens ADD COLUMN legacy_id VARCHAR(40)"))
            if "kind" not in tok_cols:
                conn.execute(sa.text("ALTER TABLE mcp_tokens ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'bearer'"))
            if "expires_at" not in tok_cols:
                conn.execute(sa.text("ALTER TABLE mcp_tokens ADD COLUMN expires_at VARCHAR(40)"))
            conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_mcp_tokens_status ON mcp_tokens (status, id)"))

    # 5. 若存在 origin/main 的 system_settings，先严格解密并迁移至统一配置中心，随后移除旧表
    if "system_settings" in tables:
        has_rows = conn.execute(sa.text("SELECT 1 FROM system_settings LIMIT 1")).first() is not None
        if has_rows:
            if db_file is None:
                raise RuntimeError("Cannot resolve database path to locate legacy .settings-key")
            decoded = decode_legacy_system_settings(conn, db_file)
            _migrate_legacy_settings_records(conn, decoded)
        conn.execute(sa.text("DROP TABLE system_settings"))

    # 6. 迁移后完整性核查
    fk_errors = conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall()
    if fk_errors:
        raise RuntimeError(f"Foreign key check failed after 0008 migration: {fk_errors[:3]}")
