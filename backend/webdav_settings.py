"""WebDAV configuration persistence and safe runtime reconfiguration."""
import base64
import secrets
from dataclasses import replace
from datetime import time as clock
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from .settings import SettingsError
from .webdav_backup import BackupConfig, BackupError, WebDAV, legacy_webdav_values


class WebdavInput(BaseModel):
    revision: int = Field(ge=1)
    enabled: bool
    url: str = Field(max_length=2048)
    username: str = Field(max_length=256)
    password: str | None = Field(default=None, max_length=4096)
    key: str | None = Field(default=None, max_length=128)
    schedule: str = Field(pattern=r"^[0-9]{2}:[0-9]{2}$")
    keep: int = Field(ge=0, le=3650)
    timeout: int = Field(ge=5, le=300)


def initialize_webdav(store):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if store.read("webdav", conn) is None:
            store.write(conn, "webdav", legacy_webdav_values())


def runtime_state(values):
    if not values.get("enabled"):
        return False, None, None
    try:
        return True, BackupConfig.from_values(values), None
    except BackupError as exc:
        return True, None, exc.code


def valid_key(key):
    try:
        return len(base64.b64decode(key, altchars=b"-_", validate=True)) == 32
    except (ValueError, TypeError):
        return False


def validated_url(url):
    if not url:
        return
    try:
        u = urlsplit(url)
        if (u.scheme != "https" or not u.hostname or u.username is not None
                or u.password is not None or u.query or u.fragment
                or not u.path.strip("/")):
            raise ValueError()
        _ = u.port
    except ValueError:
        raise SettingsError("invalid_webdav_url", 422) from None


def public_settings(store):
    values, revision = store.versioned("webdav")
    enabled, config, error = runtime_state(values)

    def number(name, default, minimum, maximum):
        try:
            v = int(values[name])
            return v if minimum <= v <= maximum else default
        except (ValueError, TypeError, KeyError):
            return default

    return {"revision": revision, "enabled": enabled, "configured": config is not None,
            "config_error": error, "url": values.get("url", ""),
            "username": values.get("username", ""),
            "password_configured": bool(values.get("password")),
            "key_configured": valid_key(values.get("key", "")),
            "schedule": values.get("schedule", "03:00"),
            "keep": number("keep", 0, 0, 3650), "timeout": number("timeout", 60, 5, 300)}


def save_settings(store, manager, body):
    def save():
        with store.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            old, revision = store.versioned("webdav", conn)
            if body.revision != revision:
                raise SettingsError("settings_conflict")
            values = body.model_dump(exclude={"revision"})
            values["url"] = values["url"].strip()
            validated_url(values["url"])
            try:
                clock.fromisoformat(values["schedule"])
            except ValueError:
                raise SettingsError("invalid_backup_schedule", 422) from None
            if values["password"] is None:
                values["password"] = old.get("password", "")
            old_key = old.get("key", "")
            requested_key = values["key"]
            if valid_key(old_key):
                if requested_key and requested_key != old_key:
                    raise SettingsError("backup_key_rotation_not_supported")
                values["key"] = old_key
            else:
                values["key"] = requested_key or base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
                if not valid_key(values["key"]):
                    raise SettingsError("invalid_backup_key", 422)
            state = runtime_state(values)
            if state[0] and state[1] is None:
                raise SettingsError("invalid_webdav_config", 422)
            store.write(conn, "webdav", values)
            return state

    try:
        manager.reconfigure(save)
    except BackupError as exc:
        raise SettingsError(exc.code) from None
    return public_settings(store)


def test_connection(store):
    try:
        config = BackupConfig.from_values(store.read("webdav"))
        with WebDAV(replace(config, timeout=min(config.timeout, 15))) as dav:
            names = dav.list_backups()
        return {"success": True, "verified": "list_access", "backup_count": len(names)}
    except BackupError as exc:
        raise SettingsError(exc.code, 422) from None


def export_key(store, current_password):
    store.verify_admin_password(current_password)
    key = store.read("webdav").get("key", "")
    if not valid_key(key):
        raise SettingsError("backup_key_missing")
    return {"key": key}
