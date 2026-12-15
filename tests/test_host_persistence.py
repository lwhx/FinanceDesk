"""宿主机相对路径挂载、忽略规则、非 root 权限脚本与发布包清单校验测试。"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_compose_uses_host_relative_bind_mounts_and_keeps_caddy_volumes():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "- ./data:/data" in text
    assert "- ./backups:/backups" in text
    assert "- ./mcp_bridge:/run/bridge" in text
    assert "- ./mcp_bridge:/run/bridge:ro" in text
    assert "${WEB_PORT:-18765}:8000" in text
    assert "${MCP_PORT:-18766}:8001" in text
    # 确保不再使用旧命名卷挂载或声明
    assert "- archive:/data" not in text
    assert "- backups:/backups" not in text
    assert "- mcp_bridge:/run/bridge" not in text
    volumes_section = text.split("\nvolumes:\n", 1)[1]
    assert "archive:" not in volumes_section
    assert "backups:" not in volumes_section
    assert "mcp_bridge:" not in volumes_section
    assert "caddy_data:" in volumes_section
    assert "caddy_config:" in volumes_section


def test_gitignore_and_dockerignore_exclude_runtime_directories_and_secrets():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in ("data/", "backups/", "mcp_bridge/", ".env", "*.sqlite*", "*.bak", "*.enc", "*.key"):
        assert pattern in gitignore
    for pattern in ("data", "backups", "mcp_bridge", ".env", "**/*.sqlite*", "**/*.bak", "**/*.enc", "**/*.key"):
        assert pattern in dockerignore


def test_dockerfile_runs_non_root_and_checks_writable_mounts():
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001:10001" in df
    assert "test -w" in df or "! -w" in df
    assert "/data" in df and "/backups" in df and "/run/bridge" in df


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
