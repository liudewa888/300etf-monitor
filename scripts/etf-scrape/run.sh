#!/usr/bin/env bash
# ============================================================
#  run.sh —— etf-scrape 生产运行包装（cron / systemd 都调用它）
#
#  用法：
#    bash run.sh                # 增量抓取前一交易日数据入库
#    bash run.sh --dry-run      # 只抓取不写库
#    bash run.sh --check        # 数据库体检
#    bash run.sh --force        # 跳过「份额尚未发布」校验，强制写入
#
#  设计要点：
#    1. flock 单实例锁：08:00 定时任务与手工重跑不会撞车
#    2. 日志按天：logs/2026-11-07.log，保留 30 天；`tee` 双写，抓取过程实时可见
#    3. 「交易所份额尚未发布」自动延迟重试（+20 分钟，最多 3 次，覆盖到 09:00）
#       —— 份额不可回溯，当天没抓到最后也补不回来，必须重试
#    4. 退出码透传 main.py：0 成功 / 1 抓取异常 / 2 配置或连接失败
# ============================================================
set -uo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1

# ---------- Python 解释器：优先本目录 venv，其次系统 python3 ----------
if [ -x "$APP_DIR/.venv/bin/python" ]; then
  PY="$APP_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
else
  PY="$(command -v python)"
fi

# ---------- 环境：时区 + 强制 UTF-8（cron 下 LANG 常为空，中文会变乱码）----------
export TZ=Asia/Shanghai
export PYTHONIOENCODING=utf-8
export PYTHONUNBUFFERED=1

LOG_DIR="$APP_DIR/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/$(date +%Y-%m-%d).log"
LOCK_FILE="/tmp/etf-scrape.lock"

MAX_RETRY=3          # 份额未发布 / 执行异常时的重试次数
RETRY_WAIT=1200      # 份额未发布的重试间隔：20 分钟（08:00 / 08:20 / 08:40 / 09:00）
ERR_WAIT=120         # 执行异常（网络抖动等）的重试间隔：2 分钟

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"; }

# ---------- 单实例锁 ----------
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    log "已有实例在运行（锁：$LOCK_FILE），本次退出"
    exit 0
  fi
else
  log "⚠ 系统没有 flock，跳过并发保护"
fi

# ---------- 清理 30 天前的日志 ----------
find "$LOG_DIR" -maxdepth 1 -name "*.log" -type f -mtime +30 -delete 2>/dev/null

log "===== 开始抓取：$PY main.py $* ====="
log "工作目录：$APP_DIR"

# ---------- 执行 + 待发布重试 ----------
attempt=0
while :; do
  attempt=$((attempt + 1))
  TMP_OUT="$(mktemp)"
  # 实时落盘 + 同时留一份给下面的 grep 判定用。
  # （旧写法是先写临时文件、进程结束后才 cat 出来，抓取全程日志静默 30~60 秒，
  #   看日志的人会误以为卡死；2026-11-14 早上就因此虚惊一场）
  "$PY" main.py --once "$@" 2>&1 | tee "$TMP_OUT" | tee -a "$LOG_FILE"
  rc=${PIPESTATUS[0]}

  if [ "$rc" -ne 0 ]; then
    rm -f "$TMP_OUT"
    # 网络抖动、接口偶发 502 等都会让 main.py 以非 0 退出，这类错误重试即可恢复；
    # 不重试的话一次抖动就丢一整天数据（份额不可回溯）
    if [ "$attempt" -le "$MAX_RETRY" ]; then
      log "✗ 执行失败，退出码 $rc（第 ${attempt} 次），${ERR_WAIT}s 后重试"
      sleep "$ERR_WAIT"
      continue
    fi
    log "✗ 执行失败，退出码 $rc（已重试 $MAX_RETRY 次），详见 $LOG_FILE"
    exit "$rc"
  fi

  # 份额未发布：延迟重试（正常 08:00 已定稿，出现即说明交易所延迟或当天非交易日）
  if grep -q "判定为交易所份额尚未发布" "$TMP_OUT"; then
    rm -f "$TMP_OUT"
    if [ "$attempt" -le "$MAX_RETRY" ]; then
      log "⏳ 份额尚未发布，${RETRY_WAIT}s 后重试（第 $((attempt + 1)) 次，共 $((MAX_RETRY + 1)) 次机会）"
      sleep "$RETRY_WAIT"
      continue
    fi
    log "⚠ 重试 $MAX_RETRY 次后份额仍未发布，本次未写入。"
    log "  份额不可回溯，若次日发现缺数据，只能人工补：bash run.sh --force"
    exit 0
  fi

  rm -f "$TMP_OUT"
  log "✓ 执行成功（第 ${attempt} 次）"
  exit 0
done
