export interface EtfInfo {
  code: string;
  name: string;
  full: string;
  exch: "SH" | "SZ";
  index: string;
  gjd_note?: string;
}

/** 单只 ETF 的日度序列（与 dates 一一对齐；null 表示无数据） */
export interface EtfSeries {
  shares: (number | null)[]; // 最新份额（亿份）
  flow: (number | null)[]; // 当日估算净流入（亿元）
  close: (number | null)[]; // 收盘价 / 最新价
}

export interface Holder {
  name: string;
  etf_count: number;
  shares_yi: number;
  value_yi: number;
  avg_pct: number | null;
}

export interface Baseline {
  asof: string;
  total_value_yi: number;
  note: string;
  source: string;
  holders: Holder[];
}

/** 期货合约明细行：[合约, 多头持仓, 多头增减, 空头持仓, 空头增减] */
export type FutContract = [string, number, number, number, number];

export interface Futures {
  member: string;
  products: string[]; // ["IH","IF","IC","IM"]
  names: Record<string, string>;
  dates?: string[];
  series: Record<string, { long: (number | null)[]; short: (number | null)[]; net_short: (number | null)[] }>;
  latest?: { date: string; contracts: Record<string, FutContract[]> };
}

/** 基准指数日线（与 dates 对齐，用于和资金流对比） */
export interface Benchmark {
  code: string;
  name: string;
  dates: string[];
  close: (number | null)[];
}

export interface EtfData {
  sample: boolean;
  updated: string;
  baseline: Baseline;
  etfs: EtfInfo[];
  dates: string[];
  series: Record<string, EtfSeries>;
  futures?: Futures;
  benchmark?: Benchmark;
}
