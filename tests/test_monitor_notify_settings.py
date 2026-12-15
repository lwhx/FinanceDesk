"""阶段 4 测试：通知与系统监控网页动态配置、规则过滤、事件过滤与热重载。"""
from datetime import datetime
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.crypto import generate_master_key
from backend.db import calendar, make_engine, metadata, notification_batches
from backend.main import create_app
from backend.schemas import SH

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}


@pytest.fixture
def engine(tmp_path):
    e = make_engine(tmp_path / "mon_cfg.sqlite3")
    metadata.create_all(e)
    with e.begin() as conn:
        conn.execute(insert(calendar).values(trade_date="2026-01-05", is_open=1))
    yield e
    e.dispose()


def test_notify_and_monitor_settings_hot_reload(engine):
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    with TestClient(app) as c:
        code = app.state.settings_store.get_setup_code()
        assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "strong-password-1", "setup_token": code}).status_code == 200
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "strong-password-1"}).status_code == 200

        # 初始通道未启用
        mon0 = c.get("/api/v1/monitor").json()
        assert mon0["notify_enabled"] is False
        assert mon0["channels"]["serverchan"]["state"] == "disabled"

        # 网页动态配置 Server酱与 Telegram
        n_res = c.put(
            "/api/v1/settings/notifications",
            headers=HEAD,
            json={
                "enabled": True,
                "serverchan_sendkey": "SCT1234567890abcdef",
                "telegram_bot_token": "123456789:ABCDEF1234567890abcdef1234",
                "telegram_chat_id": "-100123456",
                "daily_limit": 12,
                "events": ["report_missing", "disk_space"],
            },
        )
        assert n_res.status_code == 200, n_res.text
        body = n_res.json()
        assert body["serverchan_configured"] is True
        assert body["telegram_configured"] is True
        assert "serverchan_sendkey" not in body
        assert "telegram_bot_token" not in body

        # 无需重启，监控接口立即反映通道已就绪与新限额
        mon1 = c.get("/api/v1/monitor").json()
        assert mon1["notify_enabled"] is True
        assert mon1["channels"]["serverchan"]["state"] == "configured"
        assert mon1["channels"]["telegram"]["state"] == "configured"
        assert mon1["channels"]["serverchan"]["daily_limit"] == 12
        assert mon1["notify_events"] == ["report_missing", "disk_space"]

        # 动态修改监控阈值和规则开关
        m_res = c.put(
            "/api/v1/settings/monitor",
            headers=HEAD,
            json={
                "enabled": True,
                "report_deadline": "22:15",
                "disk_used_pct": 85,
                "min_free_mib": 1024,
                "rules": {"disk_space": False, "report_missing": True},
            },
        )
        assert m_res.status_code == 200
        mon2 = c.get("/api/v1/monitor").json()
        assert mon2["report_deadline"] == "22:15"
        assert mon2["disk_used_threshold_pct"] == 85
        assert mon2["min_free_mib"] == 1024
        assert mon2["rules"]["disk_space"] is False
        assert mon2["rules"]["report_missing"] is True

        # 清除 Telegram 凭据后状态立即变为 not_configured，且队列中旧待发消息被安全标记为 settings_changed 过期
        with engine.begin() as conn:
            conn.execute(
                insert(notification_batches).values(
                    channel="telegram",
                    kind="alert",
                    incident_ids="[1]",
                    message="old alert",
                    status="pending",
                    created_at=1700000000,
                    next_attempt=1700000000,
                    attempts=0,
                )
            )
        clear_res = c.put("/api/v1/settings/notifications", headers=HEAD, json={"clear_telegram": True})
        assert clear_res.status_code == 200
        assert clear_res.json()["telegram_configured"] is False
        assert c.get("/api/v1/monitor").json()["channels"]["telegram"]["state"] == "not_configured"
        mon3 = c.get("/api/v1/monitor").json()
        assert mon3["notifications"][0]["status"] == "expired"
        assert mon3["notifications"][0]["last_error"] == "settings_changed"
