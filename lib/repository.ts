/**
 * lib/repository.ts —— 从数据库读取数据，组装成前端使用的 EtfData 结构
 * （结构与原 data/data.json 完全一致，前端组件无需改动）
 */

import { dbQuery } from "./db";
import type {
  Baseline,
  Benchmark,
  EtfData,
  EtfInfo,
  EtfSeries,
  FutContract,
  Futures,
  Holder,
} from "./types";

function toDateStr(v: unknown): string {
  if (v instanceof Date) {
    const y = v.getFullYear();
    const m = String(v.getMonth() + 1).padStart(2, "0");
    const d = String(v.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }
  return String(v ?? "").slice(0, 10);
}

function num(v: unknown): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export async function loadEtfDataFromDb(): Promise<EtfData> {
  const [etfRows, dateRows, dailyRows, idxRows, prodRows, futDateRows, metaRows, baseRows, holderRows] =
    await Promise.all([
      dbQuery(
        "SELECT code, name, full_name, exch, tracking_index, gjd_note FROM etf " +
          "WHERE is_active = 1 ORDER BY sort_order, code"
      ),
      dbQuery("SELECT DISTINCT trade_date FROM etf_daily ORDER BY trade_date"),
      dbQuery("SELECT code, trade_date, shares_yi, flow_yi, close_price FROM etf_daily"),
      dbQuery("SELECT code, name FROM benchmark_index ORDER BY code"),
      dbQuery("SELECT code, name FROM futures_product ORDER BY sort_order, code"),
      dbQuery("SELECT DISTINCT trade_date FROM futures_daily ORDER BY trade_date"),
      dbQuery("SELECT meta_key, meta_value FROM meta"),
      dbQuery("SELECT id, asof, total_value_yi, note, source FROM baseline ORDER BY id LIMIT 1"),
      dbQuery(
        "SELECT name, etf_count, shares_yi, value_yi, avg_pct FROM baseline_holder ORDER BY sort_order, id"
      ),
    ]);

  if (!etfRows.length || !dateRows.length) {
    throw new Error("数据库暂无 ETF 数据（etf / etf_daily 为空），请先执行 import_json.py");
  }

  const meta: Record<string, string> = {};
  for (const r of metaRows) meta[String(r.meta_key)] = r.meta_value == null ? "" : String(r.meta_value);

  // ---------- ETF 基础信息 ----------
  const etfs: EtfInfo[] = etfRows.map((r) => ({
    code: String(r.code),
    name: String(r.name ?? ""),
    full: String(r.full_name ?? ""),
    exch: (String(r.exch ?? "SH").toUpperCase() === "SZ" ? "SZ" : "SH") as "SH" | "SZ",
    index: String(r.tracking_index ?? ""),
    gjd_note: r.gjd_note ?? undefined,
  }));

  // ---------- 交易日与逐日数据 ----------
  const dates = dateRows.map((r) => toDateStr(r.trade_date));

  const byCode = new Map<string, Map<string, { shares: number | null; flow: number | null; close: number | null }>>();
  for (const r of dailyRows) {
    const code = String(r.code);
    const d = toDateStr(r.trade_date);
    if (!byCode.has(code)) byCode.set(code, new Map());
    byCode.get(code)!.set(d, {
      shares: num(r.shares_yi),
      flow: num(r.flow_yi),
      close: num(r.close_price),
    });
  }

  const series: Record<string, EtfSeries> = {};
  for (const e of etfs) {
    const m = byCode.get(e.code);
    series[e.code] = {
      shares: dates.map((d) => m?.get(d)?.shares ?? null),
      flow: dates.map((d) => m?.get(d)?.flow ?? null),
      close: dates.map((d) => m?.get(d)?.close ?? null),
    };
  }

  // ---------- 基准指数（与 dates 对齐） ----------
  let benchmark: Benchmark | undefined;
  if (idxRows.length) {
    const idx = idxRows[0];
    const idxCode = String(idx.code);
    const benchRows = await dbQuery(
      "SELECT trade_date, close_value FROM benchmark_daily WHERE index_code = ?",
      [idxCode]
    );
    const bMap = new Map<string, number | null>();
    for (const r of benchRows) bMap.set(toDateStr(r.trade_date), num(r.close_value));
    benchmark = {
      code: idxCode,
      name: String(idx.name ?? ""),
      dates,
      close: dates.map((d) => bMap.get(d) ?? null),
    };
  }

  // ---------- 股指期货 ----------
  let futures: Futures | undefined;
  if (prodRows.length && futDateRows.length) {
    const member = meta.futures_member || process.env.FUT_MEMBER || "中信期货";
    const products = prodRows.map((r) => String(r.code));
    const names: Record<string, string> = {};
    for (const r of prodRows) names[String(r.code)] = String(r.name ?? "");

    const futDates = futDateRows.map((r) => toDateStr(r.trade_date));
    const futRows = await dbQuery(
      "SELECT trade_date, product_code, long_pos, short_pos, net_short FROM futures_daily WHERE member = ?",
      [member]
    );
    const fMap = new Map<string, { long: number | null; short: number | null; net: number | null }>();
    for (const r of futRows) {
      fMap.set(`${r.product_code}|${toDateStr(r.trade_date)}`, {
        long: num(r.long_pos),
        short: num(r.short_pos),
        net: num(r.net_short),
      });
    }

    const futSeries: Futures["series"] = {};
    for (const p of products) {
      futSeries[p] = {
        long: futDates.map((d) => fMap.get(`${p}|${d}`)?.long ?? null),
        short: futDates.map((d) => fMap.get(`${p}|${d}`)?.short ?? null),
        net_short: futDates.map((d) => fMap.get(`${p}|${d}`)?.net ?? null),
      };
    }

    // 最新交易日的合约明细
    const latestDate = futDates[futDates.length - 1];
    const cRows = await dbQuery(
      "SELECT product_code, contract_code, long_pos, long_chg, short_pos, short_chg " +
        "FROM futures_contract WHERE trade_date = ? AND member = ? ORDER BY product_code, contract_code",
      [latestDate, member]
    );
    const contracts: Record<string, FutContract[]> = {};
    for (const p of products) contracts[p] = [];
    for (const r of cRows) {
      const p = String(r.product_code);
      if (!contracts[p]) contracts[p] = [];
      contracts[p].push([
        String(r.contract_code),
        Number(num(r.long_pos) ?? 0),
        Number(num(r.long_chg) ?? 0),
        Number(num(r.short_pos) ?? 0),
        Number(num(r.short_chg) ?? 0),
      ]);
    }

    futures = {
      member,
      products,
      names,
      dates: futDates,
      series: futSeries,
      latest: { date: latestDate, contracts },
    };
  }

  // ---------- 官方持仓基准 ----------
  const holders: Holder[] = holderRows.map((r) => ({
    name: String(r.name ?? ""),
    etf_count: Number(num(r.etf_count) ?? 0),
    shares_yi: Number(num(r.shares_yi) ?? 0),
    value_yi: Number(num(r.value_yi) ?? 0),
    avg_pct: num(r.avg_pct),
  }));

  const baseRow = baseRows[0];
  const baseline: Baseline = {
    asof: String(baseRow?.asof ?? ""),
    total_value_yi: Number(num(baseRow?.total_value_yi) ?? 0),
    note: String(baseRow?.note ?? ""),
    source: String(baseRow?.source ?? ""),
    holders,
  };

  return {
    sample: meta.sample === "1",
    updated: meta.data_updated || "",
    baseline,
    etfs,
    dates,
    series,
    futures,
    benchmark,
  };
}
