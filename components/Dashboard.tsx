"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import type { EtfData } from "@/lib/types";

/* ---------- 常量与工具（口径与原站保持一致） ---------- */
const RED = "#d9544f";
const GREEN = "#2fa36b";
const BLUE = "#2f6fdd";

/** 部署子路径（nginx 在 /etf 下反代）；Next 的 basePath 不会自动加到 fetch 上 */
const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH || "";

/** 数字格式化：d 为小数位，sign 为是否显示正号 */
const fmt = (v: number | null | undefined, d = 1, sign = false) =>
  v == null || isNaN(v)
    ? "—"
    : (sign && v > 0 ? "+" : "") +
      v.toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });

/** 涨红跌绿（中国市场惯例） */
const posCls = (v: number | null | undefined) => (v == null ? "" : v > 0 ? "pos" : v < 0 ? "neg" : "");
const sum = (a: (number | null | undefined)[]) => a.reduce<number>((s, x) => s + (x || 0), 0);

/** 单只 ETF 计算后的表格行 */
interface Row {
  code: string;
  name: string;
  full: string;
  index: string;
  note: string;
  shares: number | null;
  dShares: number | null;
  flow1: number | null;
  flow5: number;
  flow20: number;
  close: number | null;
}

/** 从序列中取 from 及之前第一个非空值 */
function lastNonNull(a: (number | null)[], from: number): { v: number; i: number } | null {
  for (let i = from; i >= 0; i--) if (a[i] != null) return { v: a[i] as number, i };
  return null;
}

export default function Dashboard() {
  const [data, setData] = useState<EtfData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selCode, setSelCode] = useState<string>("");
  const [sortK, setSortK] = useState<keyof Row>("flow1");
  const [asc, setAsc] = useState(false);

  const chartTotalRef = useRef<HTMLDivElement>(null);
  const chartOneRef = useRef<HTMLDivElement>(null);
  const chartFutRef = useRef<HTMLDivElement>(null);

  /* ---------- 拉取数据 ---------- */
  useEffect(() => {
    fetch(BASE_PATH + "/api/data?t=" + Date.now())
      .then((r) => {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then((d: EtfData) => {
        setData(d);
        if (d.etfs.length) setSelCode(d.etfs[0].code);
      })
      .catch((e) => setError("数据加载失败（" + e.message + "）。请确认 data/data.json 存在。"));
  }, []);

  /* ---------- 汇总计算（与原站同口径） ---------- */
  const calc = useMemo(() => {
    if (!data) return null;
    const dates = data.dates;
    const L = dates.length;
    const codes = data.etfs.map((e) => e.code);

    // 监控组合合计的单日净流入与累计
    const totalFlow = dates.map((_, i) => sum(codes.map((c) => data.series[c].flow[i])));
    const cumFlow: number[] = [];
    totalFlow.reduce((s, v, i) => ((cumFlow[i] = +(s + v).toFixed(1)), s + v), 0);

    // 每只 ETF 最新指标
    const rows: Row[] = data.etfs.map((e) => {
      const s = data.series[e.code];
      const ls = lastNonNull(s.shares, L - 1);
      const ps = ls ? lastNonNull(s.shares, ls.i - 1) : null;
      const lc = lastNonNull(s.close, L - 1);
      return {
        code: e.code,
        name: e.name,
        full: e.full,
        index: e.index,
        note: e.gjd_note || "",
        shares: ls ? ls.v : null,
        dShares: ls && ps ? +(ls.v - ps.v).toFixed(2) : null,
        flow1: s.flow[L - 1] ?? null,
        flow5: +sum(s.flow.slice(-5)).toFixed(1),
        flow20: +sum(s.flow.slice(-20)).toFixed(1),
        close: lc ? lc.v : null,
      };
    });

    // 概览卡片（前 4 张）
    const scale = sum(rows.map((r) => (r.shares != null && r.close != null ? r.shares * r.close : 0)));
    const cards = [
      { k: "当日估算净流入", v: fmt(totalFlow[L - 1], 1, true) + " 亿元", d: dates[L - 1], raw: totalFlow[L - 1] },
      { k: "近5日累计", v: fmt(sum(totalFlow.slice(-5)), 1, true) + " 亿元", d: "估算净申赎", raw: sum(totalFlow.slice(-5)) },
      { k: "近20日累计", v: fmt(sum(totalFlow.slice(-20)), 1, true) + " 亿元", d: "估算净申赎", raw: sum(totalFlow.slice(-20)) },
      { k: "监控组合规模", v: fmt(scale, 0) + " 亿元", d: fmt(sum(rows.map((r) => r.shares || 0)), 0) + " 亿份", raw: 0 },
    ];

    return { dates, L, totalFlow, cumFlow, rows, cards, scale };
  }, [data]);

  /* ---------- 图 1：组合合计净申赎（叠加沪深300指数） ---------- */
  useEffect(() => {
    if (!calc || !chartTotalRef.current) return;
    const bench = data?.benchmark;
    const hasBench = !!(bench && bench.close && bench.close.length);
    const ch = echarts.init(chartTotalRef.current);

    const yAxis: any[] = [
      { type: "value", name: "亿元", splitLine: { lineStyle: { color: "#eef1f6" } } },
      { type: "value", name: "累计", splitLine: { show: false } },
    ];
    if (hasBench) {
      // 第三条轴放指数点位，右移避免与“累计”轴重叠
      yAxis.push({
        type: "value",
        name: "沪深300",
        position: "right",
        offset: 54,
        scale: true,
        nameTextStyle: { padding: [0, 0, 0, 0] },
        axisLine: { show: true, lineStyle: { color: "#c9d1dc" } },
        axisLabel: { color: "#7a869a", fontSize: 10, formatter: (v: number) => v.toFixed(0) },
        splitLine: { show: false },
      });
    }

    const series: any[] = [
      {
        name: "单日净流入",
        type: "bar",
        data: calc.totalFlow.map((v) => ({ value: v, itemStyle: { color: v >= 0 ? RED : GREEN } })),
        tooltip: { valueFormatter: (v: any) => fmt(v, 1, true) + " 亿元" },
      },
      {
        name: "累计净流入",
        type: "line",
        yAxisIndex: 1,
        data: calc.cumFlow,
        symbol: "none",
        lineStyle: { color: BLUE, width: 2 },
        tooltip: { valueFormatter: (v: any) => fmt(v, 1, true) + " 亿元" },
      },
    ];
    if (hasBench) {
      series.push({
        name: "沪深300指数",
        type: "line",
        yAxisIndex: 2,
        data: bench!.close,
        symbol: "none",
        connectNulls: true,
        z: 6,
        lineStyle: { color: "#8a94a6", width: 1.6 },
        itemStyle: { color: "#8a94a6" },
        tooltip: { valueFormatter: (v: any) => (v == null ? "—" : Number(v).toFixed(2) + " 点") },
      });
    }

    ch.setOption({
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
      },
      legend: {
        data: hasBench ? ["单日净流入", "累计净流入", "沪深300指数"] : ["单日净流入", "累计净流入"],
        top: 0,
      },
      grid: { left: 10, right: hasBench ? 66 : 10, top: 30, bottom: 50, containLabel: true },
      xAxis: { type: "category", data: calc.dates, axisLabel: { fontSize: 11 } },
      yAxis,
      dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
      series,
    });
    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      ch.dispose();
    };
  }, [calc, data]);

  /* ---------- 图 2：单只 ETF 明细 ---------- */
  useEffect(() => {
    if (!data || !calc || !selCode || !chartOneRef.current) return;
    const s = data.series[selCode];
    if (!s) return;
    const ch = echarts.init(chartOneRef.current);
    ch.setOption(
      {
        tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
        legend: { data: ["份额(亿份)", "净流入(亿元)"], top: 0 },
        grid: { left: 10, right: 10, top: 30, bottom: 50, containLabel: true },
        xAxis: { type: "category", data: calc.dates, axisLabel: { fontSize: 11 } },
        yAxis: [
          { type: "value", name: "亿份", scale: true, splitLine: { lineStyle: { color: "#eef1f6" } } },
          { type: "value", name: "亿元", splitLine: { show: false } },
        ],
        dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
        series: [
          {
            name: "份额(亿份)",
            type: "line",
            data: s.shares,
            symbol: "none",
            connectNulls: true,
            lineStyle: { color: BLUE, width: 2 },
            areaStyle: { color: "rgba(47,111,221,.08)" },
          },
          {
            name: "净流入(亿元)",
            type: "bar",
            yAxisIndex: 1,
            data: s.flow.map((v) => ({ value: v, itemStyle: { color: (v || 0) >= 0 ? RED : GREEN } })),
          },
        ],
      },
      true
    );
    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      ch.dispose();
    };
  }, [data, calc, selCode]);

  /* ---------- 图 3：中信席位股指期货净空头走势 ---------- */
  useEffect(() => {
    const F = data?.futures;
    if (!F?.latest || !chartFutRef.current) return;
    const fdates = F.dates && F.dates.length ? F.dates : data!.dates;
    const colors: Record<string, string> = { IH: "#8a63d2", IF: BLUE, IC: "#e2984c", IM: "#38a1a8" };
    const ch = echarts.init(chartFutRef.current);
    ch.setOption({
      tooltip: {
        trigger: "axis",
        valueFormatter: (v: any) => (v == null ? "—" : Math.round(v).toLocaleString() + " 手"),
      },
      legend: { data: F.products.map((p) => p + " " + (F.names[p] || "")), top: 0 },
      grid: { left: 10, right: 10, top: 30, bottom: 50, containLabel: true },
      xAxis: { type: "category", data: fdates, axisLabel: { fontSize: 11 } },
      yAxis: { type: "value", name: "净空头(手)", splitLine: { lineStyle: { color: "#eef1f6" } } },
      dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
      series: F.products.map((p) => ({
        name: p + " " + (F.names[p] || ""),
        type: "line",
        symbol: "none",
        connectNulls: true,
        lineStyle: { width: 2, color: colors[p] },
        itemStyle: { color: colors[p] },
        data: F.series[p].net_short,
      })),
    });
    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      ch.dispose();
    };
  }, [data]);

  /* ---------- 排序 ---------- */
  const sortedRows = useMemo(() => {
    if (!calc) return [];
    const rs = [...calc.rows].sort((a, b) => {
      let x = a[sortK], y = b[sortK];
      if (typeof x === "string" && typeof y === "string")
        return asc ? x.localeCompare(y) : y.localeCompare(x);
      x = x == null ? -Infinity : (x as number);
      y = y == null ? -Infinity : (y as number);
      return asc ? (x as number) - (y as number) : (y as number) - (x as number);
    });
    return rs;
  }, [calc, sortK, asc]);

  const onSort = (k: keyof Row) => {
    if (k === sortK) setAsc(!asc);
    else {
      setSortK(k);
      setAsc(false);
    }
  };

  /* ---------- 加载 / 错误态 ---------- */
  if (error)
    return (
      <div className="wrap">
        <h1>国家队ETF动向追踪（由于数据源问题，ETF动向于每日23:00更新）</h1>
        <div className="banner err">{error}</div>
      </div>
    );
  if (!data || !calc)
    return (
      <div className="wrap">
        <h1>国家队ETF动向追踪（由于数据源问题，ETF动向于每日23:00更新）</h1>
        <div className="sub">加载中…</div>
      </div>
    );

  const F = data.futures;
  const hasFut = !!(F && F.latest && F.latest.date);
  // 净空头"变动" = Σ空头增减 − Σ多头增减（当日相对上一交易日的变化），与原站口径一致
  const futNetChg = hasFut
    ? F!.products.reduce(
        (acc, p) => {
          const cs = F!.latest!.contracts[p] || [];
          acc[0] += sum(cs.map((c) => c[2]));
          acc[1] += sum(cs.map((c) => c[4]));
          return acc;
        },
        [0, 0]
      )
    : null;
  const futChg = futNetChg ? futNetChg[1] - futNetChg[0] : null;

  const thCell = (k: keyof Row, label: React.ReactNode, left = false) => (
    <th className={left ? "l" : ""} onClick={() => onSort(k)}>
      {label}
      {sortK === k ? (asc ? " ▲" : " ▼") : ""}
    </th>
  );

  return (
    <div className="wrap">
      <h1>国家队ETF动向追踪（由于数据源问题，ETF动向于每日23:00更新）</h1>
      <div className="sub">
        数据更新：{data.updated}　|　最新交易日：{calc.dates[calc.L - 1] || "—"}　|　监控{" "}
        {data.etfs.length} 只国家队重仓ETF
        {hasFut && F!.latest!.date !== calc.dates[calc.L - 1] ? `（期货已更新至 ${F!.latest!.date}）` : ""}
        {data.sample ? "　⚠ 当前展示为示例数据" : ""}
      </div>

      {/* ---- 概览卡片 ---- */}
      <div className="cards">
        {calc.cards.map((c) => (
          <div className="card" key={c.k}>
            <div className="k">{c.k}</div>
            <div className={"v " + posCls(c.raw)}>{c.v}</div>
            <div className="d">{c.d}</div>
          </div>
        ))}
        {hasFut && (
          <div className="card">
            <div className="k">{F!.member}净空头变动(手)</div>
            <div className={"v " + posCls(futChg)}>{fmt(futChg, 0, true)}</div>
            <div className="d">{F!.latest!.date} 四品种合计</div>
          </div>
        )}
      </div>

      {/* ---- 图 1：组合合计 ---- */}
      <div className="panel">
        <h2>
          每日估算净申赎（监控组合合计）
          <small>柱：单日净流入(亿元)　线：区间累计　灰线：沪深300指数（右轴）</small>
        </h2>
        <div className="chart" ref={chartTotalRef} />
      </div>

      {/* ---- 图 2：单只 ETF ---- */}
      <div className="panel">
        <h2>
          单只ETF明细
          <select value={selCode} onChange={(e) => setSelCode(e.target.value)}>
            {data.etfs.map((e) => (
              <option key={e.code} value={e.code}>
                {e.code} {e.full}
              </option>
            ))}
          </select>
          <small>线：份额(亿份)　柱：当日估算净流入(亿元)</small>
        </h2>
        <div className="chart" ref={chartOneRef} />
      </div>

      {/* ---- 最新快照表 ---- */}
      <div className="panel">
        <h2>
          最新快照<small>点击表头排序；净流入为全市场申赎估算</small>
        </h2>
        <div className="tbl">
          <table>
            <thead>
              <tr>
                {thCell("code", "代码", true)}
                {thCell("name", "名称", true)}
                {thCell("index", "跟踪指数", true)}
                {thCell("shares", <>最新份额<br />(亿份)</>)}
                {thCell("dShares", <>当日变动<br />(亿份)</>)}
                {thCell("flow1", <>当日净流入<br />(亿元)</>)}
                {thCell("flow5", <>近5日<br />(亿元)</>)}
                {thCell("flow20", <>近20日<br />(亿元)</>)}
                {thCell("close", "最新价")}
                {thCell("note", "国家队持仓备注", true)}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((r) => (
                <tr key={r.code}>
                  <td className="l">{r.code}</td>
                  <td className="l" title={r.full}>
                    {r.full}
                  </td>
                  <td className="l">{r.index}</td>
                  <td>{fmt(r.shares)}</td>
                  <td className={posCls(r.dShares)}>{fmt(r.dShares, 2, true)}</td>
                  <td className={posCls(r.flow1)}>{fmt(r.flow1, 1, true)}</td>
                  <td className={posCls(r.flow5)}>{fmt(r.flow5, 1, true)}</td>
                  <td className={posCls(r.flow20)}>{fmt(r.flow20, 1, true)}</td>
                  <td>{fmt(r.close, 3)}</td>
                  <td className="l" style={{ maxWidth: 260, whiteSpace: "normal", fontSize: 12, color: "var(--sub)" }}>
                    {r.note}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <td className="l" colSpan={3}>
                  合计
                </td>
                <td>{fmt(sum(calc.rows.map((r) => r.shares || 0)), 0)}</td>
                <td className={posCls(sum(calc.rows.map((r) => r.dShares || 0)))}>
                  {fmt(sum(calc.rows.map((r) => r.dShares || 0)), 1, true)}
                </td>
                <td className={posCls(calc.totalFlow[calc.L - 1])}>{fmt(calc.totalFlow[calc.L - 1], 1, true)}</td>
                <td className={posCls(sum(calc.totalFlow.slice(-5)))}>{fmt(sum(calc.totalFlow.slice(-5)), 1, true)}</td>
                <td className={posCls(sum(calc.totalFlow.slice(-20)))}>{fmt(sum(calc.totalFlow.slice(-20)), 1, true)}</td>
                <td></td>
                <td></td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

      {/* ---- 期货走势 ---- */}
      {hasFut && (
        <div className="panel">
          <h2>
            {F!.member}股指期货持仓走势
            <small>净空头 = 持卖单 − 持买单（手）；中金所前20会员排名口径</small>
          </h2>
          <div className="chart" ref={chartFutRef} />
        </div>
      )}

      {/* ---- 期货持仓明细 ---- */}
      {hasFut && (
        <div className="panel">
          <h2>
            股指期货最新持仓明细（按合约）
            <small>
              交易日 {F!.latest!.date}　·　会员：{F!.member}　·　多空为该会员全部客户合计
            </small>
          </h2>
          <div className="tbl">
            <table>
              <thead>
                <tr>
                  <th className="l">品种</th>
                  <th className="l">合约</th>
                  <th>多头持仓(手)</th>
                  <th>多头增减</th>
                  <th>空头持仓(手)</th>
                  <th>空头增减</th>
                  <th>净空头(手)</th>
                  <th>净空头变动</th>
                </tr>
              </thead>
              <tbody>
                {F!.products.map((p) => {
                  const cs = F!.latest!.contracts[p] || [];
                  if (!cs.length) return null;
                  const sub = [0, 0, 0, 0];
                  cs.forEach((c) => {
                    sub[0] += c[1];
                    sub[1] += c[2];
                    sub[2] += c[3];
                    sub[3] += c[4];
                  });
                  return (
                    <FragmentRows
                      key={p}
                      p={p}
                      pname={F!.names[p] || ""}
                      cs={cs}
                      sub={sub}
                    />
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ---- 官方持仓基准 ---- */}
      <div className="panel">
        <h2>
          国家队官方持仓基准 <small>{data.baseline.asof}　来源：{data.baseline.source}</small>
        </h2>
        <div className="tbl">
          <table>
            <thead>
              <tr>
                <th className="l">机构</th>
                <th>持有ETF数</th>
                <th>持仓份额(亿份)</th>
                <th>持仓市值(亿元)</th>
                <th>平均持仓占比</th>
              </tr>
            </thead>
            <tbody>
              {data.baseline.holders.map((h) => (
                <tr key={h.name}>
                  <td className="l">{h.name}</td>
                  <td>{h.etf_count}</td>
                  <td>{fmt(h.shares_yi, 0)}</td>
                  <td>{fmt(h.value_yi, 0)}</td>
                  <td>{h.avg_pct ? fmt(h.avg_pct, 1) + "%" : "—"}</td>
                </tr>
              ))}
              <tr>
                <td className="l">
                  <b>合计</b>
                </td>
                <td></td>
                <td></td>
                <td>
                  <b>{fmt(data.baseline.total_value_yi, 0)}</b>
                </td>
                <td></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="note" style={{ marginTop: 8 }}>
          {data.baseline.note} 国家队确切持仓每半年随基金定期报告披露一次。
        </p>
      </div>

      {/* ---- 方法论与免责声明 ---- */}
      <div className="panel">
        <details>
          <summary>方法论与免责声明</summary>
          <p className="note">
            <b>监控范围</b>：根据基金定期报告披露的持有人信息，选取中央汇金投资、中央汇金资管、国新投资、中国诚通等&ldquo;国家队&rdquo;机构重仓的16只宽基ETF。
            <br />
            <b>数据来源</b>：份额数据取自上交所、深交所官方每日披露；价格与成交数据取自东方财富行情接口；期货持仓取自中金所每日公布的各合约前20会员成交持仓排名。
            <br />
            <b>估算口径</b>：当日估算净流入 = 份额变动 × 当日成交均价。份额变动为<b>全市场申购赎回的合计结果</b>
            ，国家队是这些ETF的主要持有人（如华泰柏瑞沪深300ETF汇金系占比约83%），但单日变动不能全部归因于国家队，仅作动向参考。
            <br />
            <b>期货持仓</b>：提取中信期货席位在IH/IF/IC/IM各合约的多空持仓并按品种汇总。该席位常被市场视为机构（含国家队相关资金）股指套保动向的参考窗口；数据为该会员
            <b>全部客户合计</b>，净空头上升通常对应套保需求增加。合约到期换月时持仓在近远月间迁移属正常现象，建议看品种合计而非单一合约。
            <br />
            <b>官方持仓</b>：国家队确切持仓仅在基金半年报/年报中披露（每年3-4月、8-9月），见上方基准表。日度数据为高频代理指标。
            <br />
            <b>免责声明</b>：本页面数据仅供参考，可能存在误差或延迟，不构成任何投资建议。
          </p>
        </details>
      </div>

      <div className="foot">
        数据来源：上交所 / 深交所 / 中金所 / 东方财富　·　仅供参考，不构成投资建议
      </div>
    </div>
  );
}

/** 期货明细：每品种输出若干合约行 + 一行小计 */
function FragmentRows({
  p,
  pname,
  cs,
  sub,
}: {
  p: string;
  pname: string;
  cs: [string, number, number, number, number][];
  sub: number[];
}) {
  return (
    <>
      {cs.map((c) => (
        <tr key={c[0]}>
          <td className="l">{p}</td>
          <td className="l">{c[0]}</td>
          <td>{c[1].toLocaleString()}</td>
          <td className={posCls(c[2])}>{fmt(c[2], 0, true)}</td>
          <td>{c[3].toLocaleString()}</td>
          <td className={posCls(c[4])}>{fmt(c[4], 0, true)}</td>
          <td>{(c[3] - c[1]).toLocaleString()}</td>
          <td className={posCls(c[4] - c[2])}>{fmt(c[4] - c[2], 0, true)}</td>
        </tr>
      ))}
      <tr className="sumrow">
        <td className="l">
          {p} {pname}
        </td>
        <td className="l">小计</td>
        <td>{sub[0].toLocaleString()}</td>
        <td className={posCls(sub[1])}>{fmt(sub[1], 0, true)}</td>
        <td>{sub[2].toLocaleString()}</td>
        <td className={posCls(sub[3])}>{fmt(sub[3], 0, true)}</td>
        <td>{(sub[2] - sub[0]).toLocaleString()}</td>
        <td className={posCls(sub[3] - sub[1])}>{fmt(sub[3] - sub[1], 0, true)}</td>
      </tr>
    </>
  );
}
