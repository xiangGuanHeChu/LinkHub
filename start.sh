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

# 轮询等待某个 HTTP 服务就绪，超时则直接失败并提示日志位置
wait_http() {
  local url="$1" name="$2" timeout="${3:-60}" i=0
  until curl -sf -o /dev/null --max-time 2 "$url"; do
    i=$((i + 1))
    if [ "$i" -gt "$timeout" ]; then
      fail "$name 启动超时（${timeout}s），请查看 $LOG_DIR 下的日志"
    fi
    sleep 1
  done
}

# ---------- 1. 依赖检查 ----------
command -v mysql >/dev/null || fail "未找到 mysql 客户端，请先安装 MySQL 8"
command -v redis-cli >/dev/null || fail "未找到 redis-cli，请先安装 Redis 7"
command -v python3 >/dev/null || fail "未找到 python3"
command -v pnpm >/dev/null || fail "未找到 pnpm（npm i -g pnpm）"
command -v curl >/dev/null || fail "未找到 curl"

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
# 以 vite 可执行文件是否存在判断依赖是否可用（node_modules 目录存在但残留不完整时也要重装）
if [ ! -x "$FRONTEND/node_modules/.bin/vite" ]; then
  info "安装前端依赖（首次较慢）"
  # CI=true 允许 pnpm 在非交互环境下清理并重建 node_modules，
  # 否则会因无 TTY 直接报 ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY
  (cd "$FRONTEND" && CI=true pnpm install)
fi

info "启动管理台（:9527）"
# pnpm 11 在 run 前会做依赖状态校验，状态不符时会尝试重装 node_modules 并无 TTY 中止；
# verify-deps-before-run=false 直接复用已安装依赖
(cd "$FRONTEND" && pnpm --config.verify-deps-before-run=false run dev >"$LOG_DIR/frontend.log" 2>&1) &
pids+=($!)

info "等待服务就绪"
wait_http "http://127.0.0.1:8100/admin/stats" "Mock 上游" 60
wait_http "http://127.0.0.1:8000/docs" "LinkHub 后端" 60
wait_http "http://127.0.0.1:9527/" "管理台" 120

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
