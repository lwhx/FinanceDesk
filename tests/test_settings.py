"""阶段 1 测试：主密钥加解密（AAD 防篡改）、持久化配置中心、热回调与旧版迁移。"""
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import select

from backend.crypto import ConfigCrypto, CryptoError, generate_master_key, parse_master_key
from backend.db import admin_users, app_settings, make_engine, mcp_tokens, metadata
from backend.security import password_hash, verify_password
from backend.settings import SettingsError, SettingsStore


@pytest.fixture
def engine(tmp_path):
    e = make_engine(tmp_path / "settings.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def test_crypto_roundtrip_and_aad_binding():
    raw_key = generate_master_key()
    crypto = ConfigCrypto(parse_master_key(raw_key))
    ct = crypto.encrypt("backup.webdav_password", "super-secret-value")
    assert ct.startswith("enc:v1:")
    assert "super-secret-value" not in ct
    assert crypto.decrypt("backup.webdav_password", ct) == "super-secret-value"

    # 跨配置键复用密文必须被 AAD 校验拒绝
    with pytest.raises(CryptoError, match="decrypt_failed"):
        crypto.decrypt("notify.serverchan_sendkey", ct)

    # 错误主密钥解密必须失败
    other = ConfigCrypto(parse_master_key(generate_master_key()))
    with pytest.raises(CryptoError, match="decrypt_failed"):
        other.decrypt("backup.webdav_password", ct)

    # 非法主密钥格式校验
    with pytest.raises(CryptoError, match="missing_master_key"):
        parse_master_key("")
    with pytest.raises(CryptoError, match="invalid_master_key"):
        parse_master_key("too-short")


def test_settings_persistence_encryption_and_callbacks(engine):
    key = generate_master_key()
    store = SettingsStore(engine, ConfigCrypto.from_raw(key))
    events = []
    store.subscribe(lambda section, snap: events.append((section, snap.general.site_name)))

    assert store.is_initialized() is False
    store.create_initial_admin("owner", "strong-pass-123", "Asia/Tokyo", "https://desk.example.com", "MyDesk")
    assert store.is_initialized() is True
    assert events[-1] == ("system", "MyDesk")

    # 并发或二次初始化必须被拒绝
    with pytest.raises(SettingsError, match="already_initialized"):
        store.create_initial_admin("hacker", "strong-pass-456")

    # 更新备份配置：密码与密钥应密文落库且公开视图脱敏
    res = store.update_backup(
        enabled=True,
        webdav_url="https://dav.example.com/fd",
        webdav_username="davuser",
        webdav_password="dav-password-secret",
        generate_key=True,
        schedule_time="02:30",
        keep=14,
        timeout=45,
    )
    assert res["webdav_password_set"] is True
    assert res["encryption_key_set"] is True
    assert "generated_key" in res and len(res["generated_key"]) >= 40
    assert "webdav_password" not in res
    assert "encryption_key" not in res

    # 数据库中必须为密文而非明文
    with engine.connect() as conn:
        raw_pw = conn.execute(
            select(app_settings.c.value).where(app_settings.c.key == "backup.webdav_password")
        ).scalar_one()
    assert raw_pw.startswith("enc:v1:")
    assert "dav-password-secret" not in raw_pw

    # 留空/未传敏感字段更新其它项时，旧密码应保留
    res2 = store.update_backup(keep=30)
    assert "generated_key" not in res2
    assert store.snapshot().backup.webdav_password == "dav-password-secret"
    assert store.snapshot().backup.keep == 30

    # 用同一主密钥重建实例可完整恢复，用错误主密钥应直接报错
    reloaded = SettingsStore(engine, ConfigCrypto.from_raw(key))
    assert reloaded.snapshot().backup.webdav_password == "dav-password-secret"
    assert reloaded.snapshot().general.web_origin == "https://desk.example.com"
    with pytest.raises(CryptoError, match="master_key_mismatch"):
        SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()))


def test_concurrent_initial_setup_only_one_wins(engine):
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()))

    def attempt(i):
        try:
            store.create_initial_admin(f"user{i}", "strong-password-999")
            return "ok"
        except SettingsError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(4)))
    assert results.count("ok") == 1
    assert results.count("already_initialized") == 3


def test_legacy_env_bootstrap_is_idempotent(engine):
    store = SettingsStore(engine, ConfigCrypto.from_raw(generate_master_key()))
    env = {
        "ADMIN_USERNAME": "legacyadmin",
        "ADMIN_PASSWORD_HASH": password_hash("legacy-secret-123"),
        "WEB_ORIGIN": "https://legacy.example.com",
        "WEBDAV_BACKUP_ENABLED": "1",
        "WEBDAV_URL": "https://dav.example.com/legacy",
        "WEBDAV_USERNAME": "u",
        "WEBDAV_PASSWORD": "p",
        "WEBDAV_BACKUP_KEY": generate_master_key(),
        "WEBDAV_BACKUP_TIME": "04:15",
        "WEBDAV_KEEP": "7",
        "MONITOR_ENABLED": "1",
        "MONITOR_REPORT_DEADLINE": "22:00",
        "NOTIFY_ENABLED": "1",
        "NOTIFY_SERVERCHAN_SENDKEY": "SCT1234567890abcdef",
        "NOTIFY_DAILY_LIMIT": "8",
        "MCP_BEARER_TOKEN": "legacy-bearer-" + "x" * 32,
    }
    assert store.bootstrap_from_legacy_env(env) is True
    assert store.is_initialized() is True
    admin = store.get_admin()
    assert admin["username"] == "legacyadmin"
    assert verify_password("legacy-secret-123", admin["password_hash"])
    snap = store.snapshot()
    assert snap.general.web_origin == "https://legacy.example.com"
    assert snap.backup.enabled is True and snap.backup.keep == 7
    assert snap.monitor.report_deadline == "22:00"
    assert snap.notify.enabled is True and snap.notify.daily_limit == 8

    with engine.connect() as conn:
        toks = list(conn.execute(select(mcp_tokens)).mappings())
    assert len(toks) == 1 and toks[0]["name"] == "Legacy Env Token"

    # 修改数据库配置后再次触发引导，不应覆盖数据库配置
    store.update_general(site_name="CustomDesk")
    assert store.bootstrap_from_legacy_env(env) is False
    assert store.snapshot().general.site_name == "CustomDesk"
