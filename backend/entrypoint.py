"""容器安全启动入口：以 root 启动时仅自动修正数据目录属主与权限，随即彻底降权为非 root 10001:10001 运行业务进程。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_UID = 10001
APP_GID = 10001
APP_USER = "financedesk"
APP_HOME = "/home/financedesk"
DEFAULT_DATA_DIRS = ("/data", "/backups")
DEFAULT_SERVER_CMD = (
    "uvicorn",
    "backend.main:create_app",
    "--factory",
    "--host",
    "0.0.0.0",
    "--port",
    "8000",
    "--no-access-log",
)


def _is_posix_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _chown_no_follow(path: Path, uid: int, gid: int) -> None:
    """修改文件或目录属主，绝不跟随符号链接以防宿主机路径逃逸。"""
    st = os.lstat(path)
    if st.st_uid != uid or st.st_gid != gid:
        os.lchown(path, uid, gid)


def fix_data_dir_permissions(
    dirs: tuple[str | Path, ...] = DEFAULT_DATA_DIRS,
    uid: int = APP_UID,
    gid: int = APP_GID,
) -> None:
    """仅在 POSIX root 环境下修正持久化目录及内部文件属主为 uid:gid，并将目录权限收敛为 0700。"""
    if not _is_posix_root():
        return
    for raw in dirs:
        root = Path(raw)
        if not root.exists():
            root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if root.is_symlink():
            continue
        _chown_no_follow(root, uid, gid)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            for name in dirnames:
                p = base / name
                if not p.is_symlink():
                    _chown_no_follow(p, uid, gid)
            for name in filenames:
                p = base / name
                if not p.is_symlink():
                    _chown_no_follow(p, uid, gid)


def drop_privileges(uid: int = APP_UID, gid: int = APP_GID) -> None:
    """在 POSIX root 环境下彻底清除附加组并降权至非 root uid:gid，防止业务进程以 root 运行。"""
    if not _is_posix_root():
        return
    os.environ["HOME"] = APP_HOME
    os.environ["USER"] = APP_USER
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    if os.geteuid() != uid or os.getegid() != gid:
        raise RuntimeError(f"Failed to drop privileges to {uid}:{gid}")


def verify_writable(dirs: tuple[str | Path, ...] = DEFAULT_DATA_DIRS) -> None:
    """确认当前运行用户对所有持久化目录具备读写与进入权限。"""
    uid = os.geteuid() if hasattr(os, "geteuid") else -1
    gid = os.getegid() if hasattr(os, "getegid") else -1
    for raw in dirs:
        path = Path(raw)
        if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
            print(
                f"ERROR: {path} is not writable by uid {uid}:{gid}. "
                f"Run scripts/init_dirs.sh or chown {APP_UID}:{APP_GID} ./data ./backups on the host.",
                file=sys.stderr,
            )
            raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    fix_data_dir_permissions(DEFAULT_DATA_DIRS)
    drop_privileges(APP_UID, APP_GID)

    if args:
        os.execvp(args[0], args)

    verify_writable(DEFAULT_DATA_DIRS)
    mig = subprocess.run(["alembic", "upgrade", "head"], check=False)
    if mig.returncode != 0:
        raise SystemExit(mig.returncode)
    os.execvp(DEFAULT_SERVER_CMD[0], list(DEFAULT_SERVER_CMD))


if __name__ == "__main__":
    main()
