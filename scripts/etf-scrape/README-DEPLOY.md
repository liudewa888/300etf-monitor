# etf-scrape 服务器部署手册

抓取脚本可**整体独立部署**：不依赖 Next 项目，只要本目录 + 数据库 + Python 3.9+。
配置全部来自本目录的 **`.env`**（服务器上不要放 `.env.local`，它的优先级更高会盖掉 `.env`）。

---

## 0. 打包（本机执行）

```cmd
cd /d C:\Users\user\Desktop\常用\work\2026\main-stock-monitor
npm run pack:scrape
```

产物：项目根目录 `etf-scrape.tar.gz`（固定文件名，每次覆盖）。
包内包含代码、`db/*.sql`、`run.sh`、`.env`、`data/data.json`；**不含** `.env.local`、`__pycache__`、`logs`。

> `.env` 里有数据库密码，这个包不要外传。

---

## 1. 上传与解压

```bash
scp etf-scrape.tar.gz user@server:/tmp/
ssh user@server

sudo mkdir -p /opt/etf-scrape && sudo chown -R "$USER":"$USER" /opt/etf-scrape
tar -xzf /tmp/etf-scrape.tar.gz -C /opt/etf-scrape
cd /opt/etf-scrape
ls   # 应看到 main.py test.py config.py db.py store.py sources.py run.sh .env
```

---

## 2. 安装依赖（独立 venv，不污染系统 Python）

```bash
cd /opt/etf-scrape
python3 -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -r requirements.txt     # psycopg / PyMySQL
.venv/bin/python -V                            # 确认 ≥ 3.9
```

网络慢可加国内源：`.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`

`run.sh` 会自动优先使用 `.venv/bin/python`，无需额外配置。

---

## 3. 确认 `.env`

```bash
cat /opt/etf-scrape/.env
```

必填 6 项：`DB_CLIENT`（mysql / postgres）、`DB_HOST`、`DB_PORT`、`DB_NAME`、`DB_USER`、`DB_PASSWORD`。

- 若数据库就在本机：`DB_HOST=127.0.0.1`
- 服务器上**删掉 `.env.local`**（如果存在）：`rm -f .env.local`，否则它会覆盖 `.env`

配置读取顺序（后者覆盖前者）：`项目根/.env` → `项目根/.env.local` → `本目录/.env` → `本目录/.env.local` → 真实环境变量。
独立部署时只有「本目录/.env」生效；`main.py` 每次启动都会打印实际读到的文件，便于核对。

---

## 4. 首次验证（必须先做，否则定时任务会一直失败）

```bash
cd /opt/etf-scrape
bash run.sh --check
```

期望输出包含：

```
配置文件：/opt/etf-scrape/.env
已连接：mysql 10.0.16.17:3306/etf
表行数:
   etf                16
   etf_daily          2208
   ...
```

再跑一次真实抓取（不写库，验证网络可达）：

```bash
bash run.sh --dry-run
```

想更细地逐项体检，用 `test.py`（默认离线、不写库）：

```bash
.venv/bin/python test.py          # 配置 + SQL + 四个数据源解析 + 净流入公式（几秒，不联网）
.venv/bin/python test.py --net    # 加上真实数据源可达性
.venv/bin/python test.py --db     # 加上数据库连接与数据完整性
.venv/bin/python test.py --all    # 全部
```

输出示例：

```
【数据源解析（内置样本，不联网）】
  ✓ 腾讯 日K线 + 成交均价（主源）
  ✓ 腾讯不可用 → 东财候补（降级链路）
  ✓ 两个行情源都不可用 → 抛异常
  ✓ 上交所 份额（万份→亿份）
  ✓ 中金所 持仓排名（按合约合并）
【真实数据源（联网）】
      行情最新交易日：2026-11-06，收盘 4.124，均价 4.1243
      上交所 510300 份额：466.4029 亿份
      中金所 2026-11-06 中信期货 净空头：89100 手
通过 15 项，失败 0 项，警告 1 项
结果：全部通过
```

退出码 0 = 通过，1 = 有失败项，可直接用于巡检脚本。

三项都通过后再装定时任务。

---

## 5. 定时任务：每天 08:00（抓前一交易日数据）

> **用 Docker 常驻部署（第 12 节）时整节跳过**：容器里无参数的 `main.py` 自己就是调度器，
> 宿主机的 cron / systemd 一律不装，重复装会冲突。

### 宿主机 cron（非 Docker 部署才用）

```bash
crontab -e
```

粘贴（路径按实际部署目录改）：

```cron
CRON_TZ=Asia/Shanghai
0 8 * * * /bin/bash /opt/etf-scrape/run.sh >> /opt/etf-scrape/logs/cron.log 2>&1
```

- **不限定星期**：周五的数据要等周六 08:00 才抓得到（那时交易所才清算定稿）；
  非交易日跑是空转，`main.py` 只打印「✓ 已是最新，无需写入」，无副作用
- 为什么不在当晚 23:00 跑：深交所份额快照当晚是**未定稿的中间值**，23:00 抓到的是半成品
  （2026-11-13：5 只深市 ETF 全部不是终值，合计差 9 亿）。详见第 12 节
- 显式用 `/bin/bash` 调用，不依赖 `run.sh` 的执行权限
- 服务器时区必须是北京时间：

```bash
sudo timedatectl set-timezone Asia/Shanghai
timedatectl | grep "Time zone"
```

> 若 `timedatectl` 不可用，`export TZ` 已在 `run.sh` 里设为 `Asia/Shanghai`，但 cron 的触发时刻仍按系统时区计算，请务必确认系统时区。

---

## 6. 验证 cron 真的会跑（Docker 部署跳过，看第 12 节日志即可）

不等到明早 8 点，先改时间试一次：

```bash
crontab -e     # 临时改成 5 分钟后的时刻，例如 "*/5 * * * *"
# 等 5 分钟
tail -f /opt/etf-scrape/logs/$(date +%F).log
```

看到 `===== 开始抓取`、`✓ 执行成功` 后，把 crontab 改回 `0 8 * * *`。

排查 cron 没执行：

```bash
grep CRON /var/log/syslog | tail        # Debian/Ubuntu
grep CRON /var/log/cron | tail          # CentOS/RHEL
cat /opt/etf-scrape/logs/cron.log
```

---

## 7. 日志

| 文件 | 内容 |
|---|---|
| `logs/YYYY-MM-DD.log` | 每天一个，run.sh 与 main.py 的全部输出（保留 30 天自动清理） |
| `logs/cron.log` | cron 转发的外层输出 |

```bash
ls -lt logs | head
tail -50 logs/$(date +%F).log
```

正常一次成功的样子：

```
[2026-11-11 08:00:03] ===== 开始抓取：/opt/etf-scrape/.venv/bin/python main.py =====
配置文件：/opt/etf-scrape/.env
已连接：mysql 10.0.16.17:3306/etf
数据库现有 2209 个交易日，截至 2026-11-09
已获取 16 只 ETF 的日K线，最新交易日 2026-11-10
待补充交易日: 2026-11-10
  2026-11-10 写入 16 只 ETF
  期货 2026-11-10 四品种净空头合计 xxx 手
✓ 已写入数据库，最新交易日 2026-11-10
[2026-11-11 08:00:41] ✓ 执行成功（第 1 次）
```

> 注意「写入的交易日」是**前一日**（08:00 跑，写昨天），这是刻意的：
> 前一日的数据到次日早上才定稿。网站上看到的最新交易日永远是 T-1。

---

## 8. 钉钉通知：当日净流入异动

当日净流入 **≥ +100 亿 或 ≤ −100 亿** 时，抓取收尾阶段推一条钉钉：

```
ETF异动通知(2026.11.07) 净流入
当日: +136.6亿, 近5日: +1651.3亿,  近20日: +4329.9亿
[直达链接](https://liudewa.cc/etf)
```

- **令牌**：`conf.py` 的 `ding_key_list`，元素形如
  `{"mid": "ding_key_debug", "ding_keys": ["token&&secret"], "ups": ["etf"]}`
  `ups` 必须含 `etf`、`etf_list[0]["keys"]` 指向要发的群，否则 `push_dingding_sign_by_up` 会跳过。
- **阈值与链接**：`.env` 里的 `NOTIFY_FLOW_THRESHOLD=100`、`SITE_URL=...`，改完下次运行生效，不用动代码。
- **依赖**：`requests`（已在 `requirements.txt`）。
- 通知失败只打一行 ⚠，**绝不影响已写入的数据**；未配置令牌时静默跳过。

先离线校验文案与阈值（不发送、不联网）：

```bash
.venv/bin/python test.py          # 看「钉钉通知（离线）」两行是否 ✓
```

真发一条测试消息：

```bash
cd /opt/etf-scrape && .venv/bin/python - <<'PY'
import sys; sys.path.insert(0, "scripts")
import push
push.push_dingding_sign_by_up(None, {
    "label": "ETF异动通知(2026.11.07)",
    "title": "净流入",
    "content": "当日: +136.6亿, 近5日: +1651.3亿,  近20日: +4329.9亿",
    "link": "https://liudewa.cc/etf",
})
print("已调用（钉钉返回 errcode:0 即成功）")
PY
```

日常跑的时候，日志里会有一行说明是否触发：

```
  · 当日净流入 +36.6 亿，未达 ±100 亿通知阈值
  ⚑ 触发异动通知：净流入 当日: +136.6亿, 近5日: +1651.3亿,  近20日: +4329.9亿
```

---

## 9. 两个关键机制（别改坏）

### 为什么是次日 08:00，而不是当晚 23:00（2026-11-13 事故）

深交所 ETF 份额快照在**当晚是未定稿的中间值**，而且逐只错峰刷新。11-13 23:00 那一次：

| ETF | 23:00 拿到的 | 次日定稿 | 说明 |
|---|---|---|---|
| 159919 / 159977 | 前一日旧值 | 135.65 / 59.98 | 被判「未发布」→ 留空 |
| 159629 / 159845 / 159915 | 半成品 | 差 1.10 / 5.13 / 4.17 亿份 | 看着有效，其实不是终值 |

结果当晚算出 **-97.39 亿**，次日定稿 **-106.52 亿**，差 9 亿。改到次日 08:00 一次抓准，
顺带解决「周五缺口要拖到下周一」。**代价**：网站上的最新交易日永远是 T-1。

### 份额发布延迟 → 自动重试

正常 08:00 跑时交易所早已定稿；若输出「⚠ 全部 16 只 ETF 份额与上一交易日一致，判定为交易所
份额尚未发布」，说明交易所延迟发布或当天非交易日。`run.sh` 会**20 分钟后重试，最多 3 次**
（08:00 / 08:20 / 08:40 / 09:00 四次机会）。

四次都失败会打印 ⚠ 但退出码为 0（不算服务故障）。**份额不可回溯**，真缺了只能手工补：

```bash
cd /opt/etf-scrape
.venv/bin/python main.py --force      # 强制用当前份额写入
```

### 幂等自愈

同一天重复跑不会产生脏数据：已有交易日只做「最新日份额修正」（阈值 1e-3 亿份），
并带防回退保护（官方值恰好等于前一交易日时判定为未刷新，保留库内值）。

---

## 10. 常见问题

| 现象 | 原因与处理 |
|---|---|
| `✗ 数据库连接失败` | `.env` 的 host/port/账号错；或数据库白名单没放行这台服务器；MySQL 记得 `DB_CLIENT=mysql` |
| 日志中文变 `??` 或乱码 | 已通过 `PYTHONIOENCODING=utf-8` + `reconfigure(encoding="utf-8")` 修好；若仍异常，检查 `locale` |
| `已有实例在运行，本次退出` | 上一次还没跑完（或锁未释放）。正常现象；确认进程：`ps aux \| grep main.py`，卡死则 `pkill -f etf-scrape/main.py` |
| `bash: run.sh: /bin/bash^M: bad interpreter` | 上传时被转成 CRLF。`sed -i 's/\r$//' run.sh` |
| cron 没触发 | 看第 6 节的 syslog；确认 crontab 写在**目标用户**下（`crontab -l -u 用户名`） |
| 抓到的份额是昨天的 | 交易所还没更新，`run.sh` 会自动重试；手工补用 `--force` |
| 节假日也跑了 | 正常。法定节假日没有新交易日，脚本会输出「份额已是最新，无需写入」，不写脏数据 |
| 净流入超 100 亿但没收到钉钉 | ① `conf.py` 的 `ups` 是否含 `etf`、`etf_list[0]["keys"]` 是否指向该群；② 机器人是否被移出群 / token 重置；③ `requests` 没装（`pip install -r requirements.txt`）；④ 用第 8 节的测试脚本单独发一次看返回 |
| 钉钉返回 `310000` / `sign not match` | 加签密钥不对，或 `ding_keys` 没写成 `token&&secret` 两段 |

---

## 11. 升级代码

```bash
# 本机重新打包
npm run pack:scrape
scp etf-scrape.tar.gz user@server:/tmp/

# 服务器（.env 会被新包里的覆盖，改过服务器配置就先备份）
cd /opt/etf-scrape
cp .env /tmp/env.bak
tar -xzf /tmp/etf-scrape.tar.gz -C /opt/etf-scrape
# 如需保留服务器原有配置：cp /tmp/env.bak .env
.venv/bin/pip install -r requirements.txt   # 依赖有变化时
bash run.sh --check
```

`.venv/`、`logs/` 不在包里，升级不会被覆盖。

---

## 12. Docker 常驻模式（当前线上部署）

容器入口保持 `python ./main.py`：

| 启动方式 | 行为 |
|---|---|
| `python ./main.py`（无参数） | **常驻调度**：每天 08:00 抓前一交易日数据（含周末），其余时间睡眠 |
| `python /app/main.py --once` | 立即跑一次就退出（手工补数用） |
| `python /app/main.py --dry-run` | 抓取但不写库，跑完退出 |

### 每天被外部机制（cron / 监控）重启容器，是可以的

进程级「每日重启」本身是好事，但要满足三条：

1. **重启时间避开 08:00–09:10**。这段是抓取窗口（含 20 分钟一次的发布重试，最晚到 09:00）。
   06:00 左右重启最合适；或者干脆放到 10:00 之后。
2. **用 `docker restart` / `docker start`，不要 `docker rm -f` + `docker run`**。
   容器文件系统被重建会丢掉 `/app/.last_run`（补跑标记）和 `/app/logs/*.log`，除非把 `/app` 或 `/app/logs` 挂到宿主机卷。
3. **给足停机宽限期**：`docker run ... --stop-timeout 300`。默认只有 10 秒，重启恰逢抓取时会被 SIGKILL 打断。

### 被打断也不会写脏数据

写库是单事务：所有 `INSERT` 都在 `Writer` 里，只有最后的 `finish()` 才 `commit()`。
进程被杀 = 整个事务回滚，不会出现「半天新半天旧」。而且调度器启动时会自动补跑：
过了当天 08:00 而 `.last_run` 还是昨天 → 立即补一次，漏不掉。

### 启动日志会告诉你上次跑成没有

```
[2026-11-14 06:26:02] ==== etf-scrape 常驻调度器启动 ====
[2026-11-14 06:26:02] 执行计划：每天 08:00 抓取前一交易日数据（周末照跑，非交易日空转）
[2026-11-14 06:26:02] 下次执行：2026-11-14 08:00（北京时间）
[2026-11-14 08:00:03] 开始执行【每日抓取（前一日数据）】：bash /app/run.sh
[2026-11-14 08:00:38] 执行结束，退出码 0，耗时 35 秒
[2026-11-14 08:00:38] 本次【每日抓取（前一日数据）】已结束，调度器继续常驻；下次执行：2026-11-15 08:00（北京时间）
```

- 出现 `ℹ 未见 … 08:00 的抓取完成记录` 且当天是新部署/刚重建 → 正常，随后会立即补跑
- 平时每天都出现这句 → `.last_run` 没落盘（容器被重建且没挂卷），建议挂 `/app` 或忽略（不影响抓取，只影响补跑判断）

### 排错速查

```bash
docker logs --since 24h python_etf | grep -E "调度器|执行计划|开始执行|继续常驻|已退出|留空|未发布|修正"
docker exec python_etf grep -c "stop_signals" /app/scheduler.py    # ≥1 说明是新代码
docker exec python_etf cat /app/.last_run                          # 上一次正式抓取的日期
docker exec python_etf python /app/main.py --once                  # 手工补一次
```
