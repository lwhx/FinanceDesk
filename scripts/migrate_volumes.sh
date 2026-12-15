#!/usr/bin/env bash
# 将旧版 Docker 命名卷（archive / backups / mcp_bridge）安全迁移至宿主机相对路径目录。
# 特性：
#   - 强制检查容器已停止
#   - 迁移前使用 SQLite Online Backup API 生成一致性备份并校验 PRAGMA integrity_check
#   - 拒绝覆盖已有目标数据
#   - 保留文件权限与目录结构并统一属主为 10001:10001
#   - 绝不自动删除旧命名卷
set -euo pipefail

PROJECT_NAME="financedesk"
TARGET_DIR="."
IMAGE="${FINANCEDESK_IMAGE:-ghcr.io/lwhx/financedesk:latest}"
DRY_RUN=0

usage() {
  cat <<'EOF'
用法: bash scripts/migrate_volumes.sh [--project <Compose项目名>] [--dir <部署目录>] [--image <镜像名>] [--dry-run]

说明:
  将 <project>_archive、<project>_backups、<project>_mcp_bridge 命名卷无损迁移至
  <dir>/data、<dir>/backups、<dir>/mcp_bridge。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) PROJECT_NAME="$2"; shift 2 ;;
    --dir) TARGET_DIR="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1" >&2; usage; exit 2 ;;
  esac
done

mkdir -p "$TARGET_DIR"
TARGET_ABS="$(cd "$TARGET_DIR" && pwd)"
VOL_ARCHIVE="${PROJECT_NAME}_archive"
VOL_BACKUPS="${PROJECT_NAME}_backups"
VOL_BRIDGE="${PROJECT_NAME}_mcp_bridge"

# 1. 检查运行中的同项目容器，禁止热迁移
running="$(docker ps --filter "label=com.docker.compose.project=${PROJECT_NAME}" --format '{{.Names}}' || true)"
if [[ -n "$running" ]]; then
  echo "ERROR: 检测到运行中的 FinanceDesk 容器，请先停止服务再迁移：" >&2
  echo "$running" >&2
  echo "建议执行: docker compose stop app mcp" >&2
  exit 1
fi

# 2. 核实核心 archive 卷存在
if ! docker volume inspect "$VOL_ARCHIVE" >/dev/null 2>&1; then
  echo "ERROR: 未找到源数据卷 '${VOL_ARCHIVE}'。请用 'docker volume ls' 核实实际卷名并通过 --project 指定。" >&2
  exit 1
fi

HAS_BACKUPS_VOL=0
HAS_BRIDGE_VOL=0
docker volume inspect "$VOL_BACKUPS" >/dev/null 2>&1 && HAS_BACKUPS_VOL=1 || true
docker volume inspect "$VOL_BRIDGE" >/dev/null 2>&1 && HAS_BRIDGE_VOL=1 || true

# 3. 拒绝覆盖已有目标数据（通过只读容器检查，避免宿主机 0700 目录权限导致漏判）
for sub in data backups mcp_bridge; do
  if [[ -d "${TARGET_ABS}/${sub}" ]]; then
    if ! docker run --rm --user 0:0 -v "${TARGET_ABS}/${sub}:/chk:ro" "$IMAGE" sh -ec 'test -z "$(ls -A /chk)"'; then
      echo "ERROR: 目标目录 '${TARGET_ABS}/${sub}' 非空，拒绝覆盖已有数据。请先手工核对或移走目标目录。" >&2
      exit 1
    fi
  fi
done

echo "迁移计划:"
echo "  ${VOL_ARCHIVE}  -> ${TARGET_ABS}/data"
[[ "$HAS_BACKUPS_VOL" -eq 1 ]] && echo "  ${VOL_BACKUPS}  -> ${TARGET_ABS}/backups" || echo "  (跳过不存在的卷 ${VOL_BACKUPS})"
[[ "$HAS_BRIDGE_VOL" -eq 1 ]] && echo "  ${VOL_BRIDGE} -> ${TARGET_ABS}/mcp_bridge" || echo "  (跳过不存在的卷 ${VOL_BRIDGE})"
echo "  使用镜像: ${IMAGE}"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] 校验通过，未执行写入。"
  exit 0
fi

mkdir -p "${TARGET_ABS}/data" "${TARGET_ABS}/backups" "${TARGET_ABS}/mcp_bridge"

# 4. 迁移前先对旧 archive 卷中的 SQLite 执行一致性备份与完整性校验
# 注意：WAL 模式 SQLite 不能在只读目录直接创建 -shm，先完整复制（含 -wal/-shm）到容器内 /tmp 再执行 Online Backup
TS="$(date -u +%Y%m%dT%H%M%SZ)"
PRE_BACKUP_NAME="pre-volume-migration-${TS}.sqlite3"
docker run --rm --user 0:0 \
  -v "${VOL_ARCHIVE}:/src_data:ro" \
  -v "${TARGET_ABS}/backups:/dst_backups" \
  "$IMAGE" python -c "
import os, shutil, sqlite3, tempfile
from pathlib import Path
src_dir = Path('/src_data')
src = src_dir / 'financedesk.sqlite3'
if src.is_file():
    dst = Path('/dst_backups/${PRE_BACKUP_NAME}')
    with tempfile.TemporaryDirectory(prefix='fd-prebak-') as tmp:
        for f in src_dir.glob('financedesk.sqlite3*'):
            if f.is_file():
                shutil.copy2(f, Path(tmp) / f.name)
        tmp_db = Path(tmp) / 'financedesk.sqlite3'
        with sqlite3.connect(tmp_db, timeout=10) as s, sqlite3.connect(dst, timeout=10) as d:
            s.backup(d)
            if d.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise SystemExit('pre-migration backup integrity check failed')
    os.chown(dst, 10001, 10001)
    os.chmod(dst, 0o600)
    print('Pre-migration SQLite backup verified:', dst)
else:
    print('Note: no financedesk.sqlite3 found in archive volume; skipping SQLite backup.')
"

# 5. 无损复制卷内容（保留权限与子目录结构），并确保属主为 10001:10001、目录权限 0700
copy_volume() {
  local vol="$1"
  local dst="$2"
  docker run --rm --user 0:0 \
    -v "${vol}:/src:ro" \
    -v "${dst}:/dst" \
    "$IMAGE" sh -ec '
      cp -a /src/. /dst/
      chown -R 10001:10001 /dst
      chmod 700 /dst
    '
}

copy_volume "$VOL_ARCHIVE" "${TARGET_ABS}/data"
if [[ "$HAS_BACKUPS_VOL" -eq 1 ]]; then
  copy_volume "$VOL_BACKUPS" "${TARGET_ABS}/backups"
fi
if [[ "$HAS_BRIDGE_VOL" -eq 1 ]]; then
  copy_volume "$VOL_BRIDGE" "${TARGET_ABS}/mcp_bridge"
fi

# 若不存在 backups/mcp_bridge 旧卷，仍需确保目标目录属主正确
docker run --rm --user 0:0 \
  -v "${TARGET_ABS}/data:/d1" \
  -v "${TARGET_ABS}/backups:/d2" \
  -v "${TARGET_ABS}/mcp_bridge:/d3" \
  "$IMAGE" sh -ec 'chown 10001:10001 /d1 /d2 /d3 && chmod 700 /d1 /d2 /d3'

# 6. 校验迁移后的数据库完整性（复制到容器 /tmp 后校验，兼容 WAL 模式且不改动目标目录）
docker run --rm --user 10001:10001 \
  -v "${TARGET_ABS}/data:/data:ro" \
  "$IMAGE" python -c "
import shutil, sqlite3, tempfile
from pathlib import Path
data_dir = Path('/data')
db = data_dir / 'financedesk.sqlite3'
if db.is_file():
    with tempfile.TemporaryDirectory(prefix='fd-verify-') as tmp:
        for f in data_dir.glob('financedesk.sqlite3*'):
            if f.is_file():
                shutil.copy2(f, Path(tmp) / f.name)
        with sqlite3.connect(Path(tmp) / 'financedesk.sqlite3', timeout=10) as c:
            assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    print('Migrated database integrity_check: ok')
"

EXISTING_VOLS="$VOL_ARCHIVE"
[[ "$HAS_BACKUPS_VOL" -eq 1 ]] && EXISTING_VOLS="${EXISTING_VOLS} ${VOL_BACKUPS}"
[[ "$HAS_BRIDGE_VOL" -eq 1 ]] && EXISTING_VOLS="${EXISTING_VOLS} ${VOL_BRIDGE}"

echo "迁移完成！旧命名卷已完整保留，未被删除。"
echo "保留原 .env 与 FINANCEDESK_MASTER_KEY，执行 'docker compose up -d' 验证全部数据正常后，再按需手工清理旧卷："
echo "  docker volume rm ${EXISTING_VOLS}"
