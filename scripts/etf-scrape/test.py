#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test.py —— 抓取脚本自检（默认不联网、不写库）

用法：
  python test.py            # 离线自检：配置 / SQL / 四个数据源解析 / 净流入公式（几秒）
  python test.py --net      # 额外验证真实数据源可达、字段能解析出来
  python test.py --db       # 额外验证数据库连接与数据完整性
  python test.py --all      # 全部（= --net --db）

退出码：0 全部通过；1 有失败项。
警告（⚠）不算失败，但值得看一眼，例如最新交易日距今较久。

为什么要有这个文件：
  run.sh 是「真抓真写」，出错会污染数据；本文件用内置样本数据验证解析逻辑，
  可以在动生产库之前确认代码、配置、网络、库表都正常。
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

import config  # noqa: E402
import db as dbmod  # noqa: E402
import main as scrape  # noqa: E402  (本文件也有 main()，用别名避免遮蔽)
import sources  # noqa: E402
import store  # noqa: E402
import scheduler  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

PASS, FAIL, WARN = [], [], []


# ---------------------------------------------------------------- 测试骨架
def ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


def case(name, fn):
    try:
        fn()
        PASS.append(name)
        print("  ✓ %s" % name)
    except Exception as ex:  # noqa: BLE001 - 测试失败要继续跑完其它用例
        FAIL.append((name, ex))
        print("  ✗ %s\n      %s" % (name, ex))


def warn(msg):
    WARN.append(msg)
    print("  ⚠ %s" % msg)


def section(title):
    print("\n【%s】" % title)


# ---------------------------------------------------------------- 样本数据
# 腾讯日K（主源）：日期,开,收,高,低,成交量(手),{},涨跌幅,成交额(万元),...
TENCENT_FIXTURE = (
    '{"code":0,"data":{'
    '"sh510300":{"day":['
    '["2026-11-05","3.88","3.90","3.92","3.86","800000.00",{},"0.51","31200.00","0.000","0.000"],'
    '["2026-11-06","3.90","3.95","3.98","3.88","1000000.00",{},"1.28","39000.00","0.000","0.000"]'
    "]},"
    '"sh000300":{"day":['
    '["2026-11-06","3900.00","3950.00","3960.00","3890.00","1000.00",{},"0.30","39000.00","0.000","0.000"]'
    "]}}}"
)
# 东方财富日K（候补）：日期,开,收,高,低,成交量(手),成交额(元)
KLINE_FIXTURE = (
    '{"data":{"klines":['
    '"2026-11-05,3.88,3.90,3.92,3.86,800000,312000000.0",'
    '"2026-11-06,3.90,3.95,3.98,3.88,1000000,390000000.0"'
    "]}}"
)
# 上交所 JSONP：TOT_VOL 单位「万份」
SSE_FIXTURE = (
    'cb({"pageHelp":{"data":['
    '{"SEC_CODE":"510300","TOT_VOL":"1234567.89"},'
    '{"SEC_CODE":"510500","TOT_VOL":"500000"}'
    "]}})"
)
# 深交所：dqgm 单位「万份」，带千分位
SZSE_FIXTURE = '[{"data":[{"dqgm":"1,234.56"}]}]'
# 中金所持仓排名 CSV：日期,合约,名次,成交会员,成交量,增减,持买会员,持买单量,增减,持卖会员,持卖单量,增减
# 中信期货同时出现在持买（第1行）与持卖（第3行）的两个名次里，用于验证「按合约合并」
CFFEX_FIXTURE = "\n".join([
    "日期,合约,名次,成交量排名会员,成交量,增减,持买单量排名会员,持买单量,增减,持卖单量排名会员,持卖单量,增减",
    "2026-11-06,IH2611,1,中信期货(代客),1000,10,中信期货(代客),300,20,国泰君安(代客),500,5",
    "2026-11-06,IH2611,2,国泰君安(代客),900,-3,永安期货(代客),200,1,华泰期货(代客),250,2",
    "2026-11-06,IH2611,3,华泰期货(代客),800,5,华泰期货(代客),150,-2,中信期货(代客),400,-5",
])


class _StubHTTP:
    """替换 sources.http_get，用样本数据替代真实网络请求

    tencent_broken=True 用于验证「腾讯不可用 → 自动降级到东财」的候补链路。
    """

    def __init__(self, tencent_broken=False):
        self.calls = 0
        self.tencent_broken = tencent_broken

    def __call__(self, url, binary=False, referer=None, timeout=20, retries=None):
        self.calls += 1
        if "gtimg" in url:                # 腾讯（主源，注意要排在 kline/get 之前判断）
            if self.tencent_broken:
                raise ConnectionError("test: 腾讯行情不可达")
            return TENCENT_FIXTURE
        if "kline/get" in url:            # 东方财富（候补）
            return KLINE_FIXTURE
        if "commonQuery" in url:          # 上交所
            return SSE_FIXTURE
        if "szse.cn" in url:              # 深交所
            return SZSE_FIXTURE
        if "cffex.com.cn" in url:         # 中金所（GBK CSV）
            return CFFEX_FIXTURE.encode("gbk") if binary else CFFEX_FIXTURE
        raise AssertionError("出现了未预期的请求，测试样本需要补充：" + url)


# ---------------------------------------------------------------- 1. 配置
def test_config_sources():
    ok(isinstance(config.ENV_SOURCES, list), "config.ENV_SOURCES 不是列表")
    if not config.ENV_SOURCES:
        warn("未读到任何配置文件（.env / .env.local），全靠环境变量")
    here_local = HERE / ".env.local"
    if here_local.exists():
        warn("本目录存在 .env.local，其优先级高于 .env；服务器上请只保留 .env")


def test_db_conf():
    conf = config.db_conf()
    ok(conf["client"] in ("postgres", "mysql"), "DB_CLIENT 非法：" + conf["client"])
    ok(isinstance(conf["port"], int) and conf["port"] > 0, "DB_PORT 必须是正整数")
    ok(conf["host"], "DB_HOST 为空")
    ok(conf["database"], "DB_NAME 为空")


def test_schema_files():
    for client in ("mysql", "postgres"):
        p = config.schema_file(client)
        ok(p.exists(), "建表脚本不存在：%s" % p)
        stmts = dbmod.split_sql(p.read_text(encoding="utf-8"))
        ok(len(stmts) >= 10, "%s 建表语句只有 %d 条（预期 ≥10）" % (p.name, len(stmts)))
        bad = [s for s in stmts if not s.upper().startswith("CREATE")]
        ok(not bad, "%s 中有非 CREATE 语句：%s" % (p.name, bad[:1]))


# ---------------------------------------------------------------- 2. 数据源解析
def test_http_retry():
    """一次网络抖动不能丢掉一整天数据：http_get 必须重试。"""
    import http.client as httpc
    calls = {"n": 0}

    def boom(req, timeout=None):
        calls["n"] += 1
        raise httpc.RemoteDisconnected("test: 对端直接断开")

    orig_open = sources.urllib.request.urlopen
    orig_sleep = sources.time.sleep
    sources.urllib.request.urlopen = boom
    sources.time.sleep = lambda s: None
    raised = False
    try:
        sources.http_get("https://example.invalid/kline", retries=3)
    except httpc.RemoteDisconnected:
        raised = True
    finally:
        sources.urllib.request.urlopen = orig_open
        sources.time.sleep = orig_sleep
    ok(raised, "重试用尽后应抛出原异常（供上层记失败）")
    ok(calls["n"] == 3, "应尝试 3 次，实际 %d 次" % calls["n"])


def test_kline_parse():
    """主源：腾讯日K → 收盘价 + 成交均价（成交额万元 ÷ 成交量手×100）"""
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        k = sources.fetch_kline("510300", "SH")
    finally:
        sources.http_get = orig
    ok(len(k) == 2, "日K线应解析出 2 个交易日，实际 %d" % len(k))
    close, avg = k["2026-11-06"]
    ok(abs(close - 3.95) < 1e-9, "收盘价解析错误：%s" % close)
    # 成交均价 = 成交额 ÷ (成交量手 × 100 份)；样本 39000 万元 ÷ 1 亿份 = 3.90
    ok(abs(avg - 3.90) < 1e-9, "成交均价换算错误：%s（应为 3.90）" % avg)
    ok(stub.calls == 1, "主源可用时不应多发请求，实际 %d 次" % stub.calls)


def test_kline_fallback():
    """腾讯挂了必须自动降级到东财，不能整次抓取失败"""
    stub = _StubHTTP(tencent_broken=True)
    orig = sources.http_get
    sources.http_get = stub
    try:
        k = sources.fetch_kline("510300", "SH")
    finally:
        sources.http_get = orig
    ok(len(k) == 2, "候补链路应仍解析出 2 个交易日，实际 %d" % len(k))
    close, avg = k["2026-11-06"]
    ok(abs(close - 3.95) < 1e-9, "候补收盘价解析错误：%s" % close)
    ok(abs(avg - 3.90) < 1e-9, "候补成交均价换算错误：%s（应为 3.90）" % avg)
    ok(stub.calls == 2, "应先试腾讯再试东财，共 2 次请求，实际 %d 次" % stub.calls)


def test_kline_both_down():
    """两个源都不可用时要抛异常（上层按单只容错，其余 ETF 照常入库）"""
    stub = _StubHTTP()

    def only_tencent_broken(url, **kw):
        if "gtimg" in url:
            raise ConnectionError("test: 腾讯行情不可达")
        if "kline/get" in url:
            raise ConnectionError("test: 东财也不可达")
        return stub(url, **kw)

    orig = sources.http_get
    sources.http_get = only_tencent_broken
    raised = False
    try:
        sources.fetch_kline("510300", "SH")
    except ConnectionError:
        raised = True
    finally:
        sources.http_get = orig
    ok(raised, "两个行情源都不可用时必须抛异常，不能返回空数据")


def test_index_parse():
    """基准指数：secid 1.000300 → 腾讯 sh000300"""
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        idx = sources.fetch_index_close()
    finally:
        sources.http_get = orig
    ok(idx.get("2026-11-06") == 3950.0, "基准指数收盘解析错误：%s" % idx.get("2026-11-06"))


def test_sse_parse():
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        sse = sources.fetch_sse_shares("2026-11-06")
    finally:
        sources.http_get = orig
    ok(abs(sse["510300"] - 123.456789) < 1e-6,
       "上交所份额「万份→亿份」换算错误：%s" % sse.get("510300"))
    ok(abs(sse["510500"] - 50.0) < 1e-9, "上交所份额换算错误：%s" % sse.get("510500"))


def test_szse_parse():
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        v = sources.fetch_szse_share("159919", "2026-11-06")
    finally:
        sources.http_get = orig
    ok(abs(v - 0.123456) < 1e-6, "深交所份额「去千分位+万份→亿份」错误：%s" % v)


def test_cffex_parse():
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        d = sources.fetch_cffex_day("2026-11-06")
    finally:
        sources.http_get = orig
    ih = d.get("IH")
    ok(ih is not None, "IH 品种解析失败")
    ok(ih["long"] == 300, "IH 多头持仓错：%s（应为 300）" % ih["long"])
    ok(ih["short"] == 400, "IH 空头持仓错：%s（应为 400）" % ih["short"])
    ok(len(ih["rows"]) == 1, "IH 合约数错：%d（同一合约应合并成 1 行）" % len(ih["rows"]))
    row = ih["rows"][0]
    ok(row[0] == "IH2611" and row[1] == 300 and row[3] == 400,
       "合约明细解析错：%s" % (row,))
    # 未出现在样本里的品种应返回空持仓而不是崩溃
    ok(d["IF"] is not None and d["IF"]["long"] == 0, "无数据品种应返回空持仓")


def test_official_shares_flow():
    """官方份额 + 前一日份额 → 净流入，与 main.py 口径一致"""
    stub = _StubHTTP()
    orig = sources.http_get
    sources.http_get = stub
    try:
        etfs = [{"code": "510300", "exch": "SH"}, {"code": "159919", "exch": "SZ"}]
        shares = sources.fetch_official_shares(etfs, "2026-11-06")
    finally:
        sources.http_get = orig
    ok(set(shares) == {"510300", "159919"}, "官方份额覆盖不全：%s" % list(shares))

    # 净流入 = (今日份额 - 昨日份额) × 成交均价（亿元）
    # 样本：123.456789 - 123.0 = 0.456789 亿份 × 3.9 元 = 1.7815 亿元
    prev, avg = 123.0, 3.9
    flow = round((shares["510300"] - prev) * avg, 4)
    ok(abs(flow - 1.7815) < 1e-4, "净流入公式结果异常：%s（预期 1.7815）" % flow)


# ---------------------------------------------------------------- 3. 联网（--net）
def test_net():
    try:
        k = sources.fetch_kline("510300", "SH")
    except Exception as ex:  # noqa: BLE001
        raise AssertionError("行情源（腾讯主源 / 东财候补）均不可达：%s" % ex)
    ok(len(k) >= 20, "行情源返回的K线过少（%d 条）" % len(k))
    latest = max(k)
    print("      行情最新交易日：%s，收盘 %.3f，均价 %.4f"
          % (latest, k[latest][0], k[latest][1] or 0))
    ok(k[latest][1] is not None, "成交均价为空，说明成交额字段没解析出来")

    try:
        sse = sources.fetch_sse_shares(latest)
    except Exception as ex:  # noqa: BLE001
        raise AssertionError("上交所不可达：%s" % ex)
    if not sse:
        warn("上交所 %s 的 ETF 规模为空（可能尚未发布）" % latest)
    else:
        ok("510300" in sse, "上交所数据里没有 510300")
        print("      上交所 510300 份额：%.4f 亿份" % sse["510300"])

    try:
        sz = sources.fetch_szse_share("159919", latest)
    except Exception as ex:  # noqa: BLE001
        warn("深交所接口异常：%s" % ex)
        sz = None
    if sz is None:
        warn("深交所 159919 取不到快照（非交易日或接口变动）")
    else:
        print("      深交所 159919 份额：%.4f 亿份" % sz)

    try:
        fut = sources.fetch_cffex_day(latest)
    except Exception as ex:  # noqa: BLE001
        warn("中金所接口异常：%s" % ex)
        fut = {}
    if fut and any(fut.get(p) for p in config.PRODUCTS):
        net = sum((fut[p]["short"] - fut[p]["long"]) for p in config.PRODUCTS if fut.get(p))
        print("      中金所 %s %s 净空头：%d 手" % (latest, config.FUT_MEMBER, net))
    else:
        warn("中金所 %s 无持仓数据（可能尚未公布）" % latest)


# ---------------------------------------------------------------- 3. 钉钉通知（离线）
def test_alert_build():
    """阈值判断 + 消息文案，与 main.py 里实际发送的那份完全同源"""
    flows = {"2026-11-0%d" % i: 10.0 for i in range(1, 9)}
    flows["2026-11-09"] = 136.6

    msg = scrape.build_flow_alert(flows, "2026-11-09")
    ok(msg is not None, "136.6 亿应触发通知，实际没触发")
    ok(msg["label"] == "ETF主力异动通知(2026.11.09)", "标题日期格式错：%s" % msg["label"])
    ok(msg["title"] == "净流入", "正数标题应为「净流入」，实际 %s" % msg["title"])
    # 近5日 = 最近 5 个交易日（含当日）：10×4 + 136.6；近20日 = 10×8 + 136.6
    ok(msg["content"] == "当日: +136.6亿, 近5日: +176.6亿,  近20日: +216.6亿",
       "正文格式错：%s" % msg["content"])
    ok(bool(msg["link"]) and msg["link"].startswith("http"), "缺少直达链接")

    # 阈值边界：|x| ≥ 100 才推
    for v, expect in ((99.9, False), (100.0, True), (-99.9, False), (-100.0, True)):
        got = scrape.build_flow_alert({"2026-11-09": v}, "2026-11-09") is not None
        ok(got is expect, "%+.1f 亿的触发判断错（期望 %s）" % (v, expect))

    neg = scrape.build_flow_alert({"2026-11-09": -180.0}, "2026-11-09")
    ok(neg["title"] == "净流出", "负数标题应为「净流出」，实际 %s" % neg["title"])
    ok(neg["content"].startswith("当日: -180.0亿"), "负数正文错：%s" % neg["content"])

    # 无数据 / 日期不存在 → 不触发
    ok(scrape.build_flow_alert({}, "2026-11-09") is None, "空数据不应触发")
    ok(scrape.build_flow_alert(flows, "2026-11-10") is None, "日期不存在不应触发")
    ok(scrape.build_flow_alert({"2026-11-09": None}, "2026-11-09") is None,
       "当日净流入为 NULL 不应触发")


def test_push_conf():
    """scripts/push.py 能否导入、conf.py 的令牌结构是否正确"""
    p = HERE / "scripts"
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
    try:
        import push
    except Exception as ex:  # noqa: BLE001
        raise AssertionError("scripts/push.py 导入失败（缺 requests？）：%s" % ex)

    ok(push.ding_key_list, "conf.py 的 ding_key_list 为空，通知发不出去")
    ok(push.etf_list, "conf.py 的 etf_list 为空")

    entry = push.ding_key_list[0]
    keys = entry.get("ding_keys") or []
    ok(keys and "&&" in keys[0], "ding_keys 应为 'token&&secret' 格式")
    ok("etf" in (entry.get("ups") or []),
       "ding_key_list[0].ups 里没有 'etf'，push_dingding_sign_by_up 会跳过该群")
    ok(push.etf_list[0].get("mid") == "etf",
       "etf_list[0].mid 应为 'etf'（与 ups 对应）")


# ---------------------------------------------------------------- 4. 数据库（--db）
def test_db():
    conf = config.db_conf()
    db = dbmod.Database(conf)
    db.connect()
    try:
        print("      已连接：%s" % db.info())
        c = {k: int(v) for k, v in _counts(db).items()}
        ok(c["etf"] > 0, "etf 表为空，需先 import_json.py")
        ok(c["etf_daily"] > 0, "etf_daily 表为空，需先 import_json.py")
        print("      行数：etf_daily=%d，futures_daily=%d，benchmark_daily=%d"
              % (c["etf_daily"], c["futures_daily"], c["benchmark_daily"]))

        dates = _trade_dates(db)
        ok(dates == sorted(dates), "交易日不是升序")
        ok(all(len(d) == 10 and d[4] == "-" for d in dates[-3:]),
           "交易日格式不是 YYYY-MM-DD：%s" % dates[-1])
        latest = dates[-1]
        print("      最新交易日：%s（共 %d 个）" % (latest, len(dates)))

        # 最新日份额覆盖率：份额缺失会导致净流入无法计算
        row = db.query_one(
            "SELECT COUNT(*) AS c, SUM(CASE WHEN shares_yi IS NOT NULL THEN 1 ELSE 0 END) AS n "
            "FROM etf_daily WHERE trade_date = ?", (latest,))
        total, filled = int(row["c"]), int(float(row["n"] or 0))
        ok(filled == total, "%s 有 %d/%d 只 ETF 缺份额" % (latest, total - filled, total))

        # 数据新鲜度：只提示不失败（周末/长假正常）
        import datetime
        today = datetime.date.today()
        last_day = datetime.date.fromisoformat(latest)
        lag = (today - last_day).days
        if lag > 4:
            warn("最新交易日距今 %d 天，确认抓取任务是否正常" % lag)

        upd = db.scalar("SELECT meta_value FROM meta WHERE meta_key = ?", ("data_updated",))
        ok(bool(upd), "meta.data_updated 为空，抓取可能从未成功提交")
        print("      数据更新时间：%s" % upd)
    finally:
        db.close()


def _counts(db):
    import store
    return store.counts(db)


def _trade_dates(db):
    import store
    return store.get_trade_dates(db)


# ---------------------------------------------------------------- 入口

def test_scheduler():
    BJ = timezone(timedelta(hours=8))
    D = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=BJ)

    # 单点调度：每天 08:00（含周末）。不再有 23:00 那次——
    # 23:00 抓到的深市份额是未定稿中间值（2026-11-13：5 只全部不是终值，差 9 亿）
    ok(scheduler.next_run(D("2026-11-09 07:00")) == D("2026-11-09 08:00"),
       "周一 07:00 下次执行应为当天 08:00")
    ok(scheduler.next_run(D("2026-11-09 08:05")) == D("2026-11-10 08:00"),
       "过 8 点后应为次日 08:00（不能当天再跑一次）")
    ok(scheduler.next_run(D("2026-11-13 22:00")) == D("2026-11-14 08:00"),
       "周五 22:00 不应触发当晚抓取，应等周六 08:00 抓周五定稿数据")
    ok(scheduler.next_run(D("2026-11-14 10:00")) == D("2026-11-15 08:00"),
       "周六 10:00 → 周日 08:00")
    ok(scheduler.next_run(D("2026-11-15 07:00")) == D("2026-11-15 08:00"),
       "周日 07:00 → 当天 08:00")
    ok(scheduler.next_run(D("2026-11-15 09:00")) == D("2026-11-16 08:00"),
       "周日 09:00 → 周一 08:00")

    # 补跑判定：过了当天 8 点且当天没跑过 → 补（周末同样要补，否则周五数据要等周一）
    ok(scheduler.need_catchup(D("2026-11-14 09:00")) is True,
       "周六 09:00 且无当日标记应补跑（周五数据靠这一次）")
    scheduler.MARK_FILE.write_text("2026-11-14", encoding="utf-8")
    try:
        ok(scheduler.need_catchup(D("2026-11-14 09:00")) is False,
           "已有当日标记不应补跑")
        ok(scheduler.need_catchup(D("2026-11-14 07:59")) is False,
           "8 点前不补跑（等定时点）")
        ok(scheduler.need_catchup(D("2026-11-14 23:59")) is False,
           "当天跑过之后，晚些再启动不应重复跑")
    finally:
        scheduler.MARK_FILE.unlink(missing_ok=True)

    # 回归：绝不能注册 SIGCHLD（Linux 上编号 17），否则子进程退出会把调度器带走
    sigs = scheduler.stop_signals()
    ok(2 in sigs, "必须监听 SIGINT(2)")
    ok(15 in sigs, "必须监听 SIGTERM(15)")
    if sys.platform != "win32":
        ok(17 not in sigs, "Linux 上不得监听 17（SIGCHLD），否则跑完任务即退出")

    # 启动诊断：容器每天被外部重启时，能否看出「最近一次 08:00 没跑成」
    try:
        scheduler.MARK_FILE.write_text("2026-11-13", encoding="utf-8")
        ok(scheduler.missing_last_run(D("2026-11-14 06:26")) is False,
           "14 日 06:26 启动：最近一次应为 13 日 08:00，已有记录 → 不应报缺失")
        scheduler.MARK_FILE.write_text("2026-11-12", encoding="utf-8")
        ok(scheduler.missing_last_run(D("2026-11-14 06:26")) is True,
           "13 日 08:00 无记录时应报缺失")
        scheduler.MARK_FILE.write_text("2026-11-13", encoding="utf-8")
        ok(scheduler.missing_last_run(D("2026-11-14 09:00")) is True,
           "14 日 09:00 启动且今天还没跑 → 应报缺失并触发补跑")
        scheduler.MARK_FILE.unlink(missing_ok=True)
        ok(scheduler.missing_last_run(D("2026-11-14 06:26")) is True,
           "标记为空（新容器/被重建）时应提示，属正常提示")
    finally:
        scheduler.MARK_FILE.unlink(missing_ok=True)



def main():
    args = sys.argv[1:]
    do_net = "--net" in args or "--all" in args
    do_db = "--db" in args or "--all" in args
    if "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    print("=" * 62)
    print("etf-scrape 自检　Python %s" % sys.version.split()[0])
    print("目录：%s" % HERE)
    print("模式：离线%s%s" % (" + 联网" if do_net else "", " + 数据库" if do_db else ""))
    print("=" * 62)

    section("配置与建表脚本")
    case("配置文件可读", test_config_sources)
    case("数据库配置完整", test_db_conf)
    case("建表脚本可拆分", test_schema_files)

    section("数据源解析（内置样本，不联网）")
    case("腾讯 日K线 + 成交均价（主源）", test_kline_parse)
    case("腾讯不可用 → 东财候补（降级链路）", test_kline_fallback)
    case("两个行情源都不可用 → 抛异常", test_kline_both_down)
    case("网络请求重试（防单次抖动丢整天）", test_http_retry)
    case("基准指数收盘", test_index_parse)
    case("上交所 份额（万份→亿份）", test_sse_parse)
    case("深交所 份额（千分位）", test_szse_parse)
    case("中金所 持仓排名（按合约合并）", test_cffex_parse)
    case("官方份额覆盖 + 净流入公式", test_official_shares_flow)

    section("钉钉通知（离线）")
    case("阈值 ±100 亿 + 通知文案", test_alert_build)
    case("push.py 与 conf.py 令牌结构", test_push_conf)
    case("常驻调度器：每天 08:00 单点 / 周末照跑 / 补跑", test_scheduler)

    if do_net:
        section("真实数据源（联网）")
        case("三个数据源可达且可解析", test_net)

    if do_db:
        section("数据库连接与数据完整性")
        case("连接 + 行数 + 最新日份额覆盖", test_db)

    print("\n" + "=" * 62)
    print("通过 %d 项，失败 %d 项，警告 %d 项"
          % (len(PASS), len(FAIL), len(WARN)))
    if FAIL:
        for name, ex in FAIL:
            print("  ✗ %s：%s" % (name, ex))
        print("结果：失败")
        return 1
    print("结果：全部通过" + ("（有警告，见上）" if WARN else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
