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
        code = app.state.settings_store.get_setup_code()
        assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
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

        # 安全回归：更换 WebDAV 主机但不重新提供密码，必须拒绝，禁止将旧密码发给新主机
        steal_test = c.post(
            "/api/v1/settings/backup/test",
            headers=HEAD,
            json={"webdav_url": "https://attacker.example.com/steal"},
        )
        assert steal_test.status_code == 422
        assert steal_test.json()["detail"] == "webdav_password_required_for_new_host"

        steal_save = c.put(
            "/api/v1/settings/backup",
            headers=HEAD,
            json={"webdav_url": "https://attacker.example.com/steal"},
        )
        assert steal_save.status_code == 422
        assert steal_save.json()["detail"] == "webdav_password_required_for_new_host"

        # 同一主机下更改子路径允许复用原密码
        same_host = c.put(
            "/api/v1/settings/backup",
            headers=HEAD,
            json={"webdav_url": "https://dav.example.com/fd-v2"},
        )
        assert same_host.status_code == 200

        # 暂存清理端点可安全删除明文暂存副本
        staging_dir = tmp_path / "staging"
        staging_dir.mkdir(exist_ok=True)
        dummy = staging_dir / "financedesk-v1-20260105T030000Z-abcdef123456abcdef123456-restored-20260105-030100.sqlite3"
        dummy.write_bytes(b"dummy")
        monkeypatch.setenv("FINANCEDESK_BACKUPS_DIR", str(tmp_path))
        clr = c.post("/api/v1/backups/staging/clear", headers=HEAD, json={})
        assert clr.status_code == 200 and clr.json()["removed"] == 1
        assert not dummy.exists()


def test_webdav_cli_loads_config_from_database(tmp_path, monkeypatch):
    from backend.webdav_backup import load_cli_config
    db_file = tmp_path / "cli_dav.sqlite3"
    key = generate_master_key()
    e = make_engine(db_file)
    metadata.create_all(e)
    try:
        app = create_app(engine=e, origin=ORIGIN, master_key=key)
        with TestClient(app) as c:
            code = app.state.settings_store.get_setup_code()
            assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
            assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200
            assert c.put(
                "/api/v1/settings/backup",
                headers=HEAD,
                json={
                    "enabled": True,
                    "webdav_url": "https://dav.example.com/from-db",
                    "webdav_username": "dbuser",
                    "webdav_password": "dbpassword",
                    "generate_key": True,
                },
            ).status_code == 200
    finally:
        e.dispose()

    monkeypatch.delenv("WEBDAV_URL", raising=False)
    monkeypatch.setenv("FINANCEDESK_DB", str(db_file))
    monkeypatch.setenv("FINANCEDESK_MASTER_KEY", key)
    cfg = load_cli_config()
    assert cfg.url == "https://dav.example.com/from-db/"
    assert cfg.username == "dbuser"
    assert cfg.password == "dbpassword"
