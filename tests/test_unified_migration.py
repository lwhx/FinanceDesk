"""统一迁移 0008 全路径兼容性测试：全新安装、main(0006/0007) 升级、功能分支(0006) 升级及失败回滚保护。"""
import base64
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from backend.archive import canonical_hash
from backend.crypto import ConfigCrypto, generate_master_key
from backend.db import make_engine
from backend.main import create_app
from backend.mcp_tokens import authorize_token_hash
from backend.security import password_hash, token_hash
from test_archive import DAY, HEAD, ORIGIN, report


def _run_alembic(db_file: Path, target: str, extra_env: dict | None = None, check: bool = True):
    env = {**os.environ, "FINANCEDESK_DB": str(db_file), **(extra_env or {})}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target],
        env=env,
        check=check,
        capture_output=True,
        text=True,
    )


def _encrypt_main_setting(legacy_key: bytes, name: str, revision: int, payload: dict) -> str:
    nonce = secrets.token_bytes(12)
    aad = f"FinanceDesk/settings/v1/{name}/{revision}".encode("utf-8")
    ct = AESGCM(legacy_key).encrypt(nonce, json.dumps(payload, ensure_ascii=False).encode("utf-8"), aad)
    return base64.b64encode(nonce + ct).decode("ascii")


def test_upgrade_from_main_0007_preserves_settings_tokens_and_business_data(tmp_path):
    db_file = tmp_path / "main0007.sqlite3"
    _run_alembic(db_file, "0007_mcp_tokens")

    legacy_key = secrets.token_bytes(32)
    key_file = db_file.with_name(db_file.name + ".settings-key")
    key_file.write_bytes(legacy_key)

    now = int(time.time())
    active_tok = "fdmcp_" + secrets.token_urlsafe(32)
    revoked_tok = "fdmcp_" + secrets.token_urlsafe(32)
    backup_key = generate_master_key()
    demo_report = report().model_dump(mode="json")

    with sqlite3.connect(db_file) as conn:
        # 写入 main 分支 system_settings 密文记录
        records = [
            ("installation", 1, {"nonce": secrets.token_hex(32)}),
            ("admin", 1, {"username": "mainowner", "password_hash": password_hash("main-password-123")}),
            ("webdav", 2, {
                "enabled": True, "url": "https://dav.example.com/main/", "username": "maindav",
                "password": "main-dav-password", "key": backup_key, "schedule": "02:15", "keep": 14, "timeout": 45,
            }),
            ("monitor", 1, {
                "enabled": True, "notify": True, "deadline": "22:00", "disk_used_pct": 88, "min_free_mib": 256,
                "daily_limit": 9, "events": ["report_missing", "disk_space"],
                "serverchan_key": "SCT1234567890mainkey", "telegram_token": "", "telegram_chat": "",
            }),
            ("mcp", 1, {"enabled": True, "public_url": "https://mcp.example.com/mcp"}),
        ]
        for name, rev, data in records:
            conn.execute(
                "INSERT INTO system_settings (name, ciphertext, revision, updated_at) VALUES (?,?,?,?)",
                (name, _encrypt_main_setting(legacy_key, name, rev, data), rev, now),
            )
        # 写入 main 0007 结构 mcp_tokens（活跃 + 已吊销 + legacy_bridge）
        conn.execute(
            "INSERT INTO mcp_tokens (id, name, kind, token_hash, created_at, expires_at, revoked_at, last_used_at) VALUES (?,?,?,?,?,?,?,?)",
            ("a" * 32, "Main Active Dot", "bearer", token_hash(active_tok), now - 3600, now + 86400 * 30, None, now - 100),
        )
        conn.execute(
            "INSERT INTO mcp_tokens (id, name, kind, token_hash, created_at, expires_at, revoked_at, last_used_at) VALUES (?,?,?,?,?,?,?,?)",
            ("b" * 32, "Main Revoked", "bearer", token_hash(revoked_tok), now - 7200, None, now - 600, None),
        )
        conn.execute(
            "INSERT INTO mcp_tokens (id, name, kind, token_hash, created_at, expires_at, revoked_at, last_used_at) VALUES (?,?,?,?,?,?,?,?)",
            ("legacy_bridge", "Legacy Bridge", "legacy_bridge", token_hash("x" * 40), now - 7200, None, None, None),
        )
        # 写入原有业务数据（日历 + 日报）
        conn.execute("INSERT INTO trading_calendar VALUES (?, 1)", (DAY,))
        conn.execute("INSERT INTO reports VALUES (?, 'daily_market', 1)", (DAY,))
        conn.execute(
            "INSERT INTO report_versions VALUES (?, 'daily_market', 1, ?, ?, ?, ?)",
            (DAY, canonical_hash(demo_report), demo_report["generated_at"], demo_report["generated_at"], json.dumps(demo_report)),
        )

    master_key = generate_master_key()
    _run_alembic(db_file, "head", extra_env={"FINANCEDESK_MASTER_KEY": master_key})

    # 升级前自动生成了至少一份一致性备份
    assert list(tmp_path.glob("main0007.sqlite3.pre-0008-*.bak"))

    # 重复执行升级幂等
    _run_alembic(db_file, "head", extra_env={"FINANCEDESK_MASTER_KEY": master_key})

    # 验证旧表已清理、版本已统一、完整性通过
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0018_oauth_access_scope"
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "system_settings" not in tables

    # 使用新应用启动验证所有迁移后的配置、账号、Token 与业务数据
    engine = make_engine(db_file)
    try:
        app = create_app(engine=engine, origin=ORIGIN, master_key=master_key)
        with TestClient(app) as c:
            assert c.get("/api/v1/setup/status").json()["initialized"] is True
            assert c.post("/api/v1/login", headers=HEAD, json={"username": "mainowner", "password": "main-password-123"}).status_code == 200

            # 业务日报保留完好
            assert c.get("/api/v1/reports/" + DAY).json()["version"] == 1

            # WebDAV / 监控 / 通知 / MCP 配置无损迁移并重加密
            bk = c.get("/api/v1/backups").json()
            assert bk["configured"] is True and bk["schedule"] == "02:15" and bk["keep"] == 14
            mon = c.get("/api/v1/monitor").json()
            assert mon["report_deadline"] == "22:00" and mon["disk_used_threshold_pct"] == 88
            assert mon["channels"]["serverchan"]["state"] == "configured"
            assert c.get("/api/v1/settings/mcp").json()["public_url"] == "https://mcp.example.com/mcp"

            # MCP 令牌保留哈希、吊销与有效期，且未伪造明文前缀
            toks = c.get("/api/v1/settings/mcp/tokens").json()
            assert len(toks) == 2
            by_name = {t["name"]: t for t in toks}
            assert by_name["Main Active Dot"]["token_prefix"] == "legacy"
            assert by_name["Main Active Dot"]["status"] == "active"
            assert by_name["Main Active Dot"]["expires_at"] is not None
            assert by_name["Main Revoked"]["status"] == "revoked"

            # 原活跃 Token 仍可直接鉴权，原已吊销 Token 被拒绝
            assert authorize_token_hash(engine, app.state.settings_store, token_hash(active_tok))[0] == "ok"
            assert authorize_token_hash(engine, app.state.settings_store, token_hash(revoked_tok))[0] == "unauthorized"
    finally:
        engine.dispose()


def test_upgrade_from_main_fails_closed_without_legacy_key_or_master_key(tmp_path):
    db_file = tmp_path / "failclosed.sqlite3"
    _run_alembic(db_file, "0006_settings")
    legacy_key = secrets.token_bytes(32)
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO system_settings (name, ciphertext, revision, updated_at) VALUES (?,?,?,?)",
            ("admin", _encrypt_main_setting(legacy_key, "admin", 1, {"username": "a", "password_hash": password_hash("password-12345")}), 1, int(time.time())),
        )

    # 1) 缺少 .settings-key 必须报错并回滚
    r1 = _run_alembic(db_file, "head", extra_env={"FINANCEDESK_MASTER_KEY": generate_master_key()}, check=False)
    assert r1.returncode != 0

    # 2) 补齐 .settings-key 但缺少 FINANCEDESK_MASTER_KEY 也必须报错并回滚
    db_file.with_name(db_file.name + ".settings-key").write_bytes(legacy_key)
    r2 = _run_alembic(db_file, "head", extra_env={"FINANCEDESK_MASTER_KEY": ""}, check=False)
    assert r2.returncode != 0

    # 确认事务已回滚，system_settings 完好无损
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT count(*) FROM system_settings").fetchone()[0] == 1


def test_upgrade_from_feature_branch_0006_preserves_data_and_adds_columns(tmp_path):
    db_file = tmp_path / "feature0006.sqlite3"
    _run_alembic(db_file, "0005_monitoring")

    master_key = generate_master_key()
    crypto = ConfigCrypto.from_raw(master_key)
    tok = "fdm_" + secrets.token_urlsafe(48)

    # 模拟功能分支旧库结构（0006_settings_and_mcp_tokens）
    with sqlite3.connect(db_file) as conn:
        conn.executescript(
            """
            CREATE TABLE admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username VARCHAR(100) NOT NULL UNIQUE,
                password_hash VARCHAR(256) NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                updated_at VARCHAR(40) NOT NULL
            );
            CREATE TABLE app_settings (
                key VARCHAR(100) PRIMARY KEY,
                value TEXT NOT NULL,
                is_secret INTEGER NOT NULL DEFAULT 0,
                updated_at VARCHAR(40) NOT NULL
            );
            CREATE TABLE mcp_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name VARCHAR(100) NOT NULL,
                token_prefix VARCHAR(16) NOT NULL,
                token_hash VARCHAR(64) NOT NULL UNIQUE,
                status VARCHAR(16) NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                last_used_at VARCHAR(40),
                revoked_at VARCHAR(40)
            );
            ALTER TABLE publish_logs ADD COLUMN token_id INTEGER;
            ALTER TABLE publish_logs ADD COLUMN token_name VARCHAR(100);
            """
        )
        conn.execute(
            "INSERT INTO admin_users (username, password_hash, created_at, updated_at) VALUES (?,?,?,?)",
            ("featadmin", password_hash("feat-password-123"), "2026-01-05T00:00:00+00:00", "2026-01-05T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO app_settings (key, value, is_secret, updated_at) VALUES (?,?,?,?)",
            ("system.site_name", json.dumps("FeatDesk"), 0, "2026-01-05T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO app_settings (key, value, is_secret, updated_at) VALUES (?,?,?,?)",
            ("notify.serverchan_sendkey", crypto.encrypt("notify.serverchan_sendkey", "SCT1234567890feat"), 1, "2026-01-05T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO mcp_tokens (name, token_prefix, token_hash, status, created_at) VALUES (?,?,?,?,?)",
            ("Feat Token", tok[:12], token_hash(tok), "active", "2026-01-05T00:00:00+00:00"),
        )
        conn.execute("UPDATE alembic_version SET version_num = '0006_settings_and_mcp_tokens'")

    _run_alembic(db_file, "head", extra_env={"FINANCEDESK_MASTER_KEY": master_key})

    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0018_oauth_access_scope"
        cols = {r[1] for r in conn.execute("PRAGMA table_info(mcp_tokens)")}
        assert {"legacy_id", "kind", "expires_at"}.issubset(cols)
        assert conn.execute("SELECT name FROM mcp_tokens").fetchone()[0] == "Feat Token"

    engine = make_engine(db_file)
    try:
        app = create_app(engine=engine, origin=ORIGIN, master_key=master_key)
        assert app.state.settings_store.snapshot().general.site_name == "FeatDesk"
        assert authorize_token_hash(engine, app.state.settings_store, token_hash(tok))[0] == "ok"
    finally:
        engine.dispose()


def test_upgrade_0008_preserves_bearer_and_does_not_repeatedly_backup(tmp_path):
    db_file = tmp_path / "v010.sqlite3"
    _run_alembic(db_file, "0008_unify_config_center")
    token = "fdm_" + secrets.token_urlsafe(32)
    with sqlite3.connect(db_file) as conn:
        conn.execute("""INSERT INTO mcp_tokens
            (name, token_prefix, token_hash, status, created_at)
            VALUES ('legacy', ?, ?, 'active', '2026-01-05T00:00:00+00:00')""",
            (token[:10], token_hash(token)))
    _run_alembic(db_file, "head")
    _run_alembic(db_file, "head")
    assert len(list(tmp_path.glob("v010.sqlite3.pre-0009-*.bak"))) == 1
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0018_oauth_access_scope"
        assert conn.execute("SELECT count(*) FROM oauth_clients").fetchone()[0] == 0
    app = create_app(engine=make_engine(db_file), origin=ORIGIN, admin_hash=password_hash("test-password"),
                     internal_token=secrets.token_urlsafe(32))
    with TestClient(app) as client:
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"})
        assert response.json()["result"]["tools"][0]["name"] == "publish_daily_report"


def test_schema_check_distinguishes_inline_unique_from_missing_constraint(tmp_path):
    path = tmp_path / "scoped.db"
    _run_alembic(path, "head")

    def check_schema():
        return subprocess.run([sys.executable, "-m", "alembic", "check"],
                              env={**os.environ, "FINANCEDESK_DB": str(path)},
                              capture_output=True, text=True)

    valid = check_schema()
    assert valid.returncode == 0, valid.stdout + valid.stderr
    with sqlite3.connect(path) as conn:
        for table, column in (("mcp_tokens", "token_hash"), ("admin_users", "username")):
            indexes = conn.execute(f"PRAGMA index_list({table})").fetchall()
            assert any(row[2] and row[3] == "u" and not row[4] and
                       [info[2] for info in conn.execute("SELECT * FROM pragma_index_info(?)", (row[1],))]
                       == [column] for row in indexes)
        # Keep the column and an unrelated composite constraint, lose token uniqueness.
        statement = conn.execute("SELECT sql FROM sqlite_master WHERE name='mcp_tokens'").fetchone()[0]
        conn.execute("DROP TABLE mcp_tokens")
        conn.execute(statement.replace("token_hash VARCHAR(64) NOT NULL UNIQUE",
                                       "token_hash VARCHAR(64) NOT NULL").rstrip().removesuffix(")")
                     + ", UNIQUE (token_hash, name))")
        conn.execute("CREATE INDEX ix_mcp_tokens_status ON mcp_tokens (status, id)")
    invalid = check_schema()
    assert invalid.returncode != 0 and "add_constraint" in invalid.stdout and "token_hash" in invalid.stdout


def test_upgrade_from_040_preserves_scopes_archives_positions_and_ledger(tmp_path):
    db_file = tmp_path / "v040.sqlite3"
    _run_alembic(db_file, "0012_mcp_portfolio")
    scope = "reports.write portfolio.read"
    digest = token_hash(secrets.token_urlsafe(32))
    payload = report().model_dump(mode="json")
    at = payload["generated_at"]
    positions = json.dumps([dict(market="SZ", code="000823", quantity=100)])
    with sqlite3.connect(db_file) as conn:
        conn.execute("INSERT INTO trading_calendar VALUES (?,1)", (DAY,))
        conn.execute("INSERT INTO reports VALUES (?, 'daily_market', 1)", (DAY,))
        conn.execute("INSERT INTO report_versions VALUES (?, 'daily_market', 1, ?, ?, ?, ?)",
                     (DAY, canonical_hash(payload), at, at, json.dumps(payload)))
        conn.execute("""INSERT INTO mcp_tokens(name,token_prefix,token_hash,status,created_at,scopes)
                        VALUES ('existing','fdmcp_',?,'active',?,?)""", (digest, at, scope))
        conn.execute("""INSERT INTO oauth_credentials(digest,kind,family,expires,scope)
                        VALUES (?,'refresh','example',?,?)""", (token_hash("fixture"), int(time.time())+3600, scope))
        conn.execute("""INSERT INTO trades(client_id,trade_date,trade_time,market,code,name,side,quantity,
                        unit_price_cny,fee_cny,note,created_at) VALUES
                        ('example',?,'10:00:00','SZ','000823','demo','buy',100,'8.50','5','example',?)""", (DAY, at))
        conn.execute("""INSERT INTO portfolio_syncs(version,as_of,saved_at,source,actor,positions,confirmation)
                        VALUES (1,?,?,'provided','web',?,?)""", (DAY, at, positions, "a"*64))

    _run_alembic(db_file, "head")
    _run_alembic(db_file, "head")
    backups = list(tmp_path.glob("v040.sqlite3.pre-0013-*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as saved:
        assert saved.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0012_mcp_portfolio"
        assert saved.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0018_oauth_access_scope"
        assert conn.execute("SELECT token_hash,status,scopes FROM mcp_tokens").fetchall() == [(digest,"active",scope)]
        assert conn.execute("SELECT kind,scope FROM oauth_credentials").fetchall() == [("refresh",scope)]
        assert conn.execute("SELECT positions FROM portfolio_syncs").fetchone()[0] == positions
        assert conn.execute("SELECT quantity,unit_price_cny,asset_type,industry FROM trades").fetchall() == [
            (100,"8.50","stock","")]
        assert json.loads(conn.execute("SELECT payload FROM report_versions").fetchone()[0]) == payload
        assert not conn.execute("SELECT * FROM market_daily").fetchall()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("mode", ["cli", "pre_upgrade"])
def test_local_backup_rejects_orphaned_version_without_touching_source(tmp_path, monkeypatch, mode):
    from backend import cli
    from backend.db import metadata
    from backend.legacy_migration import create_pre_upgrade_backup

    path = tmp_path / "bad.sqlite3"
    engine = make_engine(path)
    metadata.create_all(engine)
    engine.dispose()
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO report_versions VALUES (?,?,?,?,?,?,?)",
                     ("2026-01-05", "daily_market", 1, "a" * 64, "t", "t", "{}"))
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchone()[0] == "report_versions"

    monkeypatch.setenv("FINANCEDESK_DB", str(path))
    monkeypatch.setattr(cli, "drop_privileges", lambda: None)
    monkeypatch.setattr(sys, "argv", ["cli", "backup", "--output", str(tmp_path / "archive.bak")])
    with pytest.raises(RuntimeError, match="integrity"):
        if mode == "cli":
            cli.main()
        else:
            create_pre_upgrade_backup(path)
    assert not list(tmp_path.glob("*.bak*"))
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM report_versions").fetchone()[0] == 1
