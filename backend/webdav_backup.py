"""Encrypted, verified SQLite backups to a dedicated WebDAV collection."""
import argparse
import base64
import binascii
import hashlib
import os
import re
import secrets
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, time as clock_time, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from defusedxml.ElementTree import fromstring

from .db import db_path, make_engine, metadata

MAGIC = b"FINANCEDESK-BACKUP-1\n"
NONCE_SIZE = 12
TAG_SIZE = 16
CHUNK = 1024 * 1024
MAX_XML = 4 * 1024 * 1024
NAME = re.compile(r"financedesk-v1-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{24}\.sqlite3\.enc\Z")
DAV = "{DAV:}"
SCHEMA_REVISIONS = (
    ("0001_initial", ("reports","report_versions","stock_refs","trading_calendar","sessions","publish_logs")),
    ("0002_webdav_backup", ("backup_runs",)),
    ("0003_trade_ledger", ("trades",)),
    ("0004_backtests", ("backtest_datasets","backtest_runs")),
    ("0005_monitoring", ("monitor_incidents","notification_batches","notification_attempts")),
    ("0006_settings", ("system_settings",)),
    ("0007_mcp_tokens", ("mcp_tokens",)),
    ("0008_unify_config_center", ("admin_users","app_settings","mcp_tokens")),
    ("0009_chatgpt_oauth", ("oauth_clients","oauth_credentials")),
    ("0010_reliable_reports", ("oauth_events","legacy_tests")),
    ("0011_market_sessions", ("publish_logs",)),
    ("0012_mcp_portfolio", ("portfolio_syncs",)),
    ("0013_market_data", ("market_daily", "calendar_sources")),
    ("0014_asset_types", ("trades",)),
    ("0015_publication_center", ("scheduled_reports", "publication_deliveries")),
    ("0016_market_provenance", ("market_daily",)),
    ("0017_market_tasks", ("market_tasks",)),
    ("0018_oauth_access_scope", ("oauth_events",)),
)


class BackupError(Exception):
    """Only stable non-secret error codes are exposed."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class BackupConfig:
    url: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    key: bytes = field(repr=False)
    at: clock_time = clock_time(3, 0)
    keep: int = 0
    timeout: int = 60
    revision: str = "initial"

    @classmethod
    def from_env(cls):
        url = os.environ.get("WEBDAV_URL", "").strip()
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or not parsed.path.strip("/")):
                raise ValueError()
            _ = parsed.port
            encoded = os.environ.get("WEBDAV_BACKUP_KEY", "")
            key = base64.b64decode(encoded, altchars=b"-_", validate=True)
            if len(key) != 32:
                raise ValueError()
            at_string = os.environ.get("WEBDAV_BACKUP_TIME", "03:00")
            if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", at_string):
                raise ValueError()
            at = clock_time.fromisoformat(at_string)
            keep = int(os.environ.get("WEBDAV_KEEP", "0"))
            timeout = int(os.environ.get("WEBDAV_TIMEOUT", "60"))
            username = os.environ.get("WEBDAV_USERNAME", "")
            password = os.environ.get("WEBDAV_PASSWORD", "")
            if not username or not password or not 0 <= keep <= 3650 or not 5 <= timeout <= 300:
                raise ValueError()
        except (ValueError, binascii.Error):
            raise BackupError("invalid_webdav_config") from None
        return cls(url.rstrip("/") + "/", username, password, key, at, keep, timeout)

    @classmethod
    def from_settings(cls, s):
        """从 SettingsStore 的 BackupSettings 构建运行期配置。"""
        try:
            url = (s.webdav_url or "").strip()
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or not parsed.path.strip("/")):
                raise ValueError()
            _ = parsed.port
            key = base64.b64decode(s.encryption_key or "", altchars=b"-_", validate=True)
            if len(key) != 32:
                raise ValueError()
            at_string = (s.schedule_time or "03:00").strip()
            if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", at_string):
                raise ValueError()
            at = clock_time.fromisoformat(at_string)
            keep = int(s.keep)
            timeout = int(s.timeout)
            username = (s.webdav_username or "").strip()
            password = s.webdav_password or ""
            if not username or not password or not 0 <= keep <= 3650 or not 5 <= timeout <= 300:
                raise ValueError()
        except (ValueError, binascii.Error, TypeError):
            raise BackupError("invalid_webdav_config") from None
        return cls(url.rstrip("/") + "/", username, password, key, at, keep, timeout,
                   getattr(s, "revision", "initial"))


def valid_name(name):
    return isinstance(name, str) and NAME.fullmatch(name) is not None


def private_open(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, "wb")


def snapshot(source: Path, target: Path):
    """Online Backup API includes committed WAL pages, not a raw file copy."""
    if not source.is_file():
        raise BackupError("database_missing")
    deadline = time.monotonic() + 180
    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise BackupError("snapshot_timeout")
    with private_open(target):
        pass
    src = dst = None
    try:
        src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        dst = sqlite3.connect(target, timeout=10)
        src.backup(dst, pages=128, progress=progress, sleep=0.1)
        dst.execute("PRAGMA journal_mode=DELETE")
        check_database(dst)
    except sqlite3.Error:
        raise BackupError("snapshot_failed") from None
    finally:
        if src is not None:
            src.close()
        if dst is not None:
            dst.close()


def check_database(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise BackupError("database_integrity_failed")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"reports", "report_versions", "sessions", "alembic_version"}.issubset(tables):
        raise BackupError("not_financedesk_database")
    revisions = conn.execute("SELECT version_num FROM alembic_version").fetchall()
    if len(revisions) != 1 or revisions[0][0] not in {r for r,_ in SCHEMA_REVISIONS}:
        raise BackupError("unsupported_backup_schema")
    revision = revisions[0][0]
    rev_order = [r for r, _ in SCHEMA_REVISIONS]
    for rev, required in SCHEMA_REVISIONS:
        for table in required:
            # 0008 迁移完成后已移除旧 system_settings 表
            if table == "system_settings" and rev_order.index(revision) >= rev_order.index("0008_unify_config_center"):
                continue
            if table not in tables:
                raise BackupError("not_financedesk_database")
            if table not in metadata.tables:
                continue
            expected = set(metadata.tables[table].columns.keys())
            if table == "oauth_events" and revision < "0018_oauth_access_scope":
                expected.discard("access_scope")
            if table == "market_daily" and revision < "0016_market_provenance":
                expected.discard("field_sources")
            if table == "trades" and revision < "0014_asset_types":
                expected.difference_update({"asset_type", "industry"})
            if rev_order.index(revision) < rev_order.index("0012_mcp_portfolio"):
                if table == "mcp_tokens":
                    expected.discard("scopes")
                if table == "oauth_clients":
                    expected.discard("default_scope")
            if table == "publish_logs":
                if rev_order.index(revision) < rev_order.index("0011_market_sessions"):
                    expected.discard("report_type")
                if rev_order.index(revision) < rev_order.index("0010_reliable_reports"):
                    expected.discard("is_test")
                if rev_order.index(revision) < rev_order.index("0005_monitoring"):
                    expected.discard("source")
                if rev_order.index(revision) < rev_order.index("0008_unify_config_center"):
                    expected.discard("token_id")
                    expected.discard("token_name")
            if table == "mcp_tokens" and rev_order.index(revision) < rev_order.index("0008_unify_config_center"):
                expected = {"id", "name", "kind", "token_hash", "created_at"}
            actual = {r[1] for r in conn.execute("PRAGMA table_info(" + table + ")")}
            if not expected.issubset(actual):
                raise BackupError("not_financedesk_database")
        if rev == revision:
            break
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise BackupError("database_integrity_failed")
    if conn.execute("""SELECT 1 FROM reports r WHERE r.latest_version != COALESCE(
        (SELECT MAX(v.version) FROM report_versions v WHERE
         v.trade_date=r.trade_date AND v.report_type=r.report_type),0)
        OR r.latest_version < 1 LIMIT 1""").fetchone() is not None:
        raise BackupError("database_integrity_failed")
    return revision


def encrypt_file(source, target, key):
    nonce = secrets.token_bytes(NONCE_SIZE)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(MAGIC)
    with open(source, "rb") as src, private_open(target) as dst:
        dst.write(MAGIC + nonce)
        while chunk := src.read(CHUNK):
            dst.write(encryptor.update(chunk))
        dst.write(encryptor.finalize())
        dst.write(encryptor.tag)


def decrypt_file(source, target, key):
    # Decrypted bytes remain in a private staging directory until authentication succeeds.
    size = source.stat().st_size
    overhead = len(MAGIC) + NONCE_SIZE + TAG_SIZE
    if size <= overhead:
        raise BackupError("invalid_backup_format")
    created = False
    try:
        with open(source, "rb") as src:
            if src.read(len(MAGIC)) != MAGIC:
                raise BackupError("invalid_backup_format")
            nonce = src.read(NONCE_SIZE)
            src.seek(-TAG_SIZE, os.SEEK_END)
            tag = src.read(TAG_SIZE)
            src.seek(len(MAGIC) + NONCE_SIZE)
            decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            decryptor.authenticate_additional_data(MAGIC)
            remaining = size - overhead
            with private_open(target) as dst:
                created = True
                while remaining:
                    chunk = src.read(min(CHUNK, remaining))
                    if not chunk:
                        raise BackupError("invalid_backup_format")
                    remaining -= len(chunk)
                    dst.write(decryptor.update(chunk))
                dst.write(decryptor.finalize())
    except InvalidTag:
        if created:
            target.unlink(missing_ok=True)
        raise BackupError("backup_authentication_failed") from None
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise


def digest_file(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class WebDAV:
    def __init__(self, config, transport=None):
        self.config = config
        self.client = httpx.Client(auth=(config.username, config.password),
            timeout=httpx.Timeout(config.timeout, connect=min(config.timeout, 15)),
            follow_redirects=False, trust_env=False, transport=transport,
            headers={"Accept-Encoding":"identity"})

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()

    def url(self, name):
        return self.config.url + quote(name, safe="")

    def request(self, method, url, stage, allowed, **kwargs):
        try:
            with self.client.stream(method, url, **kwargs) as response:
                if response.status_code not in allowed:
                    raise BackupError(f"{stage}_http_{response.status_code}")
        except httpx.HTTPError:
            raise BackupError(stage + "_transport_failed") from None

    def delete(self, name):
        self.request("DELETE", self.url(name), "delete", {200, 204, 404})

    def upload(self, local, name, sha256):
        if not valid_name(name):
            raise BackupError("invalid_backup_name")
        temporary = name + "." + secrets.token_hex(12) + ".uploading"
        size = local.stat().st_size
        try:
            with open(local, "rb") as content:
                self.request("PUT", self.url(temporary), "upload", {200, 201, 204},
                    content=iter(lambda: content.read(CHUNK), b""), headers={"Content-Length":str(size),
                        "Content-Type":"application/octet-stream", "If-None-Match":"*"})
            self.request("MOVE", self.url(temporary), "move", {201, 204},
                headers={"Destination":self.url(name), "Overwrite":"F"})
            actual_size, actual_hash = self.download(name, expected_size=size)
            if actual_size != size or actual_hash != sha256:
                raise BackupError("remote_verification_failed")
        finally:
            # Never remove the final object after an ambiguous MOVE or GET.
            try:
                self.delete(temporary)
            except BackupError:
                pass

    def download(self, name, output=None, expected_size=None):
        if not valid_name(name):
            raise BackupError("invalid_backup_name")
        size, digest = 0, hashlib.sha256()
        deadline = time.monotonic() + max(600, self.config.timeout)
        sink = None
        try:
            if output is not None:
                sink = private_open(output)
            with self.client.stream("GET", self.url(name)) as response:
                if response.status_code != 200:
                    raise BackupError(f"download_http_{response.status_code}")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise BackupError("unexpected_content_encoding")
                for chunk in response.iter_raw(CHUNK):
                    size += len(chunk)
                    if expected_size is not None and size > expected_size:
                        raise BackupError("remote_verification_failed")
                    if time.monotonic() > deadline:
                        raise BackupError("download_timeout")
                    digest.update(chunk)
                    if sink:
                        sink.write(chunk)
            return size, digest.hexdigest()
        except httpx.HTTPError:
            raise BackupError("download_transport_failed") from None
        finally:
            if sink:
                sink.close()

    def list_backups(self):
        body = b'<D:propfind xmlns:D="DAV:"><D:prop><D:resourcetype/></D:prop></D:propfind>'
        chunks = bytearray()
        try:
            with self.client.stream("PROPFIND", self.config.url, content=body,
                    headers={"Depth":"1", "Content-Type":"application/xml"}) as response:
                if response.status_code != 207:
                    raise BackupError(f"list_http_{response.status_code}")
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_XML:
                        raise BackupError("list_response_too_large")
        except httpx.HTTPError:
            raise BackupError("list_transport_failed") from None
        try:
            root = fromstring(bytes(chunks))
            if root.tag != DAV + "multistatus":
                raise ValueError()
        except Exception:
            raise BackupError("invalid_list_response") from None
        base = urlsplit(self.config.url)
        base_path = unquote(base.path)
        names = set()
        for item in root.findall(DAV+"response"):
            href = item.findtext(DAV+"href", "")
            try:
                parsed = urlsplit(href)
            except ValueError:
                continue
            if parsed.scheme or parsed.netloc:
                if (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc):
                    continue
            if parsed.query or parsed.fragment:
                continue
            path = unquote(parsed.path)
            if not path.startswith(base_path):
                continue
            name = path[len(base_path):]
            if not valid_name(name):
                continue
            valid_file = False
            for propstat in item.findall(DAV+"propstat"):
                status = propstat.findtext(DAV+"status", "")
                rt = propstat.find(DAV+"prop/"+DAV+"resourcetype")
                if " 200 " in status and rt is not None and rt.find(DAV+"collection") is None:
                    valid_file = True
            if valid_file:
                names.add(name)
        return sorted(names, reverse=True)

    def prune(self, current, verified_names):
        # Only explicitly verified backups from this installation may be deleted.
        if self.config.keep == 0:
            return
        candidates = [name for name in self.list_backups() if name in verified_names]
        if current not in candidates:
            raise BackupError("retention_current_missing")
        protected = set(candidates[:self.config.keep]) | {current}
        for name in candidates:
            if name not in protected:
                self.delete(name)


def backup_to_webdav(source, config, verified_names=(), transport=None):
    name = "financedesk-v1-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(12) + ".sqlite3.enc"
    with tempfile.TemporaryDirectory(prefix=".financedesk-backup-", dir=source.parent) as temp:
        raw, encrypted = Path(temp)/"snapshot.sqlite3", Path(temp)/"snapshot.enc"
        snapshot(source, raw)
        encrypt_file(raw, encrypted, config.key)
        raw.unlink()
        sha = digest_file(encrypted)
        size = encrypted.stat().st_size
        warning = None
        with WebDAV(config, transport=transport) as dav:
            dav.upload(encrypted, name, sha)
            try:
                dav.prune(name, set(verified_names)|{name})
            except BackupError as exc:
                warning = exc.code
        return {"filename":name,"size_bytes":size,"sha256":sha,"warning_code":warning}


def restore_to_file(config, name, output, transport=None):
    """Download, authenticate, validate and stage; never replace the live database."""
    output = Path(output).resolve()
    if not valid_name(name):
        raise BackupError("invalid_backup_name")
    if output.exists() or output == db_path():
        raise BackupError("restore_target_exists_or_live")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".financedesk-restore-", dir=output.parent) as temp:
        enc, raw = Path(temp)/"backup.enc", Path(temp)/"restored.sqlite3"
        with WebDAV(config, transport=transport) as dav:
            dav.download(name, enc)
        decrypt_file(enc, raw, config.key)
        _stage_restored_copy(raw, output)


def restore_local_to_file(source, output):
    """Validate a local backup and stage a separate file without replaying side effects."""
    output = Path(output).resolve()
    if output.exists() or output == db_path():
        raise BackupError("restore_target_exists_or_live")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".financedesk-restore-", dir=output.parent) as temp:
        raw = Path(temp)/"restored.sqlite3"
        snapshot(Path(source), raw)
        _stage_restored_copy(raw, output)


def _stage_restored_copy(raw, output):
    conn = sqlite3.connect(raw)
    try:
        revision = check_database(conn)
        with conn:
            conn.execute("DELETE FROM sessions")
            if revision >= "0009_chatgpt_oauth":
                conn.execute("DELETE FROM oauth_credentials")
                conn.execute("DELETE FROM oauth_clients")
            if revision >= "0010_reliable_reports":
                conn.execute("DELETE FROM oauth_events")
            if revision >= "0015_publication_center":
                conn.execute("""UPDATE scheduled_reports SET status='cancelled',payload=NULL,
                    last_error='restored_queue',finished_at=? WHERE status IN ('pending','running')""",
                    (int(time.time()),))
            # Restored notification queues are history, not authorization to resend.
            if revision >= "0005_monitoring":
                ts = int(time.time())
                conn.execute("""UPDATE notification_batches SET status='expired',
                    last_error='restored_queue', finished_at=?
                    WHERE status IN ('pending','sending')""", (ts,))
                conn.execute("""UPDATE notification_attempts SET status='unknown',
                    error_code='restored_queue' WHERE status='sending'""")
        conn.execute("PRAGMA journal_mode=DELETE")
        check_database(conn)
    except sqlite3.Error:
        raise BackupError("restore_database_invalid") from None
    finally:
        conn.close()
    # Atomic no-clobber publication on the same filesystem.
    try:
        os.link(raw, output)
    except FileExistsError:
        raise BackupError("restore_target_exists_or_live") from None


def test_webdav_connection(config, transport=None):
    """验证 WebDAV HTTPS 地址、凭据及目标目录可访问性，不修改远端对象。"""
    with WebDAV(config, transport=transport) as dav:
        names = dav.list_backups()
    return {"ok": True, "remote_count": len(names)}


def list_remote_backups(config, transport=None):
    """列举远端符合命名规范的加密备份文件（最新在前）。"""
    with WebDAV(config, transport=transport) as dav:
        return dav.list_backups()


def load_cli_config():
    """CLI 加载配置：显式设置 WEBDAV_URL 时走环境变量（适用于离线灾备），否则从配置中心解密读取。"""
    if os.environ.get("WEBDAV_URL", "").strip():
        return BackupConfig.from_env()
    if os.environ.get("FINANCEDESK_MASTER_KEY", "").strip() and db_path().is_file():
        from .crypto import ConfigCrypto, CryptoError, master_key_from_env
        from .settings import SettingsStore
        engine = make_engine()
        try:
            crypto = ConfigCrypto(master_key_from_env())
            store = SettingsStore(engine, crypto)
            return BackupConfig.from_settings(store.snapshot().backup)
        except CryptoError:
            raise BackupError("invalid_webdav_config") from None
        finally:
            engine.dispose()
    return BackupConfig.from_env()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("keygen")
    sub.add_parser("list")
    sub.add_parser("run")
    restore = sub.add_parser("restore")
    restore.add_argument("--name", required=True)
    restore.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.command == "keygen":
        print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
        return
    try:
        config = load_cli_config()
        if args.command == "list":
            with WebDAV(config) as dav:
                for name in dav.list_backups():
                    print(name)
        elif args.command == "restore":
            restore_to_file(config, args.name, args.output)
            print("Validated restore file created:", args.output)
        elif args.command == "run":
            from .backup_scheduler import BackupManager
            engine = make_engine()
            try:
                manager = BackupManager(engine, config=config)
                result = manager.run_once("manual")
                print(result["status"], result.get("filename") or result.get("error_code") or "")
                if result["status"] != "success":
                    raise SystemExit(1)
            finally:
                engine.dispose()
    except BackupError as exc:
        raise SystemExit(exc.code) from None
    except (OSError, sqlite3.Error):
        raise SystemExit("backup_local_io_failed") from None


if __name__ == "__main__":
    main()
