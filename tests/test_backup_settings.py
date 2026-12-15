"""阶段 3 测试：WebDAV 网页动态配置、热重载、连接测试与暂存恢复校验。"""
import sqlite3
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend.crypto import generate_master_key
from backend.db import make_engine, metadata
from backend.main import create_app
from backend.webdav_backup import BackupConfig, backup_to_webdav, encrypt_file

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}


@pytest.fixture
def engine(tmp_path):
    e = make_engine(tmp_path / "backup_cfg.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def test_webdav_settings_hot_reload_and_test_connection(engine, monkeypatch, tmp_path):
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    called_urls = []
    monkeypatch.setattr(
        "backend.main.test_webdav_connection",
        lambda cfg: (called_urls.append(cfg.url), {"ok": True, "remote_count": 2})[1],
    )
    monkeypatch.setattr(
        "backend.main.list_remote_backups",
        lambda cfg: ["financedesk-v1-20260105T030000Z-abcdef123456abcdef123456.sqlite3.enc"],
    )

    with TestClient(app) as c:
        assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200

        # 初始未配置，立即备份应被拒绝
        assert c.get("/api/v1/backups").json()["configured"] is False
        assert c.post("/api/v1/backups/run", headers=HEAD, json={}).status_code == 409

        # 网页保存配置并一键生成加密密钥
        res = c.put(
            "/api/v1/settings/backup",
            headers=HEAD,
            json={
                "enabled": True,
                "webdav_url": "https://dav.example.com/fd",
                "webdav_username": "tester",
                "webdav_password": "secret-dav-password",
                "generate_key": True,
                "schedule_time": "04:30",
                "keep": 7,
                "timeout": 45,
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["webdav_password_set"] is True
        assert data["encryption_key_set"] is True
        assert "generated_key" in data
        assert "webdav_password" not in data

        # 无需重启容器，BackupManager 状态立即切换为已配置且反映新调度时间
        st = c.get("/api/v1/backups").json()
        assert st["enabled"] is True
        assert st["configured"] is True
        assert st["schedule"] == "04:30"
        assert st["keep"] == 7

        # 测试连接（使用已保存配置）
        t_res = c.post("/api/v1/settings/backup/test", headers=HEAD, json={})
        assert t_res.status_code == 200
        assert t_res.json() == {"ok": True, "remote_count": 2}
        assert called_urls[-1] == "https://dav.example.com/fd/"

        # 列举远端备份
        r_list = c.get("/api/v1/backups/remote")
        assert r_list.status_code == 200
        assert len(r_list.json()["files"]) == 1

        # 停用自动备份也立即热生效
        off = c.put("/api/v1/settings/backup", headers=HEAD, json={"enabled": False})
        assert off.status_code == 200
        assert c.get("/api/v1/backups").json()["configured"] is False
