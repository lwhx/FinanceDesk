#!/usr/bin/env bash
# 安全初始化 FinanceDesk 宿主机持久化目录（非 root 容器用户 10001:10001，最小权限 0700）。
set -euo pipefail

APP_UID=10001
APP_GID=10001
TARGET_DIR="."
PROJECT_NAME="financedesk"
SKIP_LEGACY_CHECK=0

usage() {
  cat <<'EOF'
用法: bash scripts/init_dirs.sh [--dir <部署目录>] [--project <Compose项目名>] [--skip-legacy-check]

功能:
  1. 在部署目录下创建 ./data、./backups、./mcp_bridge。
  2. 设置属主为 10001:10001（与 Dockerfile 非 root 用户一致）与最小权限 0700（绝不使用 chmod 777）。
  3. 若 ./data 为空但检测到本机存在旧版 Docker 命名卷（如 financedesk_archive），中止并提示先迁移，防止静默初始化空库。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) TARGET_DIR="$2"; shift 2 ;;
    --project) PROJECT_NAME="$2"; shift 2 ;;
    --skip-legacy-check) SKIP_LEGACY_CHECK=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1" >&2; usage; exit 2 ;;
  esac
done

mkdir -p "$TARGET_DIR/data" "$TARGET_DIR/backups" "$TARGET_DIR/mcp_bridge"

# 防静默空库保护：如果目标 data 目录存在且为空（可读且无文件），但 Docker 中存在旧版命名卷，提醒先执行迁移脚本
if [[ "$SKIP_LEGACY_CHECK" -eq 0 ]] && [[ -r "$TARGET_DIR/data" ]] && [[ -z "$(ls -A "$TARGET_DIR/data" 2>/dev/null || true)" ]]; then
  if command -v docker >/dev/null 2>&1; then
    legacy_vol="${PROJECT_NAME}_archive"
    if docker volume inspect "$legacy_vol" >/dev/null 2>&1; then
      echo "ERROR: 检测到旧版 Docker 命名卷 '${legacy_vol}'，但 '${TARGET_DIR}/data' 当前为空。" >&2
      echo "为防止应用静默启动空数据库，请先执行迁移脚本：" >&2
      echo "  bash scripts/migrate_volumes.sh --project ${PROJECT_NAME} --dir ${TARGET_DIR}" >&2
      echo "如确认执行全新空库安装，可追加参数 --skip-legacy-check。" >&2
      exit 1
    fi
  fi
fi

set_owner() {
  local dir="$1"
  if [[ "$(id -u)" -eq 0 ]]; then
    chown "${APP_UID}:${APP_GID}" "$dir"
    chmod 700 "$dir"
  elif command -v sudo >/dev/null 2>&1; then
    sudo chown "${APP_UID}:${APP_GID}" "$dir"
    sudo chmod 700 "$dir"
  else
    echo "ERROR: 当前非 root 且未安装 sudo，请手动以 root 执行：" >&2
    echo "  chown ${APP_UID}:${APP_GID} ${TARGET_DIR}/data ${TARGET_DIR}/backups ${TARGET_DIR}/mcp_bridge && chmod 700 ${TARGET_DIR}/data ${TARGET_DIR}/backups ${TARGET_DIR}/mcp_bridge" >&2
    exit 1
  fi
}

set_owner "$TARGET_DIR/data"
set_owner "$TARGET_DIR/backups"
set_owner "$TARGET_DIR/mcp_bridge"

echo "宿主机持久化目录初始化完成（属主 ${APP_UID}:${APP_GID}，权限 0700）："
ls -ld "$TARGET_DIR/data" "$TARGET_DIR/backups" "$TARGET_DIR/mcp_bridge"
