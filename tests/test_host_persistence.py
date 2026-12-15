"""宿主机相对路径挂载、忽略规则、非 root 权限脚本与发布包清单校验测试。"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_compose_uses_single_container_host_relative_bind_mounts():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "- ./data:/data" in text
    assert "- ./backups:/backups" in text
    assert "${WEB_PORT:-18765}:8000" in text
    # 单容器形态：不再包含独立 mcp/caddy 服务、mcp_bridge 卷或旧命名卷
    assert "\n  mcp:\n" not in text
    assert "\n  caddy:\n" not in text
    assert "mcp_bridge" not in text
    assert "- archive:/data" not in text
    assert "- backups:/backups" not in text
    assert "\nvolumes:\n" not in text


def test_gitignore_and_dockerignore_exclude_runtime_directories_and_secrets():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in ("data/", "backups/", "mcp_bridge/", ".env", "*.sqlite*", "*.bak", "*.enc", "*.key"):
        assert pattern in gitignore
    for pattern in ("data", "backups", "mcp_bridge", ".env", "**/*.sqlite*", "**/*.bak", "**/*.enc", "**/*.key"):
        assert pattern in dockerignore


def test_dockerfile_runs_non_root_entrypoint_and_checks_writable_mounts():
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "useradd --uid 10001" in df
    assert 'ENTRYPOINT ["python", "-m", "backend.entrypoint"]' in df
    ep = (ROOT / "backend/entrypoint.py").read_text(encoding="utf-8")
    assert "APP_UID = 10001" in ep
    assert "os.setgroups([])" in ep
    assert "os.setgid(gid)" in ep
    assert "os.setuid(uid)" in ep
    assert "followlinks=False" in ep
    assert "0o700" in ep
    assert "777" not in ep


def test_entrypoint_drop_privileges_order_and_writable_check(tmp_path, monkeypatch):
    from backend import entrypoint

    calls = []
    monkeypatch.setattr(entrypoint, "_is_posix_root", lambda: True)
    monkeypatch.setattr(entrypoint.os, "setgroups", lambda g: calls.append(("setgroups", g)), raising=False)
    monkeypatch.setattr(entrypoint.os, "setgid", lambda g: calls.append(("setgid", g)), raising=False)
    monkeypatch.setattr(entrypoint.os, "setuid", lambda u: calls.append(("setuid", u)), raising=False)
    monkeypatch.setattr(entrypoint.os, "geteuid", lambda: 10001, raising=False)
    monkeypatch.setattr(entrypoint.os, "getegid", lambda: 10001, raising=False)

    entrypoint.drop_privileges()
    assert calls == [("setgroups", []), ("setgid", 10001), ("setuid", 10001)]

    writable_dir = tmp_path / "data"
    writable_dir.mkdir()
    entrypoint.verify_writable((writable_dir,))

    missing_dir = tmp_path / "missing"
    try:
        entrypoint.verify_writable((missing_dir,))
        assert False, "Expected SystemExit for missing directory"
    except SystemExit as exc:
        assert exc.code == 1


def test_shell_scripts_use_lf_and_forbid_chmod_777():
    for rel in ("scripts/init_dirs.sh", "scripts/migrate_volumes.sh"):
        raw = (ROOT / rel).read_bytes()
        assert b"\r\n" not in raw, f"{rel} must use LF line endings"
        text = raw.decode("utf-8")
        assert not re.search(r"^\s*chmod\s+.*777", text, re.MULTILINE)
        assert "10001" in text


def test_release_workflow_package_entries_all_exist():
    wf = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    m = re.search(r"tar -czf financedesk-deploy\.tar\.gz (.+)", wf)
    assert m is not None
    entries = m.group(1).strip().split()
    assert "docker-compose.yml" in entries
    assert "scripts/init_dirs.sh" in entries
    assert "scripts/migrate_volumes.sh" in entries
    for entry in entries:
        assert (ROOT / entry).exists(), f"Missing release package entry: {entry}"
