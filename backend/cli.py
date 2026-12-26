"""FinanceDesk 服务端维护与救援 CLI。"""
import argparse
import getpass
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .crypto import ConfigCrypto, CryptoError, generate_master_key, master_key_from_env
from .db import admin_users, app_settings, backup_integrity_ok, db_path, make_engine, sessions
from .entrypoint import drop_privileges
from .security import password_hash
from .settings import SettingsError, SettingsStore, validate_origin, validate_password_strength, validate_username


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def main():
    # 通过 docker compose exec 执行维护命令时，自动降权至 10001:10001，防止产生 root 属主备份或 WAL 文件
    drop_privileges()
    parser = argparse.ArgumentParser(prog="python -m backend.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("keygen", help="生成 FINANCEDESK_MASTER_KEY（32 字节 Base64URL）")
    sub.add_parser("setup-code", help="获取一次性首次初始化授权码（完成后自动失效）")
    sub.add_parser("hash-password", help="生成 scrypt 密码哈希（兼容旧版工具）")

    backup = sub.add_parser("backup", help="执行本地 SQLite 一致性快照备份")
    backup.add_argument("--output", required=True)

    restore = sub.add_parser("restore-local", help="离线校验本地快照，生成取消待发任务的独立恢复副本")
    restore.add_argument("--input", required=True)
    restore.add_argument("--output", required=True)

    reset_origin = sub.add_parser("reset-origin", help="救援命令：重置数据库中的 Web 访问地址（防止误配自锁）")
    reset_origin.add_argument("--origin", required=True)

    reset_pw = sub.add_parser("reset-password", help="救援命令：重置管理员密码并吊销全部登录会话")
    reset_pw.add_argument("--username", default=None, help="可选：同时重置管理员用户名")

    args = parser.parse_args()
    if args.command == "keygen":
        print(generate_master_key())
        return

    if args.command == "setup-code":
        try:
            crypto = ConfigCrypto(master_key_from_env())
        except CryptoError as exc:
            raise SystemExit(f"Configure FINANCEDESK_MASTER_KEY first ({exc.code})") from None
        engine = make_engine()
        try:
            store = SettingsStore(engine, crypto)
            print(store.get_setup_code())
        except SettingsError as exc:
            raise SystemExit(exc.code) from None
        finally:
            engine.dispose()
        return

    if args.command == "hash-password":
        password = getpass.getpass("Password: ")
        if len(password) < 10 or password != getpass.getpass("Confirm: "):
            raise SystemExit("Use matching passwords of at least 10 characters")
        print(password_hash(password))
        return

    if args.command == "restore-local":
        from .webdav_backup import BackupError, restore_local_to_file
        try:
            restore_local_to_file(args.input, args.output)
        except BackupError as exc:
            raise SystemExit(exc.code) from None
        print("Staged restored database:", args.output)
        return

    if args.command == "backup":
        source = db_path()
        if not source.is_file():
            raise SystemExit("Database not found")
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.resolve() == source.resolve():
            raise SystemExit("Backup target already exists")
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src, \
                    closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                if not backup_integrity_ok(dst):
                    raise RuntimeError("Backup integrity check failed")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        print("Backup complete:", target)
        return

    if args.command == "reset-origin":
        clean = validate_origin(args.origin)
        engine = make_engine()
        try:
            with engine.begin() as conn:
                stmt = sqlite_insert(app_settings).values(
                    key="system.web_origin",
                    value=json.dumps(clean),
                    is_secret=0,
                    updated_at=_utc_now(),
                )
                conn.execute(
                    stmt.on_conflict_do_update(
                        index_elements=[app_settings.c.key],
                        set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
                    )
                )
        finally:
            engine.dispose()
        print("Origin updated:", clean)
        return

    if args.command == "reset-password":
        password = getpass.getpass("New password (>=10 chars): ")
        if password != getpass.getpass("Confirm password: "):
            raise SystemExit("Passwords do not match")
        validate_password_strength(password)
        new_user = validate_username(args.username) if args.username else None
        engine = make_engine()
        try:
            with engine.begin() as conn:
                admin_id = conn.execute(
                    select(admin_users.c.id).order_by(admin_users.c.id.asc()).limit(1)
                ).scalar_one_or_none()
                if admin_id is None:
                    raise SystemExit("System is not initialized yet")
                values = {"password_hash": password_hash(password), "updated_at": _utc_now()}
                if new_user is not None:
                    values["username"] = new_user
                conn.execute(update(admin_users).where(admin_users.c.id == admin_id).values(**values))
                conn.execute(delete(sessions))
        finally:
            engine.dispose()
        print("Admin credentials updated and all sessions revoked.")


if __name__ == "__main__":
    main()
