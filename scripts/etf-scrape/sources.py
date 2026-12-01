#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sources.py —— 三路数据源抓取（纯网络请求，不碰数据库）

1. 行情（日K线：收盘价 / 成交量 / 成交额 → 成交均价）
     主源 腾讯行情，候补 东方财富（东财对 IP 敏感，机房/海外 IP 常被直接断连）
     另：东财实时总市值 → 份额兜底
2. 交易所官方：上交所 ETF 规模（支持按日期查历史）、深交所 ETF 当日快照
3. 中金所：每日各品种前 20 会员持仓排名 CSV（提取中信期货席位）
"""

import http.client
import json
import socket
import sys
import time
import urllib.error
import urllib.request

import config

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

HEADERS = {"Referer": "https://quote.eastmoney.com/",
           "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
           "Connection": "close"}

# ---- 行情主源：腾讯 ----
# 字段：日期,开,收,高,低,成交量(手),{},涨跌幅,成交额(万元),...
# 末尾留空 = 不复权，与东财 fqt=0 同口径（ETF 分红除权日不会把历史价格改掉）
TENCENT_KLINE_URL = ("https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
                     "?param={sym},day,,,{n},")

# ---- 行情候补：东方财富 ----
KLINE_URL = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
             "?secid={secid}&fields1=f1,f2,f3"
             "&fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=0&end=20500101&lmt=400")
QUOTE_URL = ("https://push2.eastmoney.com/api/qt/stock/get"
             "?secid={secid}&fields=f43,f57,f58,f116,f117")
CFFEX_URL = "http://www.cffex.com.cn/sj/ccpm/{ym}/{d}/{product}_1.csv"

SSE_SHARE_URL = ("https://query.sse.com.cn/commonQuery.do?jsonCallBack=cb&isPagination=true"
                 "&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE={date}"
                 "&pageHelp.pageSize=2000&pageHelp.pageNo=1&pageHelp.beginPage=1"
                 "&pageHelp.endPage=1&pageHelp.cacheSize=1")
SZSE_SHARE_URL = ("http://www.szse.cn/api/report/ShowReport/data?SHOWTYPE=JSON"
                  "&CATALOGID=1945&TABKEY=tab1&txtQueryDate={date}"
                  "&txtQueryKeyAndJC={code}&random=0.5")


RETRY_TIMES = 3                     # 单个请求最多尝试次数（含首次）
RETRY_BACKOFF = (2, 5)              # 每次重试前的等待（秒）


def http_get(url, binary=False, referer=None, timeout=20, retries=None):
    """带重试的 GET。

    东财/交易所接口偶尔会 RemoteDisconnected、超时或直接 502，一次抖动就让整次抓取
    崩掉是不可接受的——份额不可回溯，崩一次就少一天数据（2026-11-12 就是这样丢的）。
    """
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    attempts = RETRY_TIMES if retries is None else max(1, retries)
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            return raw if binary else raw.decode("utf-8", "replace")
        except (urllib.error.URLError, http.client.HTTPException, socket.timeout,
                ConnectionError, OSError) as ex:
            last = ex
            if i + 1 >= attempts:
                break
            wait = RETRY_BACKOFF[min(i, len(RETRY_BACKOFF) - 1)]
            sys.stderr.write("  ↻ 请求失败（%s: %s），%ds 后第 %d 次重试\n"
                             % (type(ex).__name__, ex, wait, i + 2))
            sys.stderr.flush()
            time.sleep(wait)
    raise last


def secid(code, exch):
    return ("1." if exch == "SH" else "0.") + code


def tx_symbol(code, exch):
    return ("sh" if exch == "SH" else "sz") + code


# ---------------- 行情：腾讯为主，东财候补 ----------------
def fetch_kline_tencent(code, exch, days=400):
    """腾讯日K：返回 {date: (close, avg_price)}；avg = 成交额 ÷ 成交量(份)

    2026-11-12 事故的教训：东财 push2his 对 IP 敏感，机房/海外 IP 会被直接断连，
    一次断连就丢一整天份额（份额不可回溯）。腾讯接口口径一致且不限 IP，做主源。
    """
    sym = tx_symbol(code, exch)
    d = json.loads(http_get(TENCENT_KLINE_URL.format(sym=sym, n=days),
                            referer="https://gu.qq.com/"))
    node = (d.get("data") or {}).get(sym) or {}
    rows = node.get("day") or node.get("qfqday") or []
    out = {}
    for r in rows:
        try:
            date, close = r[0], float(r[2])
            vol = float(r[5] or 0)                                   # 手 = 100 份
            amount = float(r[8]) * 1e4 if len(r) > 8 and r[8] else 0.0  # 万元 → 元
        except (IndexError, TypeError, ValueError):
            continue  # 单行脏数据跳过，不影响整只
        out[date] = (close, amount / (vol * 100) if vol > 0 and amount > 0 else None)
    return out


def fetch_kline_eastmoney(code, exch):
    """东财日K（候补）：返回 {date: (close, avg_price)}；avg = 成交额 ÷ 成交量(份)"""
    d = json.loads(http_get(KLINE_URL.format(secid=secid(code, exch))))
    out = {}
    for line in (d.get("data") or {}).get("klines") or []:
        p = line.split(",")
        date, close, vol, amount = p[0], float(p[2]), float(p[5]), float(p[6])
        # 成交量单位为「手」=100 份
        avg = amount / (vol * 100) if vol > 0 else None
        out[date] = (close, avg)
    return out


def fetch_kline(code, exch):
    """日K线统一入口：腾讯 → 东财候补；两者都失败才抛异常（上层按单只容错）"""
    try:
        k = fetch_kline_tencent(code, exch)
        if k:
            return k
        print("  ↻ 腾讯K线为空，改用东财候补（%s）" % code)
    except Exception as ex:  # noqa: BLE001 - 主源任何异常都只降级，不中断
        print("  ↻ 腾讯K线失败（%s: %s），改用东财候补（%s）"
              % (type(ex).__name__, ex, code))
    return fetch_kline_eastmoney(code, exch)


def fetch_realtime_shares(etfs, close_map):
    """逐只取总市值 f116 ÷ 收盘价 → 份额(亿份)。批量接口对 ETF 不返回该字段，只能单票查。"""
    shares = {}
    for e in etfs:
        try:
            d = json.loads(http_get(QUOTE_URL.format(secid=secid(e["code"], e["exch"]))))
            it = d.get("data") or {}
            f43, f116 = it.get("f43"), it.get("f116")
            close = close_map.get(e["code"]) or (f43 / 1000 if f43 else None)
            if not f116 or not close:
                continue
            shares[e["code"]] = f116 / close / 1e8
        except Exception as ex:
            print("  ⚠ 东财份额获取失败", e["code"], ex)
    return shares


# ---------------- 交易所官方份额 ----------------
def fetch_sse_shares(date_str):
    """上交所 ETF 规模，按日期查询（支持历史）。返回 {code: 亿份}"""
    txt = http_get(SSE_SHARE_URL.format(date=date_str), referer="https://www.sse.com.cn/")
    body = txt[txt.find("(") + 1: txt.rfind(")")]
    d = json.loads(body)
    rows = ((d.get("pageHelp") or {}).get("data")) or []
    out = {}
    for r in rows:
        code, vol = r.get("SEC_CODE"), r.get("TOT_VOL")
        if code and vol not in (None, ""):
            out[code] = float(vol) / 1e4  # 万份 → 亿份
    return out


def fetch_szse_share(code, date_str):
    """深交所 ETF「当前规模」（仅当日快照，无历史）。返回 亿份 或 None"""
    d = json.loads(http_get(SZSE_SHARE_URL.format(date=date_str, code=code),
                            referer="http://www.szse.cn/"))
    rows = ((d[0].get("data") if d else None) or [])
    if not rows:
        return None
    v = rows[0].get("dqgm")
    return float(v.replace(",", "")) / 1e4 if v else None


def fetch_official_shares(etfs, date_str, include_szse=True):
    """
    交易所官方份额。沪市按日期批量查（可查历史）；
    深市只有当日快照，查询历史日期时必须关掉 include_szse，否则会把今天的份额当成历史值。
    """
    out = {}
    try:
        sse = fetch_sse_shares(date_str)
        for e in etfs:
            if e["exch"] == "SH" and e["code"] in sse:
                out[e["code"]] = sse[e["code"]]
    except Exception as ex:
        print("  ⚠ 上交所份额获取失败:", ex)
    if include_szse:
        for e in etfs:
            if e["exch"] == "SZ":
                try:
                    v = fetch_szse_share(e["code"], date_str)
                    if v:
                        out[e["code"]] = v
                except Exception as ex:
                    print("  ⚠ 深交所份额获取失败", e["code"], ex)
    return out


# ---------------- 中金所：前20会员持仓排名 ----------------
def fetch_cffex_day(date_str):
    """
    抓某交易日四个品种的排名 CSV，合并出目标席位的持仓。
    返回 {product: {"rows": [[合约,多,多增,空,空增],...], "long": n, "short": n}}
    未公布/抓取失败的品种为 None。
    """
    ym, d = date_str[:7].replace("-", ""), date_str[8:10]
    result = {}
    for p in config.PRODUCTS:
        try:
            raw = http_get(CFFEX_URL.format(ym=ym, d=d, product=p), binary=True)
            text = raw.decode("gbk", "replace")
        except Exception:
            result[p] = None
            continue
        merged = {}
        for line in text.splitlines():
            cols = [c.strip() for c in line.split(",")]
            if len(cols) < 12 or not cols[1].startswith(p):
                continue
            # 0日期 1合约 2名次 3成交会员 4成交量 5增减
            # 6持买会员 7持买单量 8增减 9持卖会员 10持卖单量 11增减
            # 同一席位的持买/持卖可能出现在不同名次的行，按合约合并
            if config.FUT_MEMBER in cols[6]:
                m = merged.setdefault(cols[1], {"long": 0, "dlong": 0, "short": 0, "dshort": 0})
                m["long"], m["dlong"] = int(cols[7]), int(cols[8])
            if config.FUT_MEMBER in cols[9]:
                m = merged.setdefault(cols[1], {"long": 0, "dlong": 0, "short": 0, "dshort": 0})
                m["short"], m["dshort"] = int(cols[10]), int(cols[11])

        rows, tot_long, tot_short = [], 0, 0
        for contract in sorted(merged):
            m = merged[contract]
            rows.append([contract, m["long"], m["dlong"], m["short"], m["dshort"]])
            tot_long += m["long"]
            tot_short += m["short"]
        result[p] = {"rows": rows, "long": tot_long, "short": tot_short}
    return result


# ---------------- 基准指数 ----------------
def fetch_index_close():
    """返回 {date: 收盘点位}；腾讯 → 东财候补"""
    code = config.BENCHMARK_SECID.split(".")[-1]
    exch = "SH" if config.BENCHMARK_SECID.startswith("1.") else "SZ"
    try:
        k = fetch_kline_tencent(code, exch)
        if k:
            return {d: c for d, (c, _avg) in k.items()}
        print("  ↻ 腾讯指数为空，改用东财候补（%s）" % config.BENCHMARK_CODE)
    except Exception as ex:  # noqa: BLE001
        print("  ↻ 腾讯指数失败（%s: %s），改用东财候补" % (type(ex).__name__, ex))
    d = json.loads(http_get(KLINE_URL.format(secid=config.BENCHMARK_SECID)))
    out = {}
    for row in (d.get("data") or {}).get("klines") or []:
        p = row.split(",")
        out[p[0]] = float(p[2])
    return out
