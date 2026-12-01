#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scheduler.py —— 常驻调度器（容器模式）

行为（与 xiaxingqiu_scrape 的常驻模式同一思路）：
  1. 每天北京时间 08:00 执行一次抓取，抓的是「前一交易日」的数据；其余时间睡眠
  2. 周末照跑：周五的数据要等周六 08:00 才抓（那时交易所已清算定稿）。
     非交易日跑是无害的空转——份额与库里一致时只打印「✓ 已是最新，无需写入」
  3. 到点后优先调 bash run.sh（自带单实例锁 + 失败重试）；没有 bash 时退化为直接跑 main.py
  4. 补跑：若启动时已经过了当天 08:00 且当天还没跑过（容器重启、崩溃恢复），
     立即补跑一次，不会把这一天漏掉
  5. 每小时向 stdout 输出一条心跳（docker logs 可见，方便确认进程活着）
  6. 收到 SIGTERM / SIGINT（docker stop）后干净退出

为什么不再在当晚 23:00 跑（2026-11-13 教训，重要）：
  深交所 ETF 份额快照当晚拿到的是「未定稿」的中间值，而且逐只错峰刷新。
  11-13 23:00 那一次，5 只深市 ETF 全部不是终值：159919、159977 还是 11-12 的旧值
  （被判「未发布」留空），159629、159845、159915 是半成品（与次日定稿差 1.1/5.1/4.2 亿份）。
  结果是当晚算出的合计 -97.39 亿，次日定稿为 -106.52 亿，差近 9 亿。
  改到次日 08:00 一次抓准，顺带解决了「周五缺口要拖到下周一」的问题。

日志：docker logs 看调度心跳；抓取明细在容器内 logs/日期.log（run.sh 写入）。
如需把抓取明细也打到 docker logs：docker run 时加 -e SCHED_LOG_STDOUT=1

用法：
    python scheduler.py              # 常驻
    python scheduler.py --once       # 立即跑一次（不等 8 点），跑完退出——手工补数用
"""

import signal as _signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------- 可调参数 ----------------
# 唯一触发点（北京时间）：每天 08:00。此时交易所已完成前一交易日的清算，
# 沪市可按日期查历史定稿、深市快照也已定格为前一交易日终值。
SLOT = (8, 0)
SLOT_NAME = "每日抓取（前一日数据）"
SLEEP_STEP = 30                     # 睡眠步长（秒），期间响应退出信号
HEARTBEAT_EVERY = 3600              # 心跳间隔（秒）
BEIJING = timezone(timedelta(hours=8))

HERE = Path(__file__).resolve().parent

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

_stop = threading.Event()


def log(msg: str) -> None:
    print("[%s] %s" % (datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S"), msg),
          flush=True)


def now_bj() -> datetime:
    # 容器时区可能是 UTC，这里统一按北京时间换算，不依赖系统 TZ
    return datetime.now(BEIJING)


def slot_of(d: datetime) -> datetime:
    """某天对应的触发时刻（08:00）。"""
    return d.replace(hour=SLOT[0], minute=SLOT[1], second=0, microsecond=0)


def next_run(now: datetime = None) -> datetime:
    """下一个执行时刻：今天 08:00 没过就是今天，过了就明天（不区分工作日）。"""
    now = now or now_bj()
    d = slot_of(now)
    return d if d > now else d + timedelta(days=1)


# ---------------- 补跑标记 ----------------
MARK_FILE = HERE / ".last_run"


def last_run_date() -> str:
    try:
        return MARK_FILE.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        return ""


def mark_run(d: datetime) -> None:
    try:
        MARK_FILE.write_text(d.strftime("%Y-%m-%d"), encoding="utf-8")
    except Exception as ex:  # noqa: BLE001
        log("⚠ 无法写补跑标记 %s：%s" % (MARK_FILE, ex))


def due_slot(now: datetime) -> datetime:
    """最近一个「应该已经跑过」的触发时刻。

    08:00 之前，最近一次应是昨天 08:00；08:00 之后是今天 08:00。
    """
    s = slot_of(now)
    return s if now >= s else s - timedelta(days=1)


def need_catchup(now: datetime) -> bool:
    """过了当天 08:00，但当天还没跑过 → 需要补跑（容器重启 / 崩溃恢复场景）。

    不区分工作日：周六 08:00 是抓周五数据的时间点，漏了同样要补。
    """
    if now < slot_of(now):
        return False
    return last_run_date() != now.strftime("%Y-%m-%d")


def missing_last_run(now: datetime = None) -> bool:
    """启动诊断：最近一次该跑的时刻（今天或昨天 08:00）有没有完成记录。

    容器被外部机制每天重启时，用这个把「正常重启」和「其实没跑成」区分开——
    没有它就只能靠翻数据或对比原站才发现漏跑（2026-11-11 就是这样漏掉的）。
    新部署 / 容器被重建时标记为空，也会返回 True，属正常提示，不是故障。
    """
    now = now or now_bj()
    return last_run_date() < due_slot(now).strftime("%Y-%m-%d")


# ---------------- 执行 ----------------
def run_job() -> int:
    """跑一次抓取。优先 run.sh（带锁与重试），其次直接 main.py。"""
    run_sh = HERE / "run.sh"
    if run_sh.exists():
        cmd = ["bash", str(run_sh)]
    else:
        # main.py 无参数 = 常驻调度，子进程必须带 --once 表示只跑一次
        cmd = [sys.executable, str(HERE / "main.py"), "--once"]
    log("开始执行【%s】：%s" % (SLOT_NAME, " ".join(cmd)))
    t0 = time.time()
    try:
        rc = subprocess.call(cmd, cwd=str(HERE))
    except FileNotFoundError as ex:
        log("✗ 启动失败：%s" % ex)
        return 127
    log("执行结束，退出码 %s，耗时 %.0f 秒" % (rc, time.time() - t0))
    mark_run(now_bj())
    return rc


def _on_signal(signum, _frame):
    log("收到信号 %s，准备退出" % signum)
    _stop.set()


def stop_signals():
    """需要监听的退出信号。
    只收 SIGINT / SIGTERM（Windows 额外收 SIGBREAK）。
    注意：绝不能按数字写死 17——Linux 上 17 是 SIGCHLD，子进程退出就会触发，
    会导致调度器每跑完一次任务就自杀（2026-11-11 事故根因）。
    """
    sigs = [_signal.SIGINT, _signal.SIGTERM]
    if hasattr(_signal, "SIGBREAK"):        # 仅 Windows 有
        sigs.append(_signal.SIGBREAK)
    return sigs


def main() -> int:
    if "--once" in sys.argv:
        return run_job()

    for sig in stop_signals():
        try:
            _signal.signal(sig, _on_signal)
        except (ValueError, OSError, AttributeError):
            pass

    now = now_bj()
    log("==== etf-scrape 常驻调度器启动 ====")
    log("北京时间 %s，执行计划：每天 %02d:%02d 抓取前一交易日数据"
        "（周末照跑，非交易日空转）"
        % (now.strftime("%Y-%m-%d %H:%M:%S"), SLOT[0], SLOT[1]))

    # 启动诊断：最近一次该跑的 08:00 有没有完成记录
    if missing_last_run(now):
        log("ℹ 未见 %s 08:00 的抓取完成记录（补跑标记：%s）——"
            "新部署或容器重建后属正常；若是重启打断，下面的补跑会立即补上"
            % (due_slot(now).strftime("%m-%d"), last_run_date() or "无"))

    # 补跑：容器重启 / 崩溃恢复后，过了 8 点的第一次启动立即补
    if need_catchup(now):
        log("检测到今天 %02d:00 后尚未执行过抓取（补跑标记：%s），立即补跑"
            % (SLOT[0], last_run_date() or "无"))
        run_job()

    nxt = next_run(now)
    log("下次执行：%s（北京时间）" % nxt.strftime("%Y-%m-%d %H:%M"))
    last_beat = time.time()

    while not _stop.is_set():
        now = now_bj()

        # 到点执行（精确到分钟；睡眠步长 30s，误差 ≤ 1 分钟）
        if now >= nxt:
            run_job()
            nxt = next_run(now)
            log("本次【%s】已结束，调度器继续常驻；下次执行：%s（北京时间）"
                % (SLOT_NAME, nxt.strftime("%Y-%m-%d %H:%M")))
            last_beat = time.time()
            continue

        # 心跳：让 docker logs 能看出进程活着
        if time.time() - last_beat >= HEARTBEAT_EVERY:
            remain = nxt - now
            hours, rem = divmod(int(remain.total_seconds()), 3600)
            log("心跳：进程正常，距下次执行（%s）还有 %d 小时 %d 分钟"
                % (nxt.strftime("%m-%d %H:%M"), hours, rem // 60))
            last_beat = time.time()

        _stop.wait(SLEEP_STEP)

    log("调度器已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
