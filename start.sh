#!/usr/bin/env bash
# LinkHub 一键启动：MySQL/Redis 用的是本机服务，其余三个进程由脚本托管
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$ROOT/backend"
MOCK="$ROOT/mock_erp"
FRONTEND="$ROOT/frontend"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

info() { printf '\033[36m[linkhub]\033[0m %s\n' "$1"; }
fail() { printf '\033[31m[linkhub]\033[0m %s\n' "$1"; exit 1; }

# ---------- 1. 依赖检查 ----------
command -v mysql >/dev/null || fail "未找到 mysql 客户端，请先安装 MySQL 8"
command -v redis-cli >/dev/null || fail "未找到 redis-cli，请先安装 Redis 7"
command -v python3 >/dev/null || fail "未找到 python3"
command -v pnpm >/dev/null || fail "未找到 pnpm（npm i -g pnpm）"

mysql -uroot -e "select 1" >/dev/null 2>&1 || fail "MySQL 连接失败（默认 root 无密码），请调整 backend/.env"
redis-cli ping >/dev/null 2>&1 || fail "Redis 连接失败，请先启动 redis-server"

# ---------- 2. 后端依赖 ----------
if [ ! -d "$BACKEND/.venv" ]; then
  info "创建 Python 虚拟环境并安装依赖"
  python3 -m venv "$BACKEND/.venv"
  "$BACKEND/.venv/bin/pip" install -q --upgrade pip
  "$BACKEND/.venv/bin/pip" install -q -r "$BACKEND/requirements.txt"
fi

# ---------- 3. 建库 + 灌配置 ----------
info "初始化数据库与演示配置"
mysql -uroot -e "CREATE DATABASE IF NOT EXISTS linkhub DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
(cd "$BACKEND" && .venv/bin/python scripts/seed.py)

# ---------- 4. 启动进程 ----------
pids=()
cleanup() {
  info "收到退出信号，停止所有进程"
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

info "启动 Mock ERP/CRM（:8100）"
(cd "$MOCK" && "$BACKEND/.venv/bin/uvicorn" app:app --host 127.0.0.1 --port 8100 \
  >"$LOG_DIR/mock.log" 2>&1) &
pids+=($!)

info "启动 LinkHub 后端（:8000）"
(cd "$BACKEND" && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  >"$LOG_DIR/backend.log" 2>&1) &
pids+=($!)

# ---------- 5. 前端 ----------
if [ ! -d "$FRONTEND/node_modules" ]; then
  info "安装前端依赖（首次较慢）"
  (cd "$FRONTEND" && pnpm install)
fi

info "启动管理台（:9527）"
(cd "$FRONTEND" && pnpm dev >"$LOG_DIR/frontend.log" 2>&1) &
pids+=($!)

sleep 6
cat <<EOF

  LinkHub 已启动
  ─────────────────────────────────────────────
  管理台      http://localhost:9527     admin / admin123
  后端 API    http://127.0.0.1:8000/docs
  Mock 上游   http://127.0.0.1:8100/admin/stats
  日志目录    $LOG_DIR
  ─────────────────────────────────────────────
  按 Ctrl+C 停止全部进程

EOF

wait
