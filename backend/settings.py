"""数据库持久化配置中心：强类型校验、敏感字段加密、线程安全缓存与变更订阅。"""
import base64
import binascii
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, time as clock_time, timezone
from threading import RLock
from typing import Any, Callable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .crypto import ConfigCrypto, CryptoError
from .db import (
    admin_users,
    app_settings,
    backup_runs,
    mcp_tokens,
    monitor_incidents,
    notification_attempts,
    notification_batches,
    sessions,
)
from .security import password_hash, token_hash
from .notifications import alert_text, SERVERCHAN_TURBO_RE, SERVERCHAN_APP_RE, SERVERCHAN_MAX_RE
from .report_spaces import SESSIONS

MONITOR_RULE_KEYS = (
    "report_missing",
    "pre_market_missing",
    "intraday_missing",
    "calendar_missing",
    "mcp_publish",
    "oauth_refresh",
    "oauth_expiring",
    "oauth_expired",
    "credential_deadline",
    "backup_drill",
    "disk_space",
    "backup_failed",
    "backup_overdue",
    "backup_retention",
)

LEGACY_ENV_KEYS = (
    "ADMIN_USERNAME",
    "ADMIN_PASSWORD_HASH",
    "WEB_ORIGIN",
    "MCP_BEARER_TOKEN",
    "WEBDAV_BACKUP_ENABLED",
    "WEBDAV_URL",
    "WEBDAV_USERNAME",
    "WEBDAV_PASSWORD",
    "WEBDAV_BACKUP_KEY",
    "WEBDAV_BACKUP_TIME",
    "WEBDAV_KEEP",
    "WEBDAV_TIMEOUT",
    "MONITOR_ENABLED",
    "MONITOR_REPORT_DEADLINE",
    "MONITOR_DISK_USED_PCT",
    "MONITOR_MIN_FREE_MIB",
    "NOTIFY_ENABLED",
    "NOTIFY_SERVERCHAN_SENDKEY",
    "NOTIFY_TELEGRAM_BOT_TOKEN",
    "NOTIFY_TELEGRAM_CHAT_ID",
    "NOTIFY_DAILY_LIMIT",
)

SECRET_KEYS = frozenset({
    "system.install_nonce",
    "backup.webdav_password",
    "backup.encryption_key",
    "notify.serverchan_sendkey",
    "notify.telegram_bot_token",
    "notify.telegram_chat_id",
})

TELEGRAM_TOKEN_RE = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,150}")
TELEGRAM_CHAT_RE = re.compile(r"-?[0-9]{1,20}")
HHMM_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}$")


class SettingsError(Exception):
    """配置校验或状态冲突异常，仅返回稳定错误码。"""

    def __init__(self, code: str, status: int = 422):
        self.code = code
        self.status = status
        super().__init__(code)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_username(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_username")
    text = value.strip()
    if not USERNAME_RE.fullmatch(text):
        raise SettingsError("invalid_username")
    return text


def validate_password_strength(password: str) -> str:
    if not isinstance(password, str) or len(password) < 10 or len(password) > 500:
        raise SettingsError("weak_password")
    return password


def validate_site_name(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_site_name")
    text = value.strip()
    if not text or len(text) > 64:
        raise SettingsError("invalid_site_name")
    return text


def validate_timezone(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        raise SettingsError("invalid_timezone")
    text = value.strip()
    try:
        ZoneInfo(text)
    except ZoneInfoNotFoundError:
        raise SettingsError("invalid_timezone") from None
    return text


def validate_origin(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_web_origin")
    origin = value.strip().rstrip("/")
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise SettingsError("invalid_web_origin")
    try:
        _ = parsed.port
    except ValueError:
        raise SettingsError("invalid_web_origin") from None
    return origin


def is_insecure_http_origin(origin: str) -> bool:
    """判断是否为非本机回环的明文 HTTP 地址，用于前端安全提示。"""
    parsed = urlsplit((origin or "").strip())
    return parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "testserver")


def validate_public_url(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_public_url")
    text = value.strip()
    if not text:
        return ""
    if len(text) > 500:
        raise SettingsError("invalid_public_url")
    parsed = urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise SettingsError("invalid_public_url")
    try:
        _ = parsed.port
    except ValueError:
        raise SettingsError("invalid_public_url") from None
    return text


def validate_hhmm(value: str, error_code: str = "invalid_time") -> str:
    if not isinstance(value, str) or not HHMM_RE.fullmatch(value.strip()):
        raise SettingsError(error_code)
    text = value.strip()
    try:
        clock_time.fromisoformat(text)
    except ValueError:
        raise SettingsError(error_code) from None
    return text


def webdav_host_key(url: str) -> tuple[str, str, int | None] | None:
    """提取 WebDAV 地址的主机标识（scheme, hostname, port），用于防止跨域名复用旧密码。"""
    text = (url or "").strip()
    if not text:
        return None
    parsed = urlsplit(text)
    if not parsed.scheme or not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    return (parsed.scheme.lower(), parsed.hostname.lower(), port)


def validate_webdav_url(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_webdav_url")
    text = value.strip()
    if not text:
        return ""
    parsed = urlsplit(text)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.strip("/")
    ):
        raise SettingsError("invalid_webdav_url")
    try:
        _ = parsed.port
    except ValueError:
        raise SettingsError("invalid_webdav_url") from None
    return text.rstrip("/") + "/"


def validate_backup_key(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_backup_key")
    text = value.strip()
    if not text:
        return ""
    try:
        raw = base64.b64decode(text, altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise SettingsError("invalid_backup_key") from None
    if len(raw) != 32:
        raise SettingsError("invalid_backup_key")
    return text


def generate_backup_key() -> str:
    """生成 32 字节 Base64URL WebDAV 备份加密密钥。"""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def validate_serverchan_key(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_serverchan_sendkey")
    text = value.strip()
    if not text:
        return ""
    if not (SERVERCHAN_TURBO_RE.fullmatch(text) or SERVERCHAN_APP_RE.fullmatch(text) or SERVERCHAN_MAX_RE.fullmatch(text)):
        raise SettingsError("invalid_serverchan_sendkey")
    return text


def validate_telegram_token(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_telegram_bot_token")
    text = value.strip()
    if not text:
        return ""
    if not TELEGRAM_TOKEN_RE.fullmatch(text):
        raise SettingsError("invalid_telegram_bot_token")
    return text


def validate_telegram_chat_id(value: str) -> str:
    if not isinstance(value, str):
        raise SettingsError("invalid_telegram_chat_id")
    text = value.strip()
    if not text:
        return ""
    if not TELEGRAM_CHAT_RE.fullmatch(text):
        raise SettingsError("invalid_telegram_chat_id")
    return text


def default_rules() -> dict[str, bool]:
    # Keep existing installations quiet until each new delivery is configured.
    return {k: k not in ("pre_market_missing", "intraday_missing", "credential_deadline", "backup_drill") for k in MONITOR_RULE_KEYS}


def validate_rules_map(value: Any) -> dict[str, bool]:
    if not isinstance(value, dict):
        raise SettingsError("invalid_monitor_rules")
    unknown = set(value) - set(MONITOR_RULE_KEYS)
    if unknown:
        raise SettingsError("invalid_monitor_rules")
    result = default_rules()
    for k, v in value.items():
        if not isinstance(v, bool):
            raise SettingsError("invalid_monitor_rules")
        result[k] = v
    return result


def validate_report_sessions(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or any(item not in SESSIONS for item in value):
        raise SettingsError("invalid_report_sessions")
    return tuple(session for session in SESSIONS if session in value)


def validate_events_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise SettingsError("invalid_notify_events")
    seen = set()
    result = []
    for item in value:
        if not isinstance(item, str) or item not in MONITOR_RULE_KEYS:
            raise SettingsError("invalid_notify_events")
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


@dataclass(frozen=True)
class GeneralSettings:
    site_name: str = "FinanceDesk"
    timezone: str = "Asia/Shanghai"
    web_origin: str = "http://localhost:18765"
    env_migrated: bool = False


@dataclass(frozen=True)
class McpSettings:
    enabled: bool = True
    public_url: str = ""


def backup_revision(conn):
    raw = conn.scalar(select(app_settings.c.value).where(app_settings.c.key == "backup.revision"))
    return json.loads(raw) if raw else "initial"


def backup_target_after(conn):
    raw = conn.scalar(select(app_settings.c.value).where(app_settings.c.key == "backup.target_after_id"))
    return int(raw or 0)


def backup_schedule_start(conn, tz):
    # Keep the instant (not just the day) for catch-up runs enabled after the
    # scheduled time. Older installations can use the target cutoff timestamp.
    activated = conn.scalar(select(func.max(app_settings.c.updated_at)).where(
        app_settings.c.key.in_(("backup.target_after_id", "backup.activated"))))
    if activated:
        try:
            start = datetime.fromisoformat(activated)
            if start.tzinfo:
                return start.astimezone(tz)
        except (TypeError, ValueError, OverflowError):
            pass
    return None


@dataclass(frozen=True)
class BackupSettings:
    enabled: bool = False
    webdav_url: str = ""
    webdav_username: str = ""
    webdav_password: str = field(default="", repr=False)
    encryption_key: str = field(default="", repr=False)
    schedule_time: str = "03:00"
    keep: int = 0
    timeout: int = 60
    revision: str = "initial"


@dataclass(frozen=True)
class NotifySettings:
    enabled: bool = False
    serverchan_sendkey: str = field(default="", repr=False)
    telegram_bot_token: str = field(default="", repr=False)
    telegram_chat_id: str = field(default="", repr=False)
    daily_limit: int = 5
    events: tuple[str, ...] = MONITOR_RULE_KEYS
    report_sessions: tuple[str, ...] = ()
    report_updates: bool = False
    report_excerpt: bool = False
    revision: str = "initial"


@dataclass(frozen=True)
class MonitorSettings:
    enabled: bool = True
    report_deadline: str = "21:30"
    pre_market_deadline: str = "09:15"
    intraday_deadline: str = "10:15"
    disk_used_pct: int = 90
    min_free_mib: int = 512
    rules: dict[str, bool] = field(default_factory=default_rules)

    @property
    def revision(self) -> str:
        return hashlib.sha256(json.dumps(vars(self), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class SettingsSnapshot:
    general: GeneralSettings = field(default_factory=GeneralSettings)
    mcp: McpSettings = field(default_factory=McpSettings)
    backup: BackupSettings = field(default_factory=BackupSettings)
    notify: NotifySettings = field(default_factory=NotifySettings)
    monitor: MonitorSettings = field(default_factory=MonitorSettings)


def detect_legacy_env(env=None) -> list[str]:
    """返回环境中仍存在且非空的旧版业务配置键名（绝不返回值）。"""
    source = os.environ if env is None else env
    return [k for k in LEGACY_ENV_KEYS if source.get(k, "").strip()]


class SettingsStore:
    """SQLite 持久化配置中心，带内存快照缓存与变更回调。"""

    def __init__(self, engine, crypto: ConfigCrypto, default_origin: str = "http://localhost:18765"):
        self.engine = engine
        self.crypto = crypto
        self.default_origin = validate_origin(default_origin)
        self._lock = RLock()
        self._listeners: list[Callable[[str, SettingsSnapshot], None]] = []
        self._snapshot = SettingsSnapshot(general=GeneralSettings(web_origin=self.default_origin))
        self.reload()

    def subscribe(self, listener: Callable[[str, SettingsSnapshot], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

    def _notify(self, section: str, snap: SettingsSnapshot) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            fn(section, snap)

    def snapshot(self) -> SettingsSnapshot:
        with self._lock:
            return self._snapshot

    def _decode_settings(self, rows):
        raw: dict[str, Any] = {}
        for row in rows:
            key = row["key"]
            val = row["value"]
            if row["is_secret"]:
                try:
                    plain = self.crypto.decrypt(key, val) if val else ""
                except CryptoError:
                    raise CryptoError("master_key_mismatch") from None
                raw[key] = plain
            else:
                try:
                    raw[key] = json.loads(val)
                except (ValueError, TypeError):
                    raw[key] = val
        return raw

    def reload(self) -> SettingsSnapshot:
        """从数据库加载全部配置，解密敏感字段并更新线程安全快照。"""
        with self.engine.connect() as conn:
            snap = self.read_snapshot(conn)
        with self._lock:
            self._snapshot = snap
        return snap

    def read_snapshot(self, conn) -> SettingsSnapshot:
        """Read against the caller's transaction without updating the live cache."""
        raw = self._decode_settings(conn.execute(select(app_settings).where(~app_settings.c.key.like("history.%"))).mappings())
        web_origin = raw.get("system.web_origin") or self.default_origin
        try:
            web_origin = validate_origin(web_origin)
        except SettingsError:
            web_origin = self.default_origin

        tz = raw.get("system.timezone") or "Asia/Shanghai"
        try:
            tz = validate_timezone(tz)
        except SettingsError:
            tz = "Asia/Shanghai"

        site_name = raw.get("system.site_name") or "FinanceDesk"
        if not isinstance(site_name, str) or not site_name.strip():
            site_name = "FinanceDesk"

        general = GeneralSettings(
            site_name=site_name[:64],
            timezone=tz,
            web_origin=web_origin,
            env_migrated=bool(raw.get("system.env_migrated", False)),
        )
        mcp = McpSettings(
            enabled=bool(raw.get("mcp.enabled", True)),
            public_url=str(raw.get("mcp.public_url", "") or ""),
        )
        backup = BackupSettings(
            enabled=bool(raw.get("backup.enabled", False)),
            webdav_url=str(raw.get("backup.webdav_url", "") or ""),
            webdav_username=str(raw.get("backup.webdav_username", "") or ""),
            webdav_password=str(raw.get("backup.webdav_password", "") or ""),
            encryption_key=str(raw.get("backup.encryption_key", "") or ""),
            schedule_time=str(raw.get("backup.schedule_time", "03:00") or "03:00"),
            keep=int(raw.get("backup.keep", 0)),
            timeout=int(raw.get("backup.timeout", 60)),
            revision=raw.get("backup.revision", "initial"),
        )
        notify = self._notify_settings(raw)
        rules_raw = raw.get("monitor.rules")
        try:
            rules = validate_rules_map(rules_raw) if rules_raw is not None else default_rules()
        except SettingsError:
            rules = default_rules()
        monitor = MonitorSettings(
            enabled=bool(raw.get("monitor.enabled", True)),
            report_deadline=str(raw.get("monitor.report_deadline", "21:30") or "21:30"),
            pre_market_deadline=str(raw.get("monitor.pre_market_deadline", "09:15") or "09:15"),
            intraday_deadline=str(raw.get("monitor.intraday_deadline", "10:15") or "10:15"),
            disk_used_pct=int(raw.get("monitor.disk_used_pct", 90)),
            min_free_mib=int(raw.get("monitor.min_free_mib", 512)),
            rules=rules,
        )
        return SettingsSnapshot(general=general, mcp=mcp, backup=backup, notify=notify, monitor=monitor)

    def _upsert_entries(self, conn, items: dict[str, Any]) -> None:
        now = _utc_now()
        for key, value in items.items():
            is_secret = 1 if key in SECRET_KEYS else 0
            if is_secret:
                stored = self.crypto.encrypt(key, str(value)) if value else ""
            else:
                stored = json.dumps(value, ensure_ascii=False)
            stmt = sqlite_insert(app_settings).values(
                key=key,
                value=stored,
                is_secret=is_secret,
                updated_at=now,
            )
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=[app_settings.c.key],
                    set_={
                        "value": stmt.excluded.value,
                        "is_secret": stmt.excluded.is_secret,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
            )

    # ---------- 管理员与初始化 ----------

    def is_initialized(self) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(select(admin_users.c.id).limit(1)).first()
            return row is not None

    def get_admin(self) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(admin_users).order_by(admin_users.c.id.asc()).limit(1)).mappings().first()
            return dict(row) if row is not None else None

    def get_setup_code(self) -> str:
        """获取或生成一次性服务器初始化授权码；系统完成初始化后自动拒绝。"""
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if conn.execute(select(admin_users.c.id).limit(1)).first() is not None:
                raise SettingsError("already_initialized", status=409)
            row = conn.execute(
                select(app_settings.c.value).where(app_settings.c.key == "system.install_nonce")
            ).scalar_one_or_none()
            if row:
                nonce = self.crypto.decrypt("system.install_nonce", row)
            else:
                nonce = secrets.token_hex(32)
                self._upsert_entries(conn, {"system.install_nonce": nonce})
        return self.crypto.derive_setup_code(nonce)

    def create_initial_admin(
        self,
        username: str,
        password: str,
        timezone_name: str = "Asia/Shanghai",
        web_origin: str | None = None,
        site_name: str = "FinanceDesk",
    ) -> dict[str, Any]:
        """在写锁事务内原子创建首位管理员并保存初始基础设置，防止并发抢注。"""
        clean_user = validate_username(username)
        validate_password_strength(password)
        clean_tz = validate_timezone(timezone_name)
        clean_origin = validate_origin(web_origin or self.default_origin)
        clean_site = validate_site_name(site_name)
        hashed = password_hash(password)
        now = _utc_now()
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            exists = conn.execute(select(admin_users.c.id).limit(1)).first()
            if exists is not None:
                raise SettingsError("already_initialized", status=409)
            conn.execute(
                insert(admin_users).values(
                    username=clean_user,
                    password_hash=hashed,
                    created_at=now,
                    updated_at=now,
                )
            )
            self._upsert_entries(
                conn,
                {
                    "system.site_name": clean_site,
                    "system.timezone": clean_tz,
                    "system.web_origin": clean_origin,
                },
            )
            # 初始化完成后立即删除安装 nonce，使一次性初始化授权码永久失效
            conn.execute(delete(app_settings).where(app_settings.c.key == "system.install_nonce"))
        snap = self.reload()
        self._notify("system", snap)
        return {"username": clean_user, "site_name": clean_site, "timezone": clean_tz, "web_origin": clean_origin}

    def update_admin_username(self, new_username: str) -> str:
        clean = validate_username(new_username)
        now = _utc_now()
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin = conn.execute(select(admin_users.c.id).order_by(admin_users.c.id.asc()).limit(1)).scalar_one_or_none()
            if admin is None:
                raise SettingsError("not_initialized", status=409)
            conn.execute(update(admin_users).where(admin_users.c.id == admin).values(username=clean, updated_at=now))
            conn.execute(delete(sessions))
        return clean

    def update_admin_password(self, new_password: str) -> None:
        validate_password_strength(new_password)
        hashed = password_hash(new_password)
        now = _utc_now()
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin = conn.execute(select(admin_users.c.id).order_by(admin_users.c.id.asc()).limit(1)).scalar_one_or_none()
            if admin is None:
                raise SettingsError("not_initialized", status=409)
            conn.execute(
                update(admin_users).where(admin_users.c.id == admin).values(password_hash=hashed, updated_at=now)
            )
            conn.execute(delete(sessions))

    # ---------- 基础设置 ----------

    def get_general_public(self, env=None) -> dict[str, Any]:
        g = self.snapshot().general
        admin = self.get_admin()
        return {
            "site_name": g.site_name,
            "timezone": g.timezone,
            "web_origin": g.web_origin,
            "admin_username": admin["username"] if admin else None,
            "legacy_env_keys": detect_legacy_env(env),
        }

    def update_general(
        self,
        site_name: str | None = None,
        timezone_name: str | None = None,
        web_origin: str | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if site_name is not None:
            updates["system.site_name"] = validate_site_name(site_name)
        if timezone_name is not None:
            updates["system.timezone"] = validate_timezone(timezone_name)
        if web_origin is not None:
            updates["system.web_origin"] = validate_origin(web_origin)
        if updates:
            with self.engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                if "system.timezone" in updates:
                    current = self.read_snapshot(conn)
                    if current.backup.enabled and current.general.timezone != updates["system.timezone"]:
                        updates["backup.activated"] = True
                self._upsert_entries(conn, updates)
            snap = self.reload()
            self._notify("system", snap)
        return self.get_general_public()

    # ---------- MCP 设置 ----------

    def get_mcp_public(self) -> dict[str, Any]:
        m = self.snapshot().mcp
        return {"enabled": m.enabled, "public_url": m.public_url}

    def update_mcp(self, enabled: bool | None = None, public_url: str | None = None) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if enabled is not None:
            if not isinstance(enabled, bool):
                raise SettingsError("invalid_mcp_enabled")
            updates["mcp.enabled"] = enabled
        if public_url is not None:
            updates["mcp.public_url"] = validate_public_url(public_url)
        if updates:
            with self.engine.begin() as conn:
                self._upsert_entries(conn, updates)
            snap = self.reload()
            self._notify("mcp", snap)
        return self.get_mcp_public()

    # ---------- WebDAV 备份设置 ----------

    def get_backup_public(self) -> dict[str, Any]:
        b = self.snapshot().backup
        return {
            "revision": b.revision,
            "enabled": b.enabled,
            "webdav_url": b.webdav_url,
            "webdav_username": b.webdav_username,
            "webdav_password_set": bool(b.webdav_password),
            "encryption_key_set": bool(b.encryption_key),
            "schedule_time": b.schedule_time,
            "keep": b.keep,
            "timeout": b.timeout,
        }

    def update_backup(
        self,
        *,
        revision: str | None = None,
        enabled: bool | None = None,
        webdav_url: str | None = None,
        webdav_username: str | None = None,
        webdav_password: str | None = None,
        clear_password: bool = False,
        encryption_key: str | None = None,
        clear_encryption_key: bool = False,
        generate_key: bool = False,
        schedule_time: str | None = None,
        keep: int | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        current = self.snapshot().backup
        if revision is not None and revision != current.revision:
            raise SettingsError("backup_settings_changed", status=409)
        new_enabled = current.enabled if enabled is None else enabled
        if not isinstance(new_enabled, bool):
            raise SettingsError("invalid_backup_enabled")
        new_url = current.webdav_url if webdav_url is None else validate_webdav_url(webdav_url)
        new_user = current.webdav_username if webdav_username is None else webdav_username.strip()
        if len(new_user) > 200:
            raise SettingsError("invalid_webdav_username")

        if clear_password:
            new_password = ""
        elif webdav_password is not None:
            if len(webdav_password) > 500:
                raise SettingsError("invalid_webdav_password")
            new_password = webdav_password
        else:
            # 防止修改目标域名/端口后静默将旧密码发送给新主机
            old_host = webdav_host_key(current.webdav_url)
            new_host = webdav_host_key(new_url)
            if current.webdav_password and new_host is not None and old_host is not None and new_host != old_host:
                raise SettingsError("webdav_password_required_for_new_host")
            new_password = current.webdav_password

        generated_key = None
        if generate_key:
            generated_key = generate_backup_key()
            new_key = generated_key
        elif clear_encryption_key:
            new_key = ""
        elif encryption_key is not None:
            new_key = validate_backup_key(encryption_key)
        else:
            new_key = current.encryption_key

        new_time = current.schedule_time if schedule_time is None else validate_hhmm(schedule_time, "invalid_backup_time")
        new_keep = current.keep if keep is None else keep
        if isinstance(new_keep, bool) or not isinstance(new_keep, int) or not 0 <= new_keep <= 3650:
            raise SettingsError("invalid_backup_keep")
        new_timeout = current.timeout if timeout is None else timeout
        if isinstance(new_timeout, bool) or not isinstance(new_timeout, int) or not 5 <= new_timeout <= 300:
            raise SettingsError("invalid_backup_timeout")

        if new_enabled and not (new_url and new_user and new_password and new_key):
            raise SettingsError("incomplete_backup_config")

        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if backup_revision(conn) != current.revision:
                raise SettingsError("backup_settings_changed", status=409)
            # The scheduler claims each run under the same SQLite write lock.
            # Even a late success from the previous destination stays historical.
            previous = (current.webdav_url.rstrip("/"), current.webdav_username,
                        current.webdav_password, current.encryption_key)
            if (new_url.rstrip("/"), new_user, new_password, new_key) != previous:
                last_run = conn.scalar(select(func.max(backup_runs.c.id))) or 0
                self._upsert_entries(conn, {"backup.target_after_id": last_run})
            if new_enabled and (not current.enabled or new_time != current.schedule_time):
                # A newly earlier schedule may already be due. Do not reset its
                # grace period for unrelated edits such as retention or timeout.
                self._upsert_entries(conn, {"backup.activated": True})
            self._upsert_entries(
                conn,
                {
                    "backup.revision": secrets.token_hex(16),
                    "backup.enabled": new_enabled,
                    "backup.webdav_url": new_url,
                    "backup.webdav_username": new_user,
                    "backup.webdav_password": new_password,
                    "backup.encryption_key": new_key,
                    "backup.schedule_time": new_time,
                    "backup.keep": new_keep,
                    "backup.timeout": new_timeout,
                },
            )
        snap = self.reload()
        self._notify("backup", snap)
        result = self.get_backup_public()
        if generated_key is not None:
            result["generated_key"] = generated_key
        return result

    # ---------- 消息通知设置 ----------

    @staticmethod
    def _notify_settings(raw: dict[str, Any]) -> NotifySettings:
        events_raw = raw.get("notify.events")
        try:
            events = tuple(validate_events_list(events_raw)) if events_raw is not None else MONITOR_RULE_KEYS
        except SettingsError:
            events = MONITOR_RULE_KEYS
        try:
            report_sessions = validate_report_sessions(raw.get("notify.report_sessions", []))
        except SettingsError:
            report_sessions = ()
        return NotifySettings(
            enabled=bool(raw.get("notify.enabled", False)),
            serverchan_sendkey=str(raw.get("notify.serverchan_sendkey", "") or ""),
            telegram_bot_token=str(raw.get("notify.telegram_bot_token", "") or ""),
            telegram_chat_id=str(raw.get("notify.telegram_chat_id", "") or ""),
            daily_limit=int(raw.get("notify.daily_limit", 5)),
            events=events,
            report_sessions=report_sessions,
            report_updates=raw.get("notify.report_updates") is True,
            report_excerpt=raw.get("notify.report_excerpt") is True,
            revision=raw.get("notify.revision", "initial"),
        )

    def _read_notify(self, conn) -> NotifySettings:
        rows = conn.execute(select(app_settings).where(app_settings.c.key.like("notify.%"))).mappings()
        return self._notify_settings(self._decode_settings(rows))

    @staticmethod
    def _notify_public(n: NotifySettings) -> dict[str, Any]:
        return {
            "revision": n.revision,
            "enabled": n.enabled,
            "serverchan_configured": bool(n.serverchan_sendkey),
            "telegram_bot_token_set": bool(n.telegram_bot_token),
            "telegram_chat_id_set": bool(n.telegram_chat_id),
            "telegram_configured": bool(n.telegram_bot_token and n.telegram_chat_id),
            "daily_limit": n.daily_limit,
            "events": list(n.events),
            "report_sessions": list(n.report_sessions),
            "report_updates": n.report_updates,
            "report_excerpt": n.report_excerpt,
        }

    def get_notify_public(self) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return self._notify_public(self._read_notify(conn))

    @staticmethod
    def _resolve_notify(
        current: NotifySettings,
        *,
        enabled: bool | None = None,
        serverchan_sendkey: str | None = None,
        clear_serverchan: bool = False,
        telegram_bot_token: str | None = None,
        telegram_chat_id: str | None = None,
        clear_telegram: bool = False,
        daily_limit: int | None = None,
        events: list[str] | None = None,
        report_sessions: list[str] | None = None,
        report_updates: bool | None = None,
        report_excerpt: bool | None = None,
    ) -> NotifySettings:
        new_enabled = current.enabled if enabled is None else enabled
        if not isinstance(new_enabled, bool):
            raise SettingsError("invalid_notify_enabled")

        if clear_serverchan:
            new_sc = ""
        elif serverchan_sendkey is not None:
            new_sc = validate_serverchan_key(serverchan_sendkey)
        else:
            new_sc = current.serverchan_sendkey

        if clear_telegram:
            new_tg_token = ""
            new_tg_chat = ""
        else:
            new_tg_token = (
                current.telegram_bot_token
                if telegram_bot_token is None
                else validate_telegram_token(telegram_bot_token)
            )
            new_tg_chat = (
                current.telegram_chat_id
                if telegram_chat_id is None
                else validate_telegram_chat_id(telegram_chat_id)
            )
            if bool(new_tg_token) != bool(new_tg_chat):
                raise SettingsError("incomplete_telegram_config")

        new_limit = current.daily_limit if daily_limit is None else daily_limit
        if isinstance(new_limit, bool) or not isinstance(new_limit, int) or not 1 <= new_limit <= 100:
            raise SettingsError("invalid_notify_daily_limit")

        new_events = list(current.events) if events is None else validate_events_list(events)

        selected = current.report_sessions if report_sessions is None else validate_report_sessions(report_sessions)
        revisions = current.report_updates if report_updates is None else report_updates
        excerpt = current.report_excerpt if report_excerpt is None else report_excerpt
        if not isinstance(revisions, bool) or not isinstance(excerpt, bool):
            raise SettingsError("invalid_report_sessions")
        return NotifySettings(enabled=new_enabled, serverchan_sendkey=new_sc, telegram_bot_token=new_tg_token,
                              telegram_chat_id=new_tg_chat, daily_limit=new_limit, events=tuple(new_events),
                              report_sessions=selected, report_updates=revisions, report_excerpt=excerpt,
                              revision=current.revision)

    @staticmethod
    def _affected_batches(conn, current: NotifySettings, proposed: NotifySettings, *, stopped_rules=()):
        """Preview and write share the same cancellation criteria. Never expose a queued message."""
        from .report_notifications import report_ref

        disabled = current.enabled and not proposed.enabled
        changed = set()
        if disabled or current.serverchan_sendkey != proposed.serverchan_sendkey:
            changed.add("serverchan")
        if (disabled or current.telegram_bot_token != proposed.telegram_bot_token
                or current.telegram_chat_id != proposed.telegram_chat_id):
            changed.add("telegram")
        dropped_events = (set(current.events) - set(proposed.events)).union(stopped_rules)
        removed = (not set(current.report_sessions).issubset(proposed.report_sessions)
                   or (current.report_updates and not proposed.report_updates))
        if not changed and not dropped_events and not removed:
            return [], {}
        c = notification_batches.c
        affected, trimmed = [], {}
        if dropped_events:
            inc = monitor_incidents.c
            active = {r.id: r.message for r in conn.execute(
                select(inc.id, inc.message).where(inc.state == "active", inc.kind.not_in(dropped_events)))}
        for row in conn.execute(select(c.id, c.status, c.kind, c.channel, c.message,
                                       c.incident_ids, c.created_at, c.attempts)
                                .where(c.status.in_(("pending", "sending"))).order_by(c.id)):
            cancel = row.channel in changed
            if removed and row.kind == "report":
                ref = report_ref(row.message)
                cancel = (cancel or ref.get("report_type") not in proposed.report_sessions
                          or (ref["version"] > 1 and not proposed.report_updates))
            if dropped_events and not cancel and row.kind == "alert":
                # One batch may contain several independent incident types. Keep
                # the same queue item, retry window and attempt count for survivors.
                try:
                    ids = json.loads(row.incident_ids)
                    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
                        ids = []
                except ValueError:
                    ids = []
                retained = [(i, active[i]) for i in ids if i in active]
                if not retained:
                    cancel = True
                elif len(retained) != len(ids):
                    trimmed[row.id] = (row.created_at, retained)
            if cancel or row.id in trimmed:
                affected.append((row.id, row.status, row.kind, row.incident_ids, row.attempts))
        return affected, trimmed

    def update_notify(self, *, revision: str | None = None, impact_revision: str | None = None,
                      preview: bool = False, **changes) -> dict[str, Any]:
        # Serialize read/compare/write with publication and other tabs. Older callers
        # without a revision can still patch individual fields against the latest row.
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN" if preview else "BEGIN IMMEDIATE")
            current = self._read_notify(conn)
            if revision is not None and revision != current.revision:
                raise SettingsError("notification_settings_changed", status=409)
            proposed = self._resolve_notify(current, **changes)
            affected, trimmed = self._affected_batches(conn, current, proposed)
            # Include the exact survivor list, not just counts. A choice of a different
            # event to remove from the same batch must invalidate the old preview.
            marker = hashlib.sha256(json.dumps([affected, trimmed]).encode()).hexdigest()
            if preview:
                return {"impact_revision": marker, "affected": len(affected) - len(trimmed),
                        "trimmed": len(trimmed),
                        "reports": sum(row[2] == "report" for row in affected),
                        "sending": sum(row[1] == "sending" for row in affected)}
            if impact_revision is not None and impact_revision != marker:
                raise SettingsError("notification_queue_changed", status=409)
            if current == proposed:
                return self._notify_public(current)
            updated = self.apply_notify(conn, proposed, affected, trimmed)
        snap = self.reload()
        self._notify("notify", snap)
        return self._notify_public(updated)

    def apply_notify(self, conn, proposed, affected, trimmed):
        """Persist a validated change and its exact queue impact in one transaction."""
        updated = replace(proposed, revision=secrets.token_hex(16))
        self._upsert_entries(conn, {"notify." + k: v for k, v in vars(updated).items()})
        self.apply_queue(conn, affected, trimmed)
        return updated

    def apply_queue(self, conn, affected, trimmed):
        now = int(datetime.now(timezone.utc).timestamp())
        if trimmed:
            site = self.snapshot().general
            for identity, (created_at, retained) in trimmed.items():
                detected = datetime.fromtimestamp(created_at, ZoneInfo(site.timezone))
                conn.execute(update(notification_batches).where(notification_batches.c.id == identity)
                             .values(incident_ids=json.dumps([i for i, _ in retained]),
                                     message=alert_text(detected, site.timezone, site.site_name, retained)))
        expired = [item[0] for item in affected if item[0] not in trimmed]
        for start in range(0, len(expired), 500):
            ids = expired[start:start + 500]
            conn.execute(update(notification_attempts).where(
                notification_attempts.c.batch_id.in_(ids), notification_attempts.c.status == "sending"
            ).values(status="unknown", error_code="settings_changed"))
            conn.execute(update(notification_batches).where(
                notification_batches.c.id.in_(ids)
            ).values(status="expired", last_error="settings_changed", finished_at=now))

    # ---------- 系统监控设置 ----------

    def get_monitor_public(self) -> dict[str, Any]:
        m = self.snapshot().monitor
        return {
            "revision": m.revision,
            "enabled": m.enabled,
            "report_deadline": m.report_deadline,
            "pre_market_deadline": m.pre_market_deadline,
            "intraday_deadline": m.intraday_deadline,
            "disk_used_pct": m.disk_used_pct,
            "min_free_mib": m.min_free_mib,
            "rules": dict(m.rules),
        }

    def update_monitor(
        self,
        *,
        revision: str | None = None,
        enabled: bool | None = None,
        report_deadline: str | None = None,
        pre_market_deadline: str | None = None,
        intraday_deadline: str | None = None,
        disk_used_pct: int | None = None,
        min_free_mib: int | None = None,
        rules: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        current = self.snapshot().monitor
        if revision is not None and revision != current.revision:
            raise SettingsError("monitor_settings_changed", status=409)
        new_enabled = current.enabled if enabled is None else enabled
        if not isinstance(new_enabled, bool):
            raise SettingsError("invalid_monitor_enabled")
        new_deadline = (
            current.report_deadline
            if report_deadline is None
            else validate_hhmm(report_deadline, "invalid_report_deadline")
        )
        pre = current.pre_market_deadline if pre_market_deadline is None else validate_hhmm(
            pre_market_deadline, "invalid_pre_market_deadline")
        intra = current.intraday_deadline if intraday_deadline is None else validate_hhmm(
            intraday_deadline, "invalid_intraday_deadline")
        new_disk = current.disk_used_pct if disk_used_pct is None else disk_used_pct
        if isinstance(new_disk, bool) or not isinstance(new_disk, int) or not 50 <= new_disk <= 99:
            raise SettingsError("invalid_disk_used_pct")
        new_free = current.min_free_mib if min_free_mib is None else min_free_mib
        if isinstance(new_free, bool) or not isinstance(new_free, int) or not 0 <= new_free <= 1000000:
            raise SettingsError("invalid_min_free_mib")
        new_rules = dict(current.rules) if rules is None else validate_rules_map({**current.rules, **rules})

        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if self.read_snapshot(conn).monitor != current:
                raise SettingsError("monitor_settings_changed", status=409)
            self._upsert_entries(
                conn,
                {
                    "monitor.enabled": new_enabled,
                    "monitor.report_deadline": new_deadline,
                    "monitor.pre_market_deadline": pre,
                    "monitor.intraday_deadline": intra,
                    "monitor.disk_used_pct": new_disk,
                    "monitor.min_free_mib": new_free,
                    "monitor.rules": new_rules,
                },
            )
        snap = self.reload()
        self._notify("monitor", snap)
        return self.get_monitor_public()

    # ---------- 旧版环境变量一次性平滑迁移 ----------

    def bootstrap_from_legacy_env(self, env=None) -> bool:
        """若尚未初始化且检测到旧版 ADMIN_PASSWORD_HASH，则幂等导入所有合法旧环境变量。"""
        source = os.environ if env is None else env
        legacy_hash = source.get("ADMIN_PASSWORD_HASH", "").strip()
        if not legacy_hash.startswith("scrypt:"):
            return False

        now = _utc_now()
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if conn.execute(select(admin_users.c.id).limit(1)).first() is not None:
                return False

            raw_user = source.get("ADMIN_USERNAME", "admin").strip() or "admin"
            try:
                username = validate_username(raw_user)
            except SettingsError:
                username = "admin"
            conn.execute(
                insert(admin_users).values(
                    username=username,
                    password_hash=legacy_hash,
                    created_at=now,
                    updated_at=now,
                )
            )

            items: dict[str, Any] = {"system.env_migrated": True}
            origin_raw = source.get("WEB_ORIGIN", "").strip()
            if origin_raw:
                try:
                    items["system.web_origin"] = validate_origin(origin_raw)
                except SettingsError:
                    pass

            # WebDAV 迁移
            wd_enabled = source.get("WEBDAV_BACKUP_ENABLED", "0").strip() == "1"
            wd_url_raw = source.get("WEBDAV_URL", "").strip()
            wd_user = source.get("WEBDAV_USERNAME", "").strip()
            wd_pass = source.get("WEBDAV_PASSWORD", "")
            wd_key_raw = source.get("WEBDAV_BACKUP_KEY", "").strip()
            wd_url = ""
            if wd_url_raw:
                try:
                    wd_url = validate_webdav_url(wd_url_raw)
                except SettingsError:
                    wd_enabled = False
            wd_key = ""
            if wd_key_raw:
                try:
                    wd_key = validate_backup_key(wd_key_raw)
                except SettingsError:
                    wd_enabled = False
            if wd_enabled and not (wd_url and wd_user and wd_pass and wd_key):
                wd_enabled = False
            items["backup.enabled"] = wd_enabled
            if wd_enabled:
                items["backup.activated"] = True
            if wd_url:
                items["backup.webdav_url"] = wd_url
            if wd_user:
                items["backup.webdav_username"] = wd_user
            if wd_pass:
                items["backup.webdav_password"] = wd_pass
            if wd_key:
                items["backup.encryption_key"] = wd_key
            wd_time = source.get("WEBDAV_BACKUP_TIME", "").strip()
            if wd_time:
                try:
                    items["backup.schedule_time"] = validate_hhmm(wd_time)
                except SettingsError:
                    pass
            for env_key, setting_key, lo, hi in (
                ("WEBDAV_KEEP", "backup.keep", 0, 3650),
                ("WEBDAV_TIMEOUT", "backup.timeout", 5, 300),
            ):
                raw_int = source.get(env_key, "").strip()
                if raw_int:
                    try:
                        val = int(raw_int)
                        if lo <= val <= hi:
                            items[setting_key] = val
                    except ValueError:
                        pass

            # Monitor 迁移
            if source.get("MONITOR_ENABLED", "").strip() in ("0", "1"):
                items["monitor.enabled"] = source.get("MONITOR_ENABLED", "1").strip() == "1"
            deadline_raw = source.get("MONITOR_REPORT_DEADLINE", "").strip()
            if deadline_raw:
                try:
                    items["monitor.report_deadline"] = validate_hhmm(deadline_raw)
                except SettingsError:
                    pass
            for env_key, setting_key, lo, hi in (
                ("MONITOR_DISK_USED_PCT", "monitor.disk_used_pct", 50, 99),
                ("MONITOR_MIN_FREE_MIB", "monitor.min_free_mib", 0, 1000000),
            ):
                raw_int = source.get(env_key, "").strip()
                if raw_int:
                    try:
                        val = int(raw_int)
                        if lo <= val <= hi:
                            items[setting_key] = val
                    except ValueError:
                        pass

            # Notify 迁移
            if source.get("NOTIFY_ENABLED", "").strip() in ("0", "1"):
                items["notify.enabled"] = source.get("NOTIFY_ENABLED", "0").strip() == "1"
            sc_raw = source.get("NOTIFY_SERVERCHAN_SENDKEY", "").strip()
            if sc_raw:
                try:
                    items["notify.serverchan_sendkey"] = validate_serverchan_key(sc_raw)
                except SettingsError:
                    pass
            tg_tok = source.get("NOTIFY_TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = source.get("NOTIFY_TELEGRAM_CHAT_ID", "").strip()
            if tg_tok and tg_chat:
                try:
                    items["notify.telegram_bot_token"] = validate_telegram_token(tg_tok)
                    items["notify.telegram_chat_id"] = validate_telegram_chat_id(tg_chat)
                except SettingsError:
                    pass
            limit_raw = source.get("NOTIFY_DAILY_LIMIT", "").strip()
            if limit_raw:
                try:
                    val = int(limit_raw)
                    if 1 <= val <= 100:
                        items["notify.daily_limit"] = val
                except ValueError:
                    pass

            self._upsert_entries(conn, items)

            # MCP Bearer Token 迁移（可选）
            legacy_bearer = source.get("MCP_BEARER_TOKEN", "").strip()
            if len(legacy_bearer) >= 32:
                hashed_token = token_hash(legacy_bearer)
                exists_tok = conn.execute(
                    select(mcp_tokens.c.id).where(mcp_tokens.c.token_hash == hashed_token)
                ).first()
                if exists_tok is None:
                    conn.execute(
                        insert(mcp_tokens).values(
                            name="Legacy Env Token",
                            token_prefix=legacy_bearer[:8],
                            token_hash=hashed_token,
                            status="active",
                            created_at=now,
                        )
                    )

        self.reload()
        return True
