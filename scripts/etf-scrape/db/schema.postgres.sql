-- ============================================================
--  国家队ETF动向追踪 —— PostgreSQL 建表脚本
--  由 scripts/etf-scrape/init_db.py 自动执行
--  全部使用 IF NOT EXISTS，可重复运行，不会破坏已有数据
-- ============================================================

-- ---------- 元数据（键值对：数据更新时间、席位名等） ----------
CREATE TABLE IF NOT EXISTS meta (
  meta_key    VARCHAR(64) PRIMARY KEY,
  meta_value  TEXT,
  updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ---------- 监控的 ETF 基础信息 ----------
CREATE TABLE IF NOT EXISTS etf (
  code            VARCHAR(10)  PRIMARY KEY,
  name            VARCHAR(64)  NOT NULL,
  full_name       VARCHAR(128),
  exch            VARCHAR(2)   NOT NULL,
  tracking_index  VARCHAR(32),
  gjd_note        VARCHAR(255),
  sort_order      INTEGER      DEFAULT 0,
  is_active       SMALLINT     DEFAULT 1
);

-- ---------- ETF 日度数据：份额 / 净流入 / 收盘价 ----------
-- shares_yi  : 当日份额（亿份）
-- flow_yi    : 当日估算净流入（亿元） = (当日份额 - 前一交易日份额) × 成交均价
-- close_price: 收盘价（元）
CREATE TABLE IF NOT EXISTS etf_daily (
  id           BIGSERIAL PRIMARY KEY,
  code         VARCHAR(10) NOT NULL REFERENCES etf(code) ON DELETE CASCADE,
  trade_date   DATE        NOT NULL,
  shares_yi    NUMERIC(18,4),
  flow_yi      NUMERIC(18,4),
  close_price  NUMERIC(12,4),
  updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT uq_etf_daily UNIQUE (code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_etf_daily_date ON etf_daily (trade_date);

-- ---------- 基准指数（沪深300 等） ----------
CREATE TABLE IF NOT EXISTS benchmark_index (
  code  VARCHAR(10) PRIMARY KEY,
  name  VARCHAR(64) NOT NULL
);

CREATE TABLE IF NOT EXISTS benchmark_daily (
  id          BIGSERIAL PRIMARY KEY,
  index_code  VARCHAR(10) NOT NULL REFERENCES benchmark_index(code) ON DELETE CASCADE,
  trade_date  DATE        NOT NULL,
  close_value NUMERIC(12,4),
  CONSTRAINT uq_benchmark_daily UNIQUE (index_code, trade_date)
);

-- ---------- 股指期货品种字典（IH/IF/IC/IM） ----------
CREATE TABLE IF NOT EXISTS futures_product (
  code        VARCHAR(4)  PRIMARY KEY,
  name        VARCHAR(32) NOT NULL,
  sort_order  INTEGER     DEFAULT 0
);

-- ---------- 期货：某会员在某品种上的每日多空持仓汇总 ----------
-- net_short = short_pos - long_pos（净空头）
CREATE TABLE IF NOT EXISTS futures_daily (
  id            BIGSERIAL PRIMARY KEY,
  trade_date    DATE        NOT NULL,
  product_code  VARCHAR(4)  NOT NULL REFERENCES futures_product(code),
  member        VARCHAR(64) NOT NULL,
  long_pos      INTEGER,
  short_pos     INTEGER,
  net_short     INTEGER,
  CONSTRAINT uq_futures_daily UNIQUE (trade_date, product_code, member)
);
CREATE INDEX IF NOT EXISTS idx_futures_daily_date ON futures_daily (trade_date);

-- ---------- 期货：按合约拆分的持仓明细 ----------
CREATE TABLE IF NOT EXISTS futures_contract (
  id             BIGSERIAL PRIMARY KEY,
  trade_date     DATE        NOT NULL,
  product_code   VARCHAR(4)  NOT NULL REFERENCES futures_product(code),
  contract_code  VARCHAR(16) NOT NULL,
  member         VARCHAR(64) NOT NULL,
  long_pos       INTEGER DEFAULT 0,
  long_chg       INTEGER DEFAULT 0,
  short_pos      INTEGER DEFAULT 0,
  short_chg      INTEGER DEFAULT 0,
  CONSTRAINT uq_futures_contract UNIQUE (trade_date, product_code, contract_code, member)
);
CREATE INDEX IF NOT EXISTS idx_futures_contract_date ON futures_contract (trade_date);

-- ---------- 国家队官方持仓基准（年报/半年报口径，单条主记录） ----------
CREATE TABLE IF NOT EXISTS baseline (
  id              SMALLINT PRIMARY KEY,
  asof            VARCHAR(128),
  total_value_yi  NUMERIC(18,2),
  note            TEXT,
  source          VARCHAR(255),
  updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS baseline_holder (
  id           BIGSERIAL PRIMARY KEY,
  baseline_id  SMALLINT NOT NULL REFERENCES baseline(id) ON DELETE CASCADE,
  name         VARCHAR(128) NOT NULL,
  etf_count    INTEGER,
  shares_yi    NUMERIC(18,2),
  value_yi     NUMERIC(18,2),
  avg_pct      NUMERIC(8,2),
  sort_order   INTEGER DEFAULT 0
);
