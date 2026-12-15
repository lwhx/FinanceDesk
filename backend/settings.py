"""Encrypted configuration storage and transactional single-admin initialization.

The master key is separate from SQLite; loss of it must not silently reset an
existing installation. Back it up offline, separately from the database.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from sqlalchemy import delete, insert, select, update

from .db import system_settings, sessions
from .security import password_hash, verify_password, token_hash


class SettingsError(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch(
        r"scrypt:[0-9a-f]{32}:[0-9a-f]{64}", value) is not None


def validate_credentials(username, password):
    if (not isinstance(username, str) or not re.fullmatch(
            r"[\w.@-]{1,100}", username) or not isinstance(password, str)
            or not 10 <= len(password) <= 500):
        raise SettingsError("invalid_admin_credentials", 422)


class SettingsStore:
    def __init__(self, engine):
        self.engine = engine
        db = Path(engine.url.database).resolve()
        self.key_path = db.with_name(db.name + ".settings-key")
        self.key = None

    def _read_key(self, create=False):
        if create:
            try:
                fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as target:
                    target.write(secrets.token_bytes(32))
                    target.flush()
                    os.fsync(target.fileno())
                # Persist the directory entry before committing encrypted records.
                directory = os.open(self.key_path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except FileExistsError:
                pass
        try:
            fd = os.open(self.key_path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
                    raise SettingsError("settings_key_permissions", 503)
                key = source.read(33)
        except OSError:
            raise SettingsError("settings_key_missing_or_unreadable", 503) from None
        if len(key) != 32:
            raise SettingsError("settings_key_invalid", 503)
        return key

    @staticmethod
    def _aad(name, revision):
        return f"FinanceDesk/settings/v1/{name}/{revision}".encode()

    def _decode(self, row):
        if row is None:
            return None
        try:
            encrypted = base64.b64decode(row["ciphertext"], validate=True)
            clear = AESGCM(self.key).decrypt(encrypted[:12], encrypted[12:],
                                             self._aad(row["name"], row["revision"]))
            value = json.loads(clear)
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (InvalidTag, ValueError, TypeError):
            raise SettingsError("settings_decryption_failed", 503) from None

    def _row(self, conn, name):
        return conn.execute(select(system_settings).where(
            system_settings.c.name == name)).mappings().one_or_none()

    def read(self, name, conn=None):
        if conn is None:
            with self.engine.connect() as connection:
                return self.read(name, connection)
        return self._decode(self._row(conn, name))

    def versioned(self, name, conn=None):
        if conn is None:
            with self.engine.connect() as connection:
                return self.versioned(name, connection)
        row = self._row(conn, name)
        return self._decode(row), row["revision"] if row else 0

    def write(self, conn, name, value):
        """Call only in a BEGIN IMMEDIATE transaction; no public arbitrary-key API."""
        if not re.fullmatch(r"[a-z_]{1,64}", name) or not isinstance(value, dict):
            raise ValueError("invalid settings record")
        old = self._row(conn, name)
        revision = old["revision"] + 1 if old else 1
        nonce = secrets.token_bytes(12)
        encrypted = nonce + AESGCM(self.key).encrypt(nonce,
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode(),
            self._aad(name, revision))
        fields = dict(ciphertext=base64.b64encode(encrypted).decode(),
                      revision=revision, updated_at=int(time.time()))
        if old:
            conn.execute(update(system_settings).where(
                system_settings.c.name == name).values(**fields))
        else:
            conn.execute(insert(system_settings).values(name=name, **fields))

    def bootstrap(self, legacy_username="", legacy_hash=""):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            rows = conn.execute(select(system_settings)).mappings().all()
            self.key = self._read_key(create=not rows)
            # Fail closed on a corrupt or mismatched key; never replace credentials.
            for row in rows:
                self._decode(row)
            if not self.read("installation", conn):
                if rows:
                    raise SettingsError("settings_installation_missing", 503)
                self.write(conn, "installation", {"nonce": secrets.token_hex(32)})
                conn.execute(delete(sessions))
            if self.read("admin", conn) is None and legacy_hash:
                if not valid_hash(legacy_hash) or not 1 <= len(legacy_username) <= 100:
                    raise SettingsError("invalid_legacy_admin", 503)
                self.write(conn, "admin", {"username": legacy_username, "password_hash": legacy_hash})
                conn.execute(delete(sessions))

    def open_existing(self):
        """CLI access must not create a key or initialize a missing database."""
        self.key = self._read_key()
        if not self.read("installation"):
            raise SettingsError("settings_installation_missing", 503)

    def initialized(self):
        return self.read("admin") is not None

    def setup_code(self, conn=None):
        if conn is None:
            with self.engine.connect() as connection:
                return self.setup_code(connection)
        if self.read("admin", conn) is not None:
            raise SettingsError("already_initialized")
        nonce = self.read("installation", conn)["nonce"]
        return hmac.new(self.key, ("setup/v1/" + nonce).encode(),
                        hashlib.sha256).hexdigest()[:32]

    def initialize(self, username, password, code):
        validate_credentials(username, password)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if not hmac.compare_digest(code.encode(), self.setup_code(conn).encode()):
                raise SettingsError("invalid_setup_code", 403)
            self.write(conn, "admin", {"username": username,
                                        "password_hash": password_hash(password)})
            conn.execute(delete(sessions))

    def login(self, username, password):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin = self.read("admin", conn)
            if admin is None:
                raise SettingsError("setup_required", 409)
            good = verify_password(password, admin["password_hash"])
            if not hmac.compare_digest(username.encode(), admin["username"].encode()) or not good:
                raise SettingsError("invalid_credentials", 401)
            token = secrets.token_urlsafe(32)
            now = int(time.time())
            conn.execute(delete(sessions).where(sessions.c.expires_at <= now))
            conn.execute(insert(sessions).values(token_hash=token_hash(token), expires_at=now+86400))
            return token, admin["username"]

    def verify_admin_password(self, password):
        admin = self.read("admin")
        if not admin or not verify_password(password, admin["password_hash"]):
            raise SettingsError("invalid_current_password", 403)

    def change_admin(self, token, current_password, username, new_password):
        validate_credentials(username, new_password)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            expires = conn.execute(select(sessions.c.expires_at).where(
                sessions.c.token_hash == token_hash(token))).scalar_one_or_none()
            if expires is None or expires <= int(time.time()):
                raise SettingsError("login_required", 401)
            admin = self.read("admin", conn)
            if not admin or not verify_password(current_password, admin["password_hash"]):
                raise SettingsError("invalid_current_password", 403)
            self.write(conn, "admin", {"username": username,
                                        "password_hash": password_hash(new_password)})
            conn.execute(delete(sessions))
