"""阶段 6 测试：模拟旧版本（0005_monitoring + 旧环境变量）平滑升级至 0006 配置中心。"""
import os
import subprocess
import sys
import pytest
from fastapi.testclient import TestClient

from backend.crypto import generate_master_key
from backend.db import make_engine
from backend.main import create_app
from backend.security import password_hash

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}


def test_inplace_upgrade_from_0005_with_legacy_env(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy0005.sqlite3"
    env_alembic = {**os.environ, "FINANCEDESK_DB": str(db_file)}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0005_monitoring"],
        env=env_alembic,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env_alembic,
        check=True,
        capture_output=True,
        text=True,
    )

    master_key = generate_master_key()
    legacy_bearer = "legacy-mcp-bearer-" + "z" * 32
    monkeypatch.setenv("FINANCEDESK_MASTER_KEY", master_key)
    monkeypatch.setenv("ADMIN_USERNAME", "oldboss")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", password_hash("legacy-pass-123"))
    monkeypatch.setenv("WEB_ORIGIN", ORIGIN)
    monkeypatch.setenv("WEBDAV_BACKUP_ENABLED", "1")
    monkeypatch.setenv("WEBDAV_URL", "https://dav.example.com/old")
    monkeypatch.setenv("WEBDAV_USERNAME", "davold")
    monkeypatch.setenv("WEBDAV_PASSWORD", "davpass")
    monkeypatch.setenv("WEBDAV_BACKUP_KEY", generate_master_key())
    monkeypatch.setenv("WEBDAV_BACKUP_TIME", "02:45")
    monkeypatch.setenv("MONITOR_ENABLED", "1")
    monkeypatch.setenv("MONITOR_REPORT_DEADLINE", "21:45")
    monkeypatch.setenv("NOTIFY_ENABLED", "1")
    monkeypatch.setenv("NOTIFY_SERVERCHAN_SENDKEY", "SCT1234567890legacy")
    monkeypatch.setenv("MCP_BEARER_TOKEN", legacy_bearer)

    engine = make_engine(db_file)
    try:
        app = create_app(engine=engine)
        with TestClient(app) as c:
            # 升级后直接视为已初始化，不进入安装向导
            assert c.get("/api/v1/setup/status").json()["initialized"] is True
            assert c.post("/api/v1/login", headers=HEAD, json={"username": "oldboss", "password": "legacy-pass-123"}).status_code == 200

            gen = c.get("/api/v1/settings/general").json()
            assert gen["admin_username"] == "oldboss"
            assert "ADMIN_PASSWORD_HASH" in gen["legacy_env_keys"]

            bk = c.get("/api/v1/backups").json()
            assert bk["configured"] is True and bk["schedule"] == "02:45"

            mon = c.get("/api/v1/monitor").json()
            assert mon["report_deadline"] == "21:45"
            assert mon["channels"]["serverchan"]["state"] == "configured"

            toks = c.get("/api/v1/settings/mcp/tokens").json()
            assert len(toks) == 1 and toks[0]["name"] == "Legacy Env Token"

            # 在网页修改站点名和截止时间后，再次“重启容器”不应被旧环境变量覆盖
            assert c.put("/api/v1/settings/general", headers=HEAD, json={"site_name": "UpgradedDesk"}).status_code == 200
            assert c.put("/api/v1/settings/monitor", headers=HEAD, json={"report_deadline": "22:30"}).status_code == 200
    finally:
        engine.dispose()

    # 模拟容器重启（旧环境变量仍在）
    engine2 = make_engine(db_file)
    try:
        app2 = create_app(engine=engine2)
        with TestClient(app2) as c2:
            assert c2.post("/api/v1/login", headers=HEAD, json={"username": "oldboss", "password": "legacy-pass-123"}).status_code == 200
            assert c2.get("/api/v1/settings/general").json()["site_name"] == "UpgradedDesk"
            assert c2.get("/api/v1/monitor").json()["report_deadline"] == "22:30"
    finally:
        engine2.dispose()
