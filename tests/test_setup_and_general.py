"""阶段 2 测试：首次安装向导、Setup Token 校验、动态 Origin 与管理员账号/密码修改。"""
import pytest
from fastapi.testclient import TestClient

from backend.crypto import generate_master_key
from backend.db import make_engine, metadata
from backend.main import create_app

ORIGIN = "http://testserver"
HEAD = {"Origin": ORIGIN, "X-FinanceDesk": "1"}


@pytest.fixture
def engine(tmp_path):
    e = make_engine(tmp_path / "setup.sqlite3")
    metadata.create_all(e)
    yield e
    e.dispose()


def test_missing_master_key_refuses_startup(engine, monkeypatch):
    monkeypatch.delenv("FINANCEDESK_MASTER_KEY", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    with pytest.raises(RuntimeError, match="FINANCEDESK_MASTER_KEY"):
        create_app(engine=engine, origin=ORIGIN)


def test_first_time_setup_with_cli_setup_code_and_permanent_lock(engine):
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    with TestClient(app) as c:
        status = c.get("/api/v1/setup/status").json()
        assert status["initialized"] is False
        assert status["require_setup_token"] is True

        # 未初始化时登录应提示 setup_required
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "x"}).status_code == 409

        # 无 X-FinanceDesk 头部或 Origin 与 Host 不一致均应被 CSRF 拦截
        assert c.post("/api/v1/setup", json={"username": "admin", "password": "strong-password-1"}).status_code == 403
        assert c.post(
            "/api/v1/setup",
            headers={"Origin": "http://localhost:8080", "X-FinanceDesk": "1"},
            json={"username": "admin", "password": "strong-password-1"},
        ).status_code == 403

        # 未提供一次性服务器授权码或授权码错误均应返回 403（防抢注）
        assert c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "founder", "password": "strong-password-1"},
        ).status_code == 403
        assert c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "founder", "password": "strong-password-1", "setup_token": "wrong-code"},
        ).status_code == 403

        # 通过服务端派生的一次性授权码完成初始化
        code = app.state.settings_store.get_setup_code()
        assert len(code) == 32
        res = c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={
                "username": "founder",
                "password": "strong-password-1",
                "timezone": "Asia/Singapore",
                "site_name": "AlphaDesk",
                "web_origin": ORIGIN,
                "setup_token": code,
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["username"] == "founder"

        # 初始化完成后永久关闭入口，且授权码自动失效
        status2 = c.get("/api/v1/setup/status").json()
        assert status2["initialized"] is True
        assert status2["site_name"] == "AlphaDesk"
        assert c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "hacker", "password": "strong-password-2", "setup_token": code},
        ).status_code == 404
        with pytest.raises(Exception, match="already_initialized"):
            app.state.settings_store.get_setup_code()

        # 使用新创建的管理员账号登录
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "founder", "password": "strong-password-1"}).status_code == 200
        sess = c.get("/api/v1/session").json()
        assert sess["username"] == "founder"
        assert sess["site_name"] == "AlphaDesk"
        assert sess["timezone"] == "Asia/Singapore"


def test_setup_with_optional_setup_token(engine):
    setup_tok = "init-secret-token-123456"
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key(), setup_token=setup_tok)
    with TestClient(app) as c:
        assert c.get("/api/v1/setup/status").json()["require_setup_token"] is True
        # 缺少或错误令牌均返回 403
        assert c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "admin", "password": "strong-password-1"},
        ).status_code == 403
        assert c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "admin", "password": "strong-password-1", "setup_token": "wrong-token"},
        ).status_code == 403
        # 正确令牌通过
        ok = c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "admin", "password": "strong-password-1", "setup_token": setup_tok},
        )
        assert ok.status_code == 200


def test_general_settings_dynamic_origin_and_admin_credential_rotation(engine):
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    code = app.state.settings_store.get_setup_code()
    with TestClient(app) as c:
        assert c.post("/api/v1/setup", headers=HEAD, json={"username": "admin", "password": "password-one-123", "setup_token": code}).status_code == 200
        assert c.post("/api/v1/login", headers=HEAD, json={"username": "admin", "password": "password-one-123"}).status_code == 200

        # 修改站点名称、时区和访问地址
        upd = c.put(
            "/api/v1/settings/general",
            headers=HEAD,
            json={"site_name": "ProDesk", "timezone": "UTC", "web_origin": "http://localhost:58765"},
        )
        assert upd.status_code == 200
        assert upd.json()["site_name"] == "ProDesk"

        # 跨站 Origin 仍被 CSRF 严格拦截，配置的 web_origin 与同源反代域名均放行
        assert c.put(
            "/api/v1/settings/general",
            headers={"Origin": "https://evil.example", "X-FinanceDesk": "1"},
            json={"site_name": "Blocked"},
        ).status_code == 403
        # 反代域名同源访问（即使 TRUST_PROXY_HEADERS=0 且 web_origin 未修改为该域名）也可直接放行并下发 Secure Cookie
        proxy_head = {
            "Host": "fd.001130.xyz",
            "Origin": "https://fd.001130.xyz",
            "X-FinanceDesk": "1",
        }
        proxy_c = TestClient(app, base_url="https://fd.001130.xyz")
        proxy_login = proxy_c.post(
            "/api/v1/login",
            headers=proxy_head,
            json={"username": "admin", "password": "password-one-123"},
        )
        assert proxy_login.status_code == 200
        assert "Secure" in proxy_login.headers.get("set-cookie", "")
        assert proxy_c.put(
            "/api/v1/settings/general",
            headers=proxy_head,
            json={"site_name": "ProDeskProxy"},
        ).status_code == 200
        new_head = {"Origin": "http://localhost:58765", "X-FinanceDesk": "1"}
        assert c.put("/api/v1/settings/general", headers=new_head, json={"site_name": "ProDesk2"}).status_code == 200

        # 修改密码需校验当前密码，修改成功后旧会话立即失效
        assert c.post(
            "/api/v1/settings/admin/password",
            headers=new_head,
            json={"current_password": "wrong-password", "new_password": "password-two-456"},
        ).status_code == 401
        pw_res = c.post(
            "/api/v1/settings/admin/password",
            headers=new_head,
            json={"current_password": "password-one-123", "new_password": "password-two-456"},
        )
        assert pw_res.status_code == 200
        assert c.get("/api/v1/session").status_code == 401

        # 旧密码失效，新密码可登录
        assert c.post("/api/v1/login", headers=new_head, json={"username": "admin", "password": "password-one-123"}).status_code == 401
        assert c.post("/api/v1/login", headers=new_head, json={"username": "admin", "password": "password-two-456"}).status_code == 200

        # 修改用户名同样立即使旧会话失效
        u_res = c.post(
            "/api/v1/settings/admin/username",
            headers=new_head,
            json={"current_password": "password-two-456", "new_username": "boss"},
        )
        assert u_res.status_code == 200
        assert c.get("/api/v1/session").status_code == 401
        assert c.post("/api/v1/login", headers=new_head, json={"username": "boss", "password": "password-two-456"}).status_code == 200


def test_setup_ignores_untrusted_proxy_headers_by_default(engine, monkeypatch):
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    with TestClient(app) as c:
        st = c.get(
            "/api/v1/setup/status",
            headers={"Origin": "https://evil.example", "X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "https"},
        ).json()
        assert st["detected_origin"] == "http://testserver"

        spoof = c.post(
            "/api/v1/setup",
            headers={"Origin": "https://evil.example", "X-Forwarded-Host": "evil.example", "X-FinanceDesk": "1"},
            json={"username": "admin", "password": "strong-password-1"},
        )
        assert spoof.status_code == 403

        # 仅在显式 TRUST_PROXY_HEADERS=1 时才采信反代头
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
        st2 = c.get(
            "/api/v1/setup/status",
            headers={"X-Forwarded-Host": "desk.example.com", "X-Forwarded-Proto": "https"},
        ).json()
        assert st2["detected_origin"] == "https://desk.example.com"


def test_plain_http_lan_origin_allowed_and_per_source_rate_limit(engine, monkeypatch):
    lan_origin = "http://192.168.1.50:58765"
    lan_head = {"Origin": lan_origin, "X-FinanceDesk": "1"}
    app = create_app(engine=engine, origin=ORIGIN, master_key=generate_master_key())
    code = app.state.settings_store.get_setup_code()
    with TestClient(app) as c:
        # 放开局域网/纯 HTTP 地址初始化
        res = c.post(
            "/api/v1/setup",
            headers=HEAD,
            json={"username": "admin", "password": "strong-password-1", "web_origin": lan_origin, "setup_token": code},
        )
        assert res.status_code == 200
        assert res.json()["web_origin"] == lan_origin

        # 按来源分桶限流：来源 A 连错 10 次触发 429，来源 B 不受影响
        monkeypatch.setenv("TRUST_PROXY_HEADERS", "1")
        for _ in range(10):
            r = c.post(
                "/api/v1/login",
                headers={**lan_head, "X-Forwarded-For": "203.0.113.10"},
                json={"username": "admin", "password": "wrong-password"},
            )
            assert r.status_code == 401
        blocked = c.post(
            "/api/v1/login",
            headers={**lan_head, "X-Forwarded-For": "203.0.113.10"},
            json={"username": "admin", "password": "strong-password-1"},
        )
        assert blocked.status_code == 429

        ok = c.post(
            "/api/v1/login",
            headers={**lan_head, "X-Forwarded-For": "192.168.1.2"},
            json={"username": "admin", "password": "strong-password-1"},
        )
        assert ok.status_code == 200
        assert "Secure" not in ok.headers.get("set-cookie", "")

        # 改密接口也受限流保护
        for _ in range(10):
            r = c.post(
                "/api/v1/settings/admin/password",
                headers={**lan_head, "X-Forwarded-For": "192.168.1.2"},
                json={"current_password": "wrong-password", "new_password": "new-strong-password-1"},
            )
            assert r.status_code == 401
        pw_blocked = c.post(
            "/api/v1/settings/admin/password",
            headers={**lan_head, "X-Forwarded-For": "192.168.1.2"},
            json={"current_password": "strong-password-1", "new_password": "new-strong-password-1"},
        )
        assert pw_blocked.status_code == 429
