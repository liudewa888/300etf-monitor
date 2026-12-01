/**
 * pack-scrape.mjs —— 打包抓取项目：scripts/etf-scrape → etf-scrape.tar.gz
 *
 * 用法：npm run pack:scrape
 * 产物：项目根目录 etf-scrape.tar.gz（固定文件名，每次覆盖）
 *
 * 采用显式白名单，避免把本地配置 / 缓存 / 日志带进服务器：
 *   文件：*.py、requirements.txt、run.sh、README-DEPLOY.md、.env、.env.example
 *   目录：db/（建表 SQL）
 *   附加：data/data.json（import_json.py 的历史种子数据）
 *   排除：.env.local、__pycache__、.venv、logs、scripts/（其中 push.py 依赖缺失的 conf.py，未接入）
 */
import { copyFileSync, existsSync, mkdirSync, readdirSync, renameSync, rmSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import * as tar from "tar";

const root = process.cwd();
const src = join(root, "scripts", "etf-scrape");
const stage = join(root, ".scrape-tmp", "pkg");
const tarball = join(root, "etf-scrape.tar.gz");

const FILES = [
  "main.py",
  "scheduler.py",
  "config.py",
  "db.py",
  "store.py",
  "sources.py",
  "init_db.py",
  "import_json.py",
  "test.py",
  "requirements.txt",
  "run.sh",
  "README-DEPLOY.md",
  ".env", // 服务器数据库配置（含密码，包不要外传）
  ".env.example",
  "conf.py", // 钉钉令牌（ding_key_list），通知功能需要
];
const DIRS = ["db", "scripts"]; // scripts/ 里是 push.py（钉钉发送）
const REQUIRED = ["main.py", "config.py", "db.py", "store.py", "sources.py", "run.sh", "requirements.txt"];

function step(msg) {
  console.log("\n▶ " + msg);
}

/** 逐文件覆盖复制：不用 rmSync，避免 Windows 上删除被占用文件失败 */
function copyTo(from, to) {
  mkdirSync(dirname(to), { recursive: true });
  copyFileSync(from, to);
}

function copyDir(from, to) {
  mkdirSync(to, { recursive: true });
  for (const e of readdirSync(from, { withFileTypes: true })) {
    if (e.name === "__pycache__" || e.name.endsWith(".pyc")) continue;
    const f = join(from, e.name);
    const t = join(to, e.name);
    if (e.isDirectory()) copyDir(f, t);
    else copyTo(f, t);
  }
}

if (!existsSync(join(src, "main.py"))) {
  console.error("✗ 找不到 scripts/etf-scrape/main.py，请在项目根目录执行");
  process.exit(1);
}

// 1) 组装暂存目录（白名单，逐文件覆盖）
step("组装暂存目录");
mkdirSync(stage, { recursive: true });

for (const f of FILES) {
  if (existsSync(join(src, f))) copyTo(join(src, f), join(stage, f));
}
for (const d of DIRS) {
  if (existsSync(join(src, d))) copyDir(join(src, d), join(stage, d));
}

// 2) 历史种子数据（import_json.py 需要；config.data_json() 会找 data/data.json）
const seed = join(root, "data", "data.json");
if (existsSync(seed)) {
  copyTo(seed, join(stage, "data", "data.json"));
  console.log("  已携带 data/data.json（历史种子数据）");
}

// 3) 配置确认
console.log(existsSync(join(stage, ".env"))
  ? "  已携带 .env（服务器数据库配置）"
  : "  ⚠ 没有 .env，服务器上需手动创建后 run.sh 才能连库");
console.log(existsSync(join(stage, "conf.py"))
  ? "  已携带 conf.py（钉钉令牌）"
  : "  ⚠ 没有 conf.py，净流入异动通知不会发送");

// 4) 关键文件校验
for (const f of REQUIRED) {
  if (!existsSync(join(stage, f))) {
    console.error("✗ 缺少关键文件：" + f);
    process.exit(1);
  }
}

// 5) 打包
step("生成 etf-scrape.tar.gz");
const tmpTarball = tarball + ".tmp";
await tar.c({ gzip: true, file: tmpTarball, cwd: stage }, ["."]);
rmSync(tarball, { force: true });
renameSync(tmpTarball, tarball);

// 清理暂存目录：失败不影响产物（目录名固定，下次运行会覆盖）
try {
  rmSync(join(root, ".scrape-tmp"), { recursive: true, force: true });
} catch {
  // 清不掉时至少把带密码的 .env 副本删掉
  try {
    rmSync(join(stage, ".env"), { force: true });
  } catch { /* 忽略 */ }
  console.log("  提示：暂存目录 .scrape-tmp/ 未能删除，可手动删除");
}

const mb = (statSync(tarball).size / 1024 / 1024).toFixed(2);
console.log("\n✓ 完成：" + tarball + "（" + mb + " MB）");
console.log("  部署见 scripts/etf-scrape/README-DEPLOY.md");
