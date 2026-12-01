/**
 * lib/db.ts —— 数据库连接池，同时支持 PostgreSQL / MySQL
 *
 * 约定：业务 SQL 统一使用 ? 作为占位符，PostgreSQL 会自动转换为 $1、$2 …
 * 配置来源：项目根目录 .env.local（见 .env.example）
 */

export type Row = Record<string, any>;

export interface DbConfig {
  client: "postgres" | "mysql";
  host: string;
  port: number;
  database: string;
  user: string;
  password: string;
  schema: string;
  ssl: boolean;
}

const DEFAULT_PORTS: Record<string, number> = { postgres: 5432, mysql: 3306 };

/** 读取数据库配置；关键字段缺失时返回 null（表示未配置） */
export function getDbConfig(): DbConfig | null {
  const host = (process.env.DB_HOST || "").trim();
  const database = (process.env.DB_NAME || "").trim();
  if (!host || !database) return null;

  const raw = (process.env.DB_CLIENT || "postgres").toLowerCase();
  const client: "postgres" | "mysql" = raw === "mysql" ? "mysql" : "postgres";
  const port = Number((process.env.DB_PORT || "").trim() || DEFAULT_PORTS[client]);

  return {
    client,
    host,
    port: Number.isFinite(port) ? port : DEFAULT_PORTS[client],
    database,
    user: (process.env.DB_USER || "").trim(),
    password: process.env.DB_PASSWORD || "",
    schema: (process.env.DB_SCHEMA || "public").trim() || "public",
    ssl: /^(1|true|yes|on)$/i.test((process.env.DB_SSL || "").trim()),
  };
}

/** 是否走数据库（DATA_SOURCE=json 时强制回退文件） */
export function isDbEnabled(): boolean {
  const src = (process.env.DATA_SOURCE || "db").toLowerCase();
  return src !== "json" && getDbConfig() !== null;
}

interface Adapter {
  query<T = Row>(sql: string, params?: unknown[]): Promise<T[]>;
}

/** ? → $1, $2 …（PostgreSQL 专用） */
function toPgSql(sql: string): string {
  let i = 0;
  return sql.replace(/\?/g, () => `$${++i}`);
}

async function createAdapter(cfg: DbConfig): Promise<Adapter> {
  if (cfg.client === "mysql") {
    const mod: any = await import("mysql2/promise");
    const mysql = mod.default ?? mod;
    const pool = mysql.createPool({
      host: cfg.host,
      port: cfg.port,
      user: cfg.user,
      password: cfg.password,
      database: cfg.database,
      waitForConnections: true,
      connectionLimit: 5,
      connectTimeout: 10000,
      charset: "utf8mb4",
      dateStrings: true, // DATE 直接返回 'YYYY-MM-DD'，避免时区偏移
      decimalNumbers: true, // DECIMAL 返回 number 而不是字符串
      ...(cfg.ssl ? { ssl: { rejectUnauthorized: false } } : {}),
    });
    return {
      async query<T = Row>(sql: string, params: unknown[] = []) {
        const [rows] = await pool.query(sql, params);
        return rows as T[];
      },
    };
  }

  const mod: any = await import("pg");
  const pg = mod.default ?? mod;
  const { Pool, types } = pg;
  if (types?.setTypeParser) {
    types.setTypeParser(1700, (v: string) => (v == null ? null : Number(v))); // NUMERIC → number
    types.setTypeParser(1082, (v: string) => v); // DATE → 'YYYY-MM-DD'
  }
  const pool = new Pool({
    host: cfg.host,
    port: cfg.port,
    database: cfg.database,
    user: cfg.user,
    password: cfg.password,
    max: 5,
    idleTimeoutMillis: 30000,
    connectionTimeoutMillis: 10000,
    ...(cfg.ssl ? { ssl: { rejectUnauthorized: false } } : {}),
    options: cfg.schema ? `-c search_path=${cfg.schema}` : undefined,
  });
  return {
    async query<T = Row>(sql: string, params: unknown[] = []) {
      const res = await pool.query(toPgSql(sql), params);
      return res.rows as T[];
    },
  };
}

// dev 模式热更新会重复执行模块，挂到 globalThis 上复用连接池
const cache = globalThis as unknown as { __etfDb?: Promise<Adapter> };

function getAdapter(): Promise<Adapter> {
  const cfg = getDbConfig();
  if (!cfg) return Promise.reject(new Error("数据库未配置（.env.local 缺少 DB_HOST / DB_NAME）"));
  if (!cache.__etfDb) {
    cache.__etfDb = createAdapter(cfg).catch((e) => {
      cache.__etfDb = undefined;
      throw e;
    });
  }
  return cache.__etfDb;
}

export async function dbQuery<T = Row>(sql: string, params: unknown[] = []): Promise<T[]> {
  const adapter = await getAdapter();
  return adapter.query<T>(sql, params);
}

/** 用于日志输出，不含密码 */
export function describeDb(): string {
  const cfg = getDbConfig();
  if (!cfg) return "未配置";
  return `${cfg.client}://${cfg.user || "-"}@${cfg.host}:${cfg.port}/${cfg.database}`;
}
