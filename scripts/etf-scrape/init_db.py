#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
init_db.py —— 连接测试 + 建表 + 写入字典数据（不做任何删除）

用法：
  python scripts/etf-scrape/init_db.py
  python scripts/etf-scrape/init_db.py --check   # 只做连接测试
"""

import argparse
import sys

import config
import store
from db import Database

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def main():
    ap = argparse.ArgumentParser(description="初始化数据库表结构")
    ap.add_argument("--check", action="store_true", help="只测试连接，不建表")
    args = ap.parse_args()

    try:
        conf = config.db_conf()
    except config.MissingConfig as ex:
        print("✗ %s" % ex)
        sys.exit(2)

    print("配置：client=%s host=%s port=%s db=%s user=%s ssl=%s"
          % (conf["client"], conf["host"], conf["port"], conf["database"],
             conf["user"] or "-", conf["ssl"]))
    if config.ENV_SOURCES:
        print("读取配置文件：%s" % " → ".join(config.ENV_SOURCES))
    print("建表脚本：%s" % config.schema_file(conf["client"]))

    db = Database(conf)
    try:
        db.connect()
    except Exception as ex:
        print("✗ 连接失败：%s" % ex)
        print("  1) 数据库是否已启动、端口是否正确")
        print("  2) 库 %s 是否已创建（本脚本只建表，不建库）" % conf["database"])
        print("  3) 账号密码 / 白名单 / SSL 设置")
        sys.exit(2)

    print("✓ 连接成功：%s" % db.info())
    if args.check:
        db.close()
        return

    n = db.apply_schema()
    print("✓ 建表完成（执行 %d 条 DDL）" % n)
    store.seed_dictionaries(db)
    print("✓ 字典数据已写入（期货品种 / 基准指数 / 元数据）")

    print("当前表行数：")
    for k, v in store.counts(db).items():
        print("   %-18s %d" % (k, v))
    print("\n下一步：python scripts/etf-scrape/import_json.py  # 导入历史数据")
    db.close()


if __name__ == "__main__":
    main()
