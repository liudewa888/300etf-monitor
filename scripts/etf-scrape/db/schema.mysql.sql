-- ============================================================
--  国家队ETF动向追踪 —— MySQL 8 建表脚本
--  由 scripts/etf-scrape/init_db.py 自动执行
--  全部使用 IF NOT EXISTS，可重复运行，不会破坏已有数据
-- ============================================================

-- ---------- 元数据（键值对：数据更新时间、席位名等） ----------
CREATE TABLE IF NOT EXISTS meta (
  meta_key    VARCHAR(64) NOT NULL PRIMARY KEY,
  meta_value  TEXT,
  updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 监控的 ETF 基础信息 ----------
CREATE TABLE IF NOT EXISTS etf (
  code            VARCHAR(10)  NOT NULL PRIMARY KEY,
  name            VARCHAR(64)  NOT NULL,
  full_name       VARCHAR(128),
  exch            VARCHAR(2)   NOT NULL,
  tracking_index  VARCHAR(32),
  gjd_note        VARCHAR(255),
  sort_order      INT          DEFAULT 0,
  is_active       TINYINT      DEFAULT 1
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- ETF 日度数据：份额 / 净流入 / 收盘价 ----------
-- shares_yi  : 当日份额（亿份）
-- flow_yi    : 当日估算净流入（亿元） = (当日份额 - 前一交易日份额) × 成交均价
-- close_price: 收盘价（元）
CREATE TABLE IF NOT EXISTS etf_daily (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  code         VARCHAR(10) NOT NULL,
  trade_date   DATE        NOT NULL,
  shares_yi    DECIMAL(18,4),
  flow_yi      DECIMAL(18,4),
  close_price  DECIMAL(12,4),
  updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_etf_daily (code, trade_date),
  KEY idx_etf_daily_date (trade_date),
  CONSTRAINT fk_etf_daily_code FOREIGN KEY (code) REFERENCES etf(code) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 基准指数（沪深300 等） ----------
CREATE TABLE IF NOT EXISTS benchmark_index (
  code  VARCHAR(10) NOT NULL PRIMARY KEY,
  name  VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS benchmark_daily (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  index_code  VARCHAR(10) NOT NULL,
  trade_date  DATE        NOT NULL,
  close_value DECIMAL(12,4),
  UNIQUE KEY uq_benchmark_daily (index_code, trade_date),
  CONSTRAINT fk_benchmark_code FOREIGN KEY (index_code) REFERENCES benchmark_index(code) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 股指期货品种字典（IH/IF/IC/IM） ----------
CREATE TABLE IF NOT EXISTS futures_product (
  code        VARCHAR(4)  NOT NULL PRIMARY KEY,
  name        VARCHAR(32) NOT NULL,
  sort_order  INT         DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 期货：某会员在某品种上的每日多空持仓汇总 ----------
-- net_short = short_pos - long_pos（净空头）
CREATE TABLE IF NOT EXISTS futures_daily (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  trade_date    DATE        NOT NULL,
  product_code  VARCHAR(4)  NOT NULL,
  member        VARCHAR(64) NOT NULL,
  long_pos      INT,
  short_pos     INT,
  net_short     INT,
  UNIQUE KEY uq_futures_daily (trade_date, product_code, member),
  KEY idx_futures_daily_date (trade_date),
  CONSTRAINT fk_futures_daily_product FOREIGN KEY (product_code) REFERENCES futures_product(code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 期货：按合约拆分的持仓明细 ----------
CREATE TABLE IF NOT EXISTS futures_contract (
  id             BIGINT AUTO_INCREMENT PRIMARY KEY,
  trade_date     DATE        NOT NULL,
  product_code   VARCHAR(4)  NOT NULL,
  contract_code  VARCHAR(16) NOT NULL,
  member         VARCHAR(64) NOT NULL,
  long_pos       INT DEFAULT 0,
  long_chg       INT DEFAULT 0,
  short_pos      INT DEFAULT 0,
  short_chg      INT DEFAULT 0,
  UNIQUE KEY uq_futures_contract (trade_date, product_code, contract_code, member),
  KEY idx_futures_contract_date (trade_date),
  CONSTRAINT fk_futures_contract_product FOREIGN KEY (product_code) REFERENCES futures_product(code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------- 国家队官方持仓基准（年报/半年报口径，单条主记录） ----------
CREATE TABLE IF NOT EXISTS baseline (
  id              SMALLINT NOT NULL PRIMARY KEY,
  asof            VARCHAR(128),
  total_value_yi  DECIMAL(18,2),
  note            TEXT,
  source          VARCHAR(255),
  updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS baseline_holder (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  baseline_id  SMALLINT NOT NULL,
  name         VARCHAR(128) NOT NULL,
  etf_count    INT,
  shares_yi    DECIMAL(18,2),
  value_yi     DECIMAL(18,2),
  avg_pct      DECIMAL(8,2),
  sort_order   INT DEFAULT 0,
  CONSTRAINT fk_holder_baseline FOREIGN KEY (baseline_id) REFERENCES baseline(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
