#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
db.py —— 极简数据库访问层，同时支持 PostgreSQL / MySQL

- 所有 SQL 统一用 ? 作为占位符，内部转换为驱动需要的 %s
- query() 返回 dict 列表；date / Decimal 自动转成 str / float，方便直接写 JSON
"""

import datetime
import decimal
from pathlib import Path
from typing import Iterable, List, Optional

import config


def _norm(v):
    """把驱动返回的特殊类型转成 Python 原生类型"""
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, datetime.date):
        return v.isoformat()
    return v


def split_sql(text: str) -> List[str]:
    """去掉 -- 注释后按分号拆分语句（DDL 中不含分号字符串，简单拆分即可）"""
    kept = []
    for line in text.splitlines():
        if line.strip().startswith("--"):
            continue
        kept.append(line)
    body = "\n".join(kept)
    return [s.strip() for s in body.split(";") if s.strip()]


class Database:
    def __init__(self, conf: Optional[dict] = None):
        self.conf = conf or config.db_conf()
        self.client = self.conf["client"]
        self._conn = None

    # ---------------- 连接 ----------------
    def connect(self) -> "Database":
        c = self.conf
        if self.client == "postgres":
            import psycopg
            from psycopg.rows import dict_row

            kwargs = dict(
                host=c["host"], port=c["port"], dbname=c["database"],
                user=c["user"], password=c["password"], connect_timeout=15,
                sslmode="require" if c["ssl"] else "prefer",
                row_factory=dict_row,
            )
            if c.get("schema"):
                kwargs["options"] = "-c search_path=%s" % c["schema"]
            self._conn = psycopg.connect(**kwargs)
        else:
            import pymysql
            from pymysql.cursors import DictCursor

            self._conn = pymysql.connect(
                host=c["host"], port=c["port"], user=c["user"],
                password=c["password"], database=c["database"],
                charset="utf8mb4", cursorclass=DictCursor,
                autocommit=False, connect_timeout=15,
                ssl_disabled=not c["ssl"],
            )
        return self

    @property
    def conn(self):
        if self._conn is None:
            self.connect()
        return self._conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.rollback()
        self.close()

    # ---------------- 语句执行 ----------------
    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s")

    def query(self, sql: str, params: Iterable = ()) -> List[dict]:
        with self.conn.cursor() as cur:
            cur.execute(self._sql(sql), tuple(params))
            rows = cur.fetchall()
        return [{k: _norm(v) for k, v in dict(r).items()} for r in rows]

    def query_one(self, sql: str, params: Iterable = ()) -> Optional[dict]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Iterable = (), default=None):
        row = self.query_one(sql, params)
        if not row:
            return default
        return next(iter(row.values()))

    def execute(self, sql: str, params: Iterable = ()) -> int:
        with self.conn.cursor() as cur:
            cur.execute(self._sql(sql), tuple(params))
            return cur.rowcount

    def executemany(self, sql: str, rows: Iterable[Iterable]) -> int:
        rows = [tuple(r) for r in rows]
        if not rows:
            return 0
        with self.conn.cursor() as cur:
            cur.executemany(self._sql(sql), rows)
            return len(rows)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        try:
            self.conn.rollback()
        except Exception:
            pass

    # ---------------- 建表 ----------------
    def apply_schema(self, path: Optional[Path] = None) -> int:
        path = path or config.schema_file(self.client)
        statements = split_sql(Path(path).read_text(encoding="utf-8"))
        n = 0
        for stmt in statements:
            self.execute(stmt)
            n += 1
        self.commit()
        return n

    def info(self) -> str:
        c = self.conf
        return "%s://%s@%s:%s/%s" % (c["client"], c["user"] or "-", c["host"], c["port"], c["database"])
