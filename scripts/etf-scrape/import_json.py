#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
import_json.py —— 把 data/data.json 的历史数据一次性导入数据库

用法：
  python scripts/etf-scrape/import_json.py                 # 默认导入 data/data.json（先清空目标表）
  python scripts/etf-scrape/import_json.py --keep          # 不清空，按主键追加（遇到重复会报错）
  python scripts/etf-scrape/import_json.py --json path.json
  python scripts/etf-scrape/import_json.py --dry-run       # 只统计不写库

幂等说明：默认模式会先清空这几张表再全量写入，重跑结果一致。
"""

import argparse
import json
import sys
from pathlib import Path

import config
import store
from db import Database

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

# 清空顺序：子表 → 父表
CLEAR_ORDER = ["futures_contract", "futures_daily", "benchmark_daily", "etf_daily",
               "baseline_holder", "baseline", "etf", "benchmark_index",
               "futures_product", "meta"]

CHUNK = 500


def chunks(seq, n=CHUNK):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def main():
    ap = argparse.ArgumentParser(description="把 data.json 导入数据库")
    ap.add_argument("--json", default=str(config.DATA_JSON))
    ap.add_argument("--keep", action="store_true", help="不清空已有数据")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = ap.parse_args()

    path = Path(args.json)
    if not path.exists():
        print("✗ 找不到数据文件：%s" % path)
        sys.exit(2)
    with open(path, encoding="utf-8") as f:
        D = json.load(f)

    etfs = D.get("etfs") or []
    dates = D.get("dates") or []
    series = D.get("series") or {}
    futures = D.get("futures") or {}
    benchmark = D.get("benchmark") or {}
    baseline = D.get("baseline") or {}

    # ---------- 组织待写入的行 ----------
    etf_rows = [(e["code"], e.get("name"), e.get("full"), e.get("exch"),
                 e.get("index"), e.get("gjd_note"), i, 1)
                for i, e in enumerate(etfs)]

    daily_rows = []
    for i, d in enumerate(dates):
        for e in etfs:
            c = e["code"]
            s = series.get(c) or {}
            arr_shares = s.get("shares") or []
            arr_flow = s.get("flow") or []
            arr_close = s.get("close") or []
            shares = arr_shares[i] if i < len(arr_shares) else None
            flow = arr_flow[i] if i < len(arr_flow) else None
            close = arr_close[i] if i < len(arr_close) else None
            if shares is None and flow is None and close is None:
                continue  # 三列全空没有意义，不建行
            daily_rows.append((c, d, shares, flow, close))

    bench_rows = []
    for i, d in enumerate(benchmark.get("dates") or []):
        v = (benchmark.get("close") or [])[i] if i < len(benchmark.get("close") or []) else None
        if v is not None:
            bench_rows.append((benchmark.get("code") or config.BENCHMARK_CODE, d, v))

    fut_dates = futures.get("dates") or dates
    fut_series = futures.get("series") or {}
    fut_rows = []
    for p in config.PRODUCTS:
        s = fut_series.get(p) or {}
        long_arr, short_arr = s.get("long") or [], s.get("short") or []
        for i, d in enumerate(fut_dates):
            if i >= len(long_arr) or i >= len(short_arr):
                continue
            lv, sv = long_arr[i], short_arr[i]
            if lv is None and sv is None:
                continue
            lv = lv or 0
            sv = sv or 0
            fut_rows.append((d, p, futures.get("member") or config.FUT_MEMBER, lv, sv, sv - lv))

    contract_rows = []
    latest = futures.get("latest") or {}
    if latest.get("date"):
        for p in config.PRODUCTS:
            for row in (latest.get("contracts") or {}).get(p) or []:
                contract_rows.append((latest["date"], p, row[0],
                                      futures.get("member") or config.FUT_MEMBER,
                                      row[1], row[2], row[3], row[4]))

    base_rows = []
    if baseline:
        base_rows.append((1, baseline.get("asof"), baseline.get("total_value_yi"),
                          baseline.get("note"), baseline.get("source")))
    holder_rows = [(1, h.get("name"), h.get("etf_count"), h.get("shares_yi"),
                    h.get("value_yi"), h.get("avg_pct"), i)
                   for i, h in enumerate(baseline.get("holders") or [])]

    print("待导入：")
    print("   ETF 基础信息      %d 只" % len(etf_rows))
    print("   ETF 日度数据      %d 行（%d 个交易日）" % (len(daily_rows), len(dates)))
    print("   基准指数日线      %d 行" % len(bench_rows))
    print("   期货品种日度      %d 行" % len(fut_rows))
    print("   期货合约明细      %d 行（仅 %s）" % (len(contract_rows), latest.get("date") or "—"))
    print("   官方持仓基准      %d 位持有人" % len(holder_rows))

    if args.dry_run:
        print("[dry-run] 未连接数据库")
        return

    try:
        conf = config.db_conf()
    except config.MissingConfig as ex:
        print("✗ %s" % ex)
        sys.exit(2)

    db = Database(conf)
    try:
        db.connect()
    except Exception as ex:
        print("✗ 数据库连接失败：%s" % ex)
        sys.exit(2)
    print("已连接：%s" % db.info())

    n = store.ensure_schema(db)
    print("表结构检查完成（执行 %d 条 DDL）" % n)

    if not args.keep:
        print("清空目标表 …")
        for t in CLEAR_ORDER:
            db.execute("DELETE FROM %s" % t)
        db.commit()

    db.executemany(
        "INSERT INTO etf (code, name, full_name, exch, tracking_index, gjd_note, sort_order, is_active) "
        "VALUES (?,?,?,?,?,?,?,?)", etf_rows)
    store.seed_dictionaries(db)

    for part in chunks(daily_rows):
        db.executemany(
            "INSERT INTO etf_daily (code, trade_date, shares_yi, flow_yi, close_price) "
            "VALUES (?,?,?,?,?)", part)
        db.commit()

    for part in chunks(bench_rows):
        db.executemany(
            "INSERT INTO benchmark_daily (index_code, trade_date, close_value) VALUES (?,?,?)", part)
        db.commit()

    for part in chunks(fut_rows):
        db.executemany(
            "INSERT INTO futures_daily (trade_date, product_code, member, long_pos, short_pos, net_short) "
            "VALUES (?,?,?,?,?,?)", part)
        db.commit()

    for part in chunks(contract_rows):
        db.executemany(
            "INSERT INTO futures_contract (trade_date, product_code, contract_code, member, "
            "long_pos, long_chg, short_pos, short_chg) VALUES (?,?,?,?,?,?,?,?)", part)
        db.commit()

    if base_rows:
        db.executemany("INSERT INTO baseline (id, asof, total_value_yi, note, source) VALUES (?,?,?,?,?)",
                       base_rows)
        db.executemany(
            "INSERT INTO baseline_holder (baseline_id, name, etf_count, shares_yi, value_yi, avg_pct, sort_order) "
            "VALUES (?,?,?,?,?,?,?)", holder_rows)
        db.commit()

    store.set_meta(db, "futures_member", futures.get("member") or config.FUT_MEMBER)
    store.set_meta(db, "benchmark_code", benchmark.get("code") or config.BENCHMARK_CODE)
    store.set_meta(db, "data_updated", D.get("updated") or "")
    store.set_meta(db, "sample", "1" if D.get("sample") else "0")
    db.commit()

    print("✓ 导入完成：")
    for k, v in store.counts(db).items():
        print("   %-18s %d" % (k, v))
    db.close()


if __name__ == "__main__":
    main()
