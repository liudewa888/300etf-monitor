#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
config.py —— 读取配置文件（Next.js 与抓取脚本共用同一套字段）

查找顺序（后面的覆盖前面的，即「本目录优先」）：
  1. <项目根>/.env            2. <项目根>/.env.local
  3. <本目录>/.env            4. <本目录>/.env.local
真实环境变量优先级最高。

这样 scripts/etf-scrape 可以整体拷走独立部署：只要目录内自带 .env.local 与 db/*.sql 即可运行。
"""

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent          # scripts/etf-scrape（或平铺部署目录）
# 项目根目录：源码位于 scripts/etf-scrape 时是两级之上；
# 独立/容器平铺部署（如 /app/config.py）时上级不足两层，直接以本目录为根
ROOT = HERE.parents[1] if len(HERE.parents) >= 2 else HERE.parent

ENV_FILES = [ROOT / ".env", ROOT / ".env.local", HERE / ".env", HERE / ".env.local"]

DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}


def _parse_env_file(path: Path) -> dict:
    out = {}
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        # 去掉行尾注释（仅当值未被引号包裹）
        if v and v[0] not in "\"'":
            v = v.split("#", 1)[0].strip()
        elif len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out


def load_env() -> dict:
    env = {}
    for p in ENV_FILES:
        if p.exists():
            env.update(_parse_env_file(p))
    # 真实环境变量优先级最高
    for k, v in os.environ.items():
        if k.startswith(("DB_", "DATA_", "FUT_", "BENCHMARK_", "DING_", "NOTIFY_", "SITE_")):
            env[k] = v
    return env


ENV = load_env()
ENV_SOURCES = [str(p) for p in ENV_FILES if p.exists()]


def env(key: str, default: str = "") -> str:
    return (ENV.get(key) or default).strip()


def env_bool(key: str, default: bool = False) -> bool:
    v = env(key, "true" if default else "false").lower()
    return v in ("1", "true", "yes", "on")


class MissingConfig(RuntimeError):
    pass


def db_conf() -> dict:
    """读取数据库连接配置；缺失关键字段时抛出可读的提示。"""
    client = env("DB_CLIENT", "postgres").lower()
    if client in ("postgresql", "pg"):
        client = "postgres"
    if client not in ("postgres", "mysql"):
        raise MissingConfig("DB_CLIENT 只能是 postgres 或 mysql，当前为：%s" % client)

    host = env("DB_HOST")
    database = env("DB_NAME")
    missing = [k for k, v in (("DB_HOST", host), ("DB_NAME", database)) if not v]
    if missing:
        raise MissingConfig(
            "数据库配置未填写：%s\n请打开 .env.local（项目根目录或本目录 scripts/etf-scrape）补全后重试。"
            % "、".join(missing)
        )

    port = env("DB_PORT") or str(DEFAULT_PORTS[client])
    try:
        port = int(port)
    except ValueError:
        raise MissingConfig("DB_PORT 必须是数字，当前为：%s" % port)

    return {
        "client": client,
        "host": host,
        "port": port,
        "database": database,
        "user": env("DB_USER"),
        "password": env("DB_PASSWORD"),
        "schema": env("DB_SCHEMA", "public") or "public",
        "ssl": env_bool("DB_SSL", False),
    }


# ---------------- 业务参数 ----------------
DB_CONF = None  # 需要时调用 db_conf()

FUT_MEMBER = env("FUT_MEMBER", "中信期货") or "中信期货"
PRODUCTS = ["IH", "IF", "IC", "IM"]
PRODUCT_NAMES = {"IH": "上证50", "IF": "沪深300", "IC": "中证500", "IM": "中证1000"}

BENCHMARK_SECID = env("BENCHMARK_SECID", "1.000300") or "1.000300"
BENCHMARK_CODE = env("BENCHMARK_CODE", "000300") or "000300"
BENCHMARK_NAME = env("BENCHMARK_NAME", "沪深300") or "沪深300"

SCHEMA_DIRS = [HERE / "db", ROOT / "db"]  # 本目录优先，便于独立部署


# ---------------- 钉钉通知（令牌在 conf.py，这里只放业务参数） ----------------
def _num(key: str, default: float) -> float:
    try:
        return float(env(key) or default)
    except ValueError:
        return default


# 当日净流入绝对值 ≥ 该阈值（亿）时推送
NOTIFY_FLOW_THRESHOLD = _num("NOTIFY_FLOW_THRESHOLD", 100.0)
# 通知里的「直达链接」
SITE_URL = env("SITE_URL", "https://liudewa.cc/etf")


def schema_file(client: str = None) -> Path:
    """建表 SQL：优先用本目录 db/，找不到再回落到项目根 db/"""
    c = client or (db_conf()["client"])
    name = "schema.%s.sql" % c
    for base in SCHEMA_DIRS:
        p = base / name
        if p.exists():
            return p
    return SCHEMA_DIRS[-1] / name


def data_json() -> Path:
    """历史数据种子文件：优先项目根 data/data.json，其次本目录 data/data.json"""
    for p in (ROOT / "data" / "data.json", HERE / "data" / "data.json"):
        if p.exists():
            return p
    return ROOT / "data" / "data.json"


DATA_JSON = data_json()
