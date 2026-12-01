#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py —— 国家队ETF动向追踪：每日抓取并写入数据库

用法（在项目根目录执行）：
  python scripts/etf-scrape/main.py             # 增量抓取（次日 08:00 由调度器触发，抓前一交易日）
  python scripts/etf-scrape/main.py --dry-run   # 只抓取不写库
  python scripts/etf-scrape/main.py --force     # 跳过「份额尚未发布」校验
  python scripts/etf-scrape/main.py --init      # 只建表 + 写入字典数据
  python scripts/etf-scrape/main.py --check     # 连接与数据体检

数据源：
  腾讯行情 日K线（收盘价/成交额/成交量）→ 成交均价 = 成交额 ÷ 成交量
      东方财富 日K线为候补，主源不可用时自动降级（东财对 IP 敏感，易被断连）
  交易所官方 份额（上交所可按日期查历史；深交所仅当日快照）
  中金所 每日各品种前20会员持仓排名 CSV
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

import config
import sources
import store
from db import Database

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def _f(v, default=0.0):
    return default if v is None else float(v)


def _push():
    """延迟导入 scripts/push.py：它依赖 requests 与 conf.py，缺失时不该拖垮抓取"""
    p = Path(__file__).resolve().parent / "scripts"
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
    import push
    return push


def build_flow_alert(flows, date, threshold=None):
    """
    由 {交易日: 当日合计净流入} 生成钉钉消息体；未达阈值返回 None。

    flows 形如 {"2026-11-06": 36.6, ...}
    返回 {"label", "title", "content", "link"}，与 push_dingding_sign_by_up 的入参一致。
    """
    if not flows or date not in flows or flows[date] is None:
        return None
    dates = sorted(flows)
    idx = dates.index(date)
    today = flows[date]
    # 近 5 / 20 个交易日（含当日）累计；窗口不足按实际天数算
    w5 = sum((flows[d] or 0.0) for d in dates[max(0, idx - 4): idx + 1])
    w20 = sum((flows[d] or 0.0) for d in dates[max(0, idx - 19): idx + 1])

    th = config.NOTIFY_FLOW_THRESHOLD if threshold is None else threshold
    if abs(today) < th:
        return None
    return {
        "label": "ETF主力异动通知(%s)" % date.replace("-", "."),
        "title": "净流入" if today >= 0 else "净流出",
        "content": "当日: %+.1f亿, 近5日: %+.1f亿,  近20日: %+.1f亿" % (today, w5, w20),
        "link": config.SITE_URL,
    }


def do_check(db):
    print("表行数:")
    for k, v in store.counts(db).items():
        print("   %-18s %d" % (k, v))
    dates = store.get_trade_dates(db)
    if dates:
        print("ETF 交易日: %d 个（%s → %s）" % (len(dates), dates[0], dates[-1]))
    else:
        print("ETF 交易日: 0（尚未导入历史数据）")
    member = store.get_meta(db, "futures_member", config.FUT_MEMBER)
    print("中金所席位: %s" % member)
    print("期货最新交易日: %s" % (store.get_futures_last_date(db, member) or "—"))
    print("数据更新时间: %s" % store.get_meta(db, "data_updated", "—"))
    for d in dates[-5:]:
        s = db.scalar("SELECT SUM(flow_yi) AS s FROM etf_daily WHERE trade_date = ?", (d,))
        print("   %s 合计净流入 %+.1f 亿" % (d, _f(s)))


def run(db, args):
    etfs = store.get_etfs(db)
    if not etfs:
        print("✗ etf 表为空。请先导入历史数据：python scripts/etf-scrape/import_json.py")
        sys.exit(2)

    member = store.get_meta(db, "futures_member", config.FUT_MEMBER)
    hist_dates = store.get_trade_dates(db)
    last = hist_dates[-1] if hist_dates else None
    shares_map = store.get_shares_map(db)
    print("数据库现有 %d 个交易日，截至 %s" % (len(hist_dates), last or "（空）"))

    # ---------- 1) 交易日历 ----------
    kl_ref = sources.fetch_kline(etfs[0]["code"], etfs[0]["exch"])
    all_dates = sorted(kl_ref)
    if not all_dates:
        print("✗ 无法获取交易日历（腾讯主源与东财候补均不可用）")
        sys.exit(1)
    latest_day = all_dates[-1]
    missing = [d for d in all_dates if last is None or d > last]

    # ---------- 2) 全部 ETF 的 K 线 ----------
    # 单只失败不能让整次任务崩掉：缺的那只当天跳过并明确告警，其余照常入库
    klines = {}
    failed = []
    for e in etfs:
        try:
            klines[e["code"]] = sources.fetch_kline(e["code"], e["exch"])
        except Exception as ex:  # noqa: BLE001
            failed.append(e["code"])
            print("  ⚠ %s 日K线获取失败（%s: %s），本次跳过该只"
                  % (e["code"], type(ex).__name__, ex))
    if failed:
        print("  ⚠ 共 %d 只取不到K线：%s" % (len(failed), "、".join(failed)))
    print("已获取 %d 只 ETF 的日K线，最新交易日 %s" % (len(klines), latest_day))

    close_map = {}
    for e in etfs:
        k = klines.get(e["code"], {}).get(latest_day)
        if k:
            close_map[e["code"]] = k[0]

    # ---------- 3) 最新日份额（官方优先，东财仅候补） ----------
    # 东财只在「官方份额有缺」时才去问：官方齐全时不碰东财，既省 16 个请求，
    # 也避免东财被墙时每个交易日刷一屏「东财份额获取失败」的噪声。
    shares_latest = sources.fetch_official_shares(etfs, latest_day)
    lost = [e for e in etfs if e["code"] not in shares_latest]
    fallback = sources.fetch_realtime_shares(lost, close_map) if lost else {}
    fallback_used = 0
    for e in lost:
        c = e["code"]
        if fallback.get(c):
            shares_latest[c] = fallback[c]
            fallback_used += 1
    sample_code = "510300" if "510300" in shares_latest else etfs[0]["code"]
    print("最新份额示例: %s = %.4f 亿份（共 %d 只，其中东财兜底 %d 只）"
          % (sample_code, _f(shares_latest.get(sample_code)), len(shares_latest), fallback_used))

    # 沪市官方份额整体取不到（上交所接口异常）时绝不能往下写：
    # 写入阶段会用「库里的旧值」填补，等于把上一交易日的份额当成当日数据
    sh_lost = [e["code"] for e in etfs
               if e["exch"] == "SH" and e["code"] not in shares_latest]
    if sh_lost and not args.force:
        print("⚠ 上交所份额获取失败（%d 只缺失：%s），判定为交易所份额尚未发布，"
              "本次不写入，稍后重试" % (len(sh_lost), "、".join(sh_lost[:5])))
        return

    # ---------- 4) 判断今天要写哪些交易日 ----------
    target_days = []
    if missing:
        # 份额发布校验：正常在 08:00 跑，交易所早已定稿；若全部与上一交易日相同，
        # 只可能是「今天 08:00 还没发出来」（调休、交易所延迟）或异常，此时宁可不写
        prev_map = {}
        for e in etfs:
            m = shares_map.get(e["code"], {})
            prev = None
            for d in reversed(hist_dates):
                if m.get(d) is not None:
                    prev = m[d]
                    break
            prev_map[e["code"]] = prev
        same = sum(1 for e in etfs
                   if shares_latest.get(e["code"]) is not None
                   and prev_map.get(e["code"]) is not None
                   and abs(shares_latest[e["code"]] - prev_map[e["code"]]) < 1e-3)
        if same == len(etfs) and not args.force:
            print("⚠ 全部 %d 只 ETF 份额与上一交易日一致，判定为交易所份额尚未发布。" % len(etfs))
            print("  正常 08:00 已定稿，出现这条说明交易所延迟发布或当天非交易日。"
                  "本次未写入，稍后重跑；或加 --force 强制写入。")
            return
        # 深市快照滞后盲区：深交所是「当日快照」接口，刷新晚于沪市；
        # 若沪市已有变动而深市全部未动，说明深市份额还没发布，绝不能把旧值写进去。
        # （2026-11-09 事故：沪市 10 只正常、深市 6 只全部是前一日值，被当成真数据写入）
        sh_etfs = [e for e in etfs if e["exch"] == "SH"]
        sz_etfs = [e for e in etfs if e["exch"] == "SZ"]

        def _same(codes):
            return sum(1 for e in codes
                       if shares_latest.get(e["code"]) is not None
                       and prev_map.get(e["code"]) is not None
                       and abs(shares_latest[e["code"]] - prev_map[e["code"]]) < 1e-3)

        if not args.force and sz_etfs and _same(sh_etfs) < len(sh_etfs) \
                and _same(sz_etfs) == len(sz_etfs):
            print("⚠ 沪市份额已更新但深市 %d 只全部未变，判定为交易所份额尚未发布（深市滞后）。"
                  % len(sz_etfs))
            print("  正常 08:00 深市快照已定格，出现这条说明深市还没刷新。"
                  "本次未写入，稍后重跑；或加 --force 强制写入。")
            return
        target_days = missing
        print("待补充交易日: %s" % "、".join(missing))
    else:
        # 无新增交易日：检查最新日份额是否需要修正（半旧数据自愈）
        # 阈值 1e-3 亿份（10 万份）：过滤 DECIMAL 舍入噪声，真实份额变动远大于此
        need_backfill = False
        changed = []
        prev_day = hist_dates[-2] if len(hist_dates) >= 2 else None
        for e in etfs:
            m = shares_map.get(e["code"], {})
            cur = m.get(latest_day)
            new = shares_latest.get(e["code"])
            if new is None:
                continue
            if cur is not None and abs(new - cur) <= 1e-3:
                continue
            # 防回退：交易所快照有滞后（尤其深市早盘），若"官方最新值"恰好等于前一交易日，
            # 说明它还没刷新到当日，此时不能拿它覆盖库里已有的当日值
            prev_sh = m.get(prev_day) if prev_day else None
            if prev_sh is not None and abs(new - prev_sh) <= 1e-3 \
                    and (cur is None or abs(new - cur) > 1e-3):
                if cur is None:
                    print("  ⏸ %s 官方值 %.4f 仍等于前一交易日，判定尚未发布，本日继续留空"
                          % (e["code"], new))
                else:
                    print("  ⏸ %s 官方值 %.4f 仍等于前一交易日，判定交易所未刷新，保留 %.4f"
                          % (e["code"], new, cur))
                continue
            need_backfill = True
            changed.append("%s %s→%s" % (e["code"], round(cur, 4) if cur is not None else "空",
                                         round(new, 4)))
        if need_backfill:
            target_days = [latest_day]
            print("↻ 最新日(%s)份额有更新，执行修正：%s" % (latest_day, "，".join(changed[:6])
                                                  + (" …" if len(changed) > 6 else "")))
        else:
            print("✓ ETF 份额已是最新，无需写入")

    # ---------- 5) 写入 ETF 日度数据 ----------
    dates_seq = sorted(set(hist_dates) | set(missing) | set(target_days))
    shares_seq = {c: dict(m) for c, m in shares_map.items()}
    writer = store.Writer(db, args.dry_run)

    for d in target_days:
        # 历史日期的深市份额无法回溯（深交所只提供当日快照），仅取上交所官方值
        off = dict(shares_latest) if d == latest_day else \
            sources.fetch_official_shares(etfs, d, include_szse=False)
        idx = dates_seq.index(d)
        prev_d = dates_seq[idx - 1] if idx > 0 else None
        # 沪市是否整体有变动：作为「深市某只未发布」的参照信号
        sh_moved = False
        if d == latest_day and prev_d:
            for e in etfs:
                if e["exch"] != "SH":
                    continue
                nv = off.get(e["code"])
                pv = shares_seq.get(e["code"], {}).get(prev_d)
                if nv is not None and pv is not None and abs(nv - pv) > 1e-3:
                    sh_moved = True
                    break
        written = 0
        for e in etfs:
            k = klines.get(e["code"], {}).get(d)
            if not k:
                continue
            close, avg = k
            sh = off.get(e["code"])
            cur = shares_seq.get(e["code"], {}).get(d)
            if sh is None and cur is not None:
                sh = cur  # 官方没取到就保留原值，别把好数据擦掉
            prev = shares_seq.get(e["code"], {}).get(prev_d) if prev_d else None
            # 单只级防滞后（2026-11-11 事故：159919 快照仍是前一日值，其余 15 只正常）：
            # 深市某只快照等于前一交易日、而沪市已整体变动 → 判定该只尚未发布，
            # 宁可留空（次日 08:00 自愈回填），也不把旧值当成当日数据写进去。
            if (d == latest_day and e["exch"] == "SZ" and sh is not None
                    and prev is not None and abs(sh - prev) < 1e-3 and sh_moved):
                # 消息里保留 run.sh 的触发短语，便于当晚继续延迟重试（深市逐只错峰刷新）
                print("  ⏸ %s 深市快照仍等于前一交易日（%.4f），判定为交易所份额尚未发布"
                      "（深市单只滞后），本日留空待次日自愈" % (e["code"], sh))
                sh = None
            flow = None
            if sh is not None and prev is not None and avg:
                flow = round((sh - prev) * avg, 4)
            writer.upsert_etf_daily(e["code"], d, round(sh, 4) if sh is not None else None, flow, close)
            shares_seq.setdefault(e["code"], {})[d] = sh
            written += 1
        print("  %s 写入 %d 只 ETF%s" % (d, written, "（dry-run）" if args.dry_run else ""))
        if not args.dry_run:
            db.commit()

    # ---------- 6) 中金所期货持仓（逐日回补，含最新日修正） ----------
    fut_last = store.get_futures_last_date(db, member)
    fut_targets = [d for d in dates_seq if fut_last is None or d >= fut_last]
    for day in fut_targets:
        try:
            fdata = sources.fetch_cffex_day(day)
        except Exception as ex:
            print("⚠ 期货 %s 抓取失败: %s" % (day, ex))
            continue
        if all(fdata.get(p) is None for p in config.PRODUCTS):
            print("⚠ 中金所 %s 无持仓数据（可能尚未公布），已跳过" % day)
            continue
        writer.replace_futures_day(day, member, fdata)
        net = sum((fdata[p]["short"] - fdata[p]["long"])
                  for p in config.PRODUCTS if fdata.get(p))
        print("  期货 %s 四品种净空头合计 %d 手" % (day, net))
        if not args.dry_run:
            db.commit()

    # ---------- 7) 基准指数（只补齐缺失日期，历史点位不会变） ----------
    try:
        idx_close = sources.fetch_index_close()
        existing = store.get_benchmark_dates(db, config.BENCHMARK_CODE)
        added = 0
        for d in dates_seq:
            if d in idx_close and d not in existing:
                writer.add_benchmark(config.BENCHMARK_CODE, d, idx_close[d])
                added += 1
        print("  基准指数 %s 补齐 %d 个交易日" % (config.BENCHMARK_NAME, added))
    except Exception as ex:
        print("⚠ 基准指数抓取失败（不影响主流程）: %s" % ex)

    # ---------- 8) 收尾 ----------
    updated = datetime.now().strftime("%Y-%m-%d %H:%M") + " (北京时间)"
    writer.finish(updated)

    # ---------- 9) 异动通知：当日净流入 |x| ≥ 阈值（默认 100 亿）推钉钉 ----------
    # 只有真正写入新交易日才推送；份额修正运行（次日 08:00 自愈）不重复推送
    # 通知失败绝不影响已写入的数据
    try:
        flows = store.get_flow_by_date(db)
        alert = build_flow_alert(flows, dates_seq[-1])
        if alert is None:
            tv = flows.get(dates_seq[-1]) if flows else None
            print("  · 当日净流入 %s，未达 ±%g 亿通知阈值"
                  % ("%+.1f 亿" % tv if tv is not None else "无数据",
                     config.NOTIFY_FLOW_THRESHOLD))
        elif not missing:
            print("  ⚑ 当日合计达阈值（%s），但本次为份额修正运行，不重复推送"
                  % alert["content"])
        elif args.dry_run:
            print("  ⚑ [dry-run] 将推送钉钉：%s %s / %s"
                  % (alert["label"], alert["title"], alert["content"]))
        else:
            print("  ⚑ 触发异动通知：%s %s" % (alert["title"], alert["content"]))
            _push().push_dingding_sign_by_up(None, alert)
    except Exception as ex:  # noqa: BLE001
        print("⚠ 钉钉通知发送失败（数据已写入，不受影响）: %s" % ex)

    if args.dry_run:
        print("[dry-run] 未写入数据库：ETF %d 行 / 期货 %d 日 / 合约 %d 行 / 指数 %d 行"
              % (writer.n_etf, writer.n_fut_day, writer.n_contract, writer.n_bench))
        return

    # 完整性提示：份额不可回溯，整天缺失的净流入无法补救
    gaps = db.query(
        "SELECT trade_date FROM etf_daily GROUP BY trade_date "
        "HAVING SUM(CASE WHEN flow_yi IS NOT NULL THEN 1 ELSE 0 END) = 0 ORDER BY trade_date")
    if gaps:
        g = [r["trade_date"] for r in gaps]
        print("ℹ 净流入整天缺失 %d 个交易日（份额无法回溯）：%s%s"
              % (len(g), "、".join(g[:6]), " …" if len(g) > 6 else ""))

    print("✓ 已写入数据库，最新交易日 %s，更新时间 %s" % (dates_seq[-1], updated))


def main():
    # ---------- 模式分发：容器入口固定是 main.py ----------
    #   python main.py            → 常驻调度（每天 08:00 抓前一交易日，其余时间睡眠）
    #   python main.py --once     → 跑一次立即退出（run.sh / 手工补数用）
    #   python main.py --dry-run 等其他参数 → 跑一次立即退出（原有行为不变）
    if len(sys.argv) == 1:
        import scheduler
        return scheduler.main()

    ap = argparse.ArgumentParser(description="国家队ETF动向追踪 - 每日抓取入库")
    ap.add_argument("--once", action="store_true",
                    help="跑一次即退出（与带其他参数同义，仅为语义明确）")
    ap.add_argument("--dry-run", action="store_true", help="只抓取不写库")
    ap.add_argument("--force", action="store_true", help="跳过份额发布校验")
    ap.add_argument("--init", action="store_true", help="只建表并写入字典数据")
    ap.add_argument("--check", action="store_true", help="连接与数据体检")
    ap.add_argument("--skip-schema", action="store_true", help="跳过建表检查")
    args = ap.parse_args()

    try:
        conf = config.db_conf()
    except config.MissingConfig as ex:
        print("✗ %s" % ex)
        sys.exit(2)

    # 服务器排查用：明确本次到底读了哪些配置文件（后者覆盖前者）
    if config.ENV_SOURCES:
        print("配置文件：%s" % " → ".join(config.ENV_SOURCES))
    if (config.HERE / ".env.local").exists():
        print("⚠ 检测到 %s，其优先级高于 .env；服务器上建议只保留 .env"
              % (config.HERE / ".env.local"))

    db = Database(conf)
    try:
        db.connect()
    except Exception as ex:
        print("✗ 数据库连接失败：%s" % ex)
        print("  请检查 .env.local 中的 DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD")
        sys.exit(2)
    print("已连接：%s" % db.info())

    try:
        if not args.skip_schema:
            n = store.ensure_schema(db)
            print("表结构检查完成（执行 %d 条 DDL）" % n)
        store.seed_dictionaries(db)

        if args.init:
            print("表结构已就绪：")
            for k, v in store.counts(db).items():
                print("   %-18s %d" % (k, v))
            return
        if args.check:
            do_check(db)
            return
        run(db, args)
    finally:
        db.close()


if __name__ == "__main__":
    main()
