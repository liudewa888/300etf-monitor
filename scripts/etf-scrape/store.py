#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
store.py —— 数据库读写封装（表结构见 db/schema.*.sql）
"""

from typing import Dict, List, Optional

import config

# ---------------- 建表与字典数据 ----------------
def ensure_schema(db) -> int:
    return db.apply_schema()


def seed_dictionaries(db):
    """写入品种字典、基准指数、元数据默认值（幂等）"""
    for i, p in enumerate(config.PRODUCTS):
        if db.query_one("SELECT 1 AS x FROM futures_product WHERE code = ?", (p,)):
            db.execute("UPDATE futures_product SET name = ?, sort_order = ? WHERE code = ?",
                       (config.PRODUCT_NAMES[p], i, p))
        else:
            db.execute("INSERT INTO futures_product (code, name, sort_order) VALUES (?,?,?)",
                       (p, config.PRODUCT_NAMES[p], i))
    if not db.query_one("SELECT 1 AS x FROM benchmark_index WHERE code = ?",
                        (config.BENCHMARK_CODE,)):
        db.execute("INSERT INTO benchmark_index (code, name) VALUES (?,?)",
                   (config.BENCHMARK_CODE, config.BENCHMARK_NAME))
    if not get_meta(db, "futures_member"):
        set_meta(db, "futures_member", config.FUT_MEMBER)
    db.commit()


# ---------------- 元数据 ----------------
def get_meta(db, key: str, default: str = "") -> str:
    row = db.query_one("SELECT meta_value FROM meta WHERE meta_key = ?", (key,))
    return row["meta_value"] if row and row["meta_value"] is not None else default


def set_meta(db, key: str, value: str):
    # 注意：MySQL 的 rowcount 只统计「实际发生变化」的行，值相同时会返回 0，
    # 因此这里先判断存在性，不能依赖 UPDATE 的返回值。
    if db.query_one("SELECT 1 AS x FROM meta WHERE meta_key = ?", (key,)):
        db.execute("UPDATE meta SET meta_value = ?, updated_at = CURRENT_TIMESTAMP WHERE meta_key = ?",
                   (value, key))
    else:
        db.execute("INSERT INTO meta (meta_key, meta_value) VALUES (?,?)", (key, value))


# ---------------- 读取 ----------------
def get_etfs(db) -> List[dict]:
    return db.query(
        "SELECT code, name, full_name, exch, tracking_index AS tracking_index, gjd_note "
        "FROM etf WHERE is_active = 1 ORDER BY sort_order, code"
    )


def get_trade_dates(db) -> List[str]:
    rows = db.query("SELECT DISTINCT trade_date FROM etf_daily ORDER BY trade_date")
    return [r["trade_date"] for r in rows]


def get_shares_map(db) -> Dict[str, Dict[str, Optional[float]]]:
    """{code: {date: shares_yi}}（含 None，用于判断前一交易日是否缺失）"""
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for r in db.query("SELECT code, trade_date, shares_yi FROM etf_daily ORDER BY trade_date"):
        out.setdefault(r["code"], {})[r["trade_date"]] = r["shares_yi"]
    return out


def get_flow_by_date(db) -> Dict[str, Optional[float]]:
    """{trade_date: 当日全部 ETF 合计净流入(亿)}，按日期升序；全为 NULL 的日期为 None"""
    rows = db.query(
        "SELECT trade_date, SUM(flow_yi) AS s FROM etf_daily "
        "GROUP BY trade_date ORDER BY trade_date")
    out: Dict[str, Optional[float]] = {}
    for r in rows:
        v = r["s"]
        out[r["trade_date"]] = float(v) if v is not None else None
    return out


def get_futures_last_date(db, member: str) -> Optional[str]:
    row = db.query_one("SELECT MAX(trade_date) AS d FROM futures_daily WHERE member = ?", (member,))
    return row["d"] if row and row["d"] else None


def get_benchmark_dates(db, code: str) -> set:
    rows = db.query("SELECT trade_date FROM benchmark_daily WHERE index_code = ?", (code,))
    return {r["trade_date"] for r in rows}


def counts(db) -> Dict[str, int]:
    tables = ["etf", "etf_daily", "benchmark_index", "benchmark_daily",
              "futures_product", "futures_daily", "futures_contract",
              "baseline", "baseline_holder", "meta"]
    out = {}
    for t in tables:
        v = db.scalar("SELECT COUNT(*) AS c FROM %s" % t)
        out[t] = int(v or 0)
    return out


# ---------------- 写入 ----------------
class Writer:
    """统一写入入口；dry_run=True 时只统计不落库"""

    def __init__(self, db, dry_run: bool = False):
        self.db = db
        self.dry_run = dry_run
        self.n_etf = 0
        self.n_fut_day = 0
        self.n_contract = 0
        self.n_bench = 0

    def upsert_etf_daily(self, code, date, shares, flow, close):
        self.n_etf += 1
        if self.dry_run:
            return
        self.db.execute("DELETE FROM etf_daily WHERE code = ? AND trade_date = ?", (code, date))
        self.db.execute(
            "INSERT INTO etf_daily (code, trade_date, shares_yi, flow_yi, close_price) "
            "VALUES (?,?,?,?,?)", (code, date, shares, flow, close))

    def replace_futures_day(self, date, member, fdata):
        """整日覆盖：先删当日该席位数据，再写入汇总与合约明细"""
        self.n_fut_day += 1
        self.n_contract += sum(len((fdata.get(p) or {}).get("rows") or []) for p in config.PRODUCTS)
        if self.dry_run:
            return
        self.db.execute("DELETE FROM futures_contract WHERE trade_date = ? AND member = ?", (date, member))
        self.db.execute("DELETE FROM futures_daily WHERE trade_date = ? AND member = ?", (date, member))
        for p in config.PRODUCTS:
            fp = fdata.get(p)
            if not fp:
                continue
            long_v, short_v = fp["long"] or 0, fp["short"] or 0
            self.db.execute(
                "INSERT INTO futures_daily (trade_date, product_code, member, long_pos, short_pos, net_short) "
                "VALUES (?,?,?,?,?,?)", (date, p, member, long_v, short_v, short_v - long_v))
            for row in fp.get("rows") or []:
                self.db.execute(
                    "INSERT INTO futures_contract (trade_date, product_code, contract_code, member, "
                    "long_pos, long_chg, short_pos, short_chg) VALUES (?,?,?,?,?,?,?,?)",
                    (date, p, row[0], member, row[1], row[2], row[3], row[4]))

    def add_benchmark(self, code, date, close):
        self.n_bench += 1
        if self.dry_run:
            return
        self.db.execute(
            "INSERT INTO benchmark_daily (index_code, trade_date, close_value) VALUES (?,?,?)",
            (code, date, close))

    def finish(self, updated: str):
        if self.dry_run:
            return
        set_meta(self.db, "data_updated", updated)
        set_meta(self.db, "sample", "0")
        self.db.commit()
