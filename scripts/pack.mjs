/**
 * pack.mjs —— 一键打包：构建 + 组装 standalone 产物 + 压成 etf-web.tar.gz
 *
 * 用法：npm run pack
 * 产物：项目根目录 etf-web.tar.gz（每次覆盖，不含日期、不含 .env.local）
 */
import { execFileSync } from "node:child_process";
import { cpSync, existsSync, rmSync, mkdirSync, renameSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import * as tar from "tar";

const root = process.cwd();
const dist = join(root, "dist");
const tarball = join(root, "etf-web.tar.gz");
const require = createRequire(import.meta.url);

function step(msg) {
  console.log("\n▶ " + msg);
}

/** 在目录里递归找文件（仅用于异常提示，正常产物不走到） */
function findFile(rootDir, name, depth = 0) {
  if (depth > 6) return null;
  const { readdirSync, statSync } = require("node:fs");
  for (const e of readdirSync(rootDir, { withFileTypes: true })) {
    const p = join(rootDir, e.name);
    if (e.isFile() && e.name === name) return p;
    if (e.isDirectory()) {
      const hit = findFile(p, name, depth + 1);
      if (hit) return hit;
    }
  }
  return null;
}

// 1) 构建：直接调用 next 的入口脚本，避免 npx / cmd 包装层挂住
//    NEXT_DIST_DIR 可指定构建目录（默认 .next；被锁死时可用 .next2 绕开）
const distDirName = process.env.NEXT_DIST_DIR || ".next";
const distRoot = join(root, distDirName);
step(`next build (distDir=${distDirName})`);
const nextBin = require.resolve("next/dist/bin/next");
// 构建子进程剥离 NODE_OPTIONS 注入的 require 钩子，
// 该钩子会拦截 Next 写 .next/trace 导致 EPERM
const buildEnv = { ...process.env, NEXT_DIST_DIR: distDirName };
delete buildEnv.NODE_OPTIONS;
execFileSync(process.execPath, [nextBin, "build"], {
  cwd: root,
  stdio: "inherit",
  env: buildEnv,
});

// 2) 组装产物目录
step("组装 dist/");
rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });
cpSync(join(distRoot, "standalone"), dist, { recursive: true });
cpSync(join(distRoot, "static"), join(dist, ".next", "static"), { recursive: true });

// 校验：standalone 必须是平铺结构（server.js 在顶层）
// 若 outputFileTracingRoot 未生效，产物会嵌套在项目相对路径下（如 dist/work/2026/xxx）
if (!existsSync(join(dist, "server.js"))) {
  const nested = findFile(dist, "server.js");
  console.error("✗ standalone 结构异常：dist/server.js 不存在" +
    (nested ? "，实际位置：" + nested : ""));
  console.error("  多半是 outputFileTracingRoot 未生效（Node 版本过旧或目录推断错误），");
  console.error("  请确认 next.config.mjs 使用 fileURLToPath 计算根目录后重新构建。");
  process.exit(1);
}

// 3) 剔除 Windows 专用原生二进制（本项目不用 next/image，Linux 上无用且占 20MB）
const imgDir = join(dist, "node_modules", "@img");
if (existsSync(imgDir)) {
  rmSync(imgDir, { recursive: true, force: true });
  console.log("  已移除 node_modules/@img（Windows sharp 二进制）");
}

// 3.5) 兜底带上 data/（数据库不可用时 API 会回退读 data/data.json）
//      standalone 的 tracing 有时不收录运行时动态读取的文件，显式复制一份更稳
if (existsSync(join(root, "data"))) {
  cpSync(join(root, "data"), join(dist, "data"), { recursive: true });
  console.log("  已复制 data/（JSON 兜底数据）");
}

// 4) 配置文件策略（按约定：.env = 服务器配置，.env.local = 本地配置）
//    - .env 随包携带：服务器解压即可用，无需单独传配置
//    - .env.local 是本地开发配置，绝不进包
const localEnv = join(dist, ".env.local");
if (existsSync(localEnv)) {
  rmSync(localEnv, { force: true });
  console.log("  已移除 .env.local（本地配置不进包）");
}
const serverEnv = join(root, ".env");
if (existsSync(serverEnv)) {
  cpSync(serverEnv, join(dist, ".env"));
  console.log("  已携带 .env（服务器数据库配置）");
} else {
  console.log("  ⚠ 项目根目录没有 .env，部署后需手动放置服务器配置");
}

// 5) 打包（纯 Node 实现，绕开 Windows 上多个 tar 版本 + 中文路径的兼容坑）
//    先写临时文件再改名覆盖，避免目标文件被同步/杀软占用时直接失败
step("生成 etf-web.tar.gz");
const tmpTarball = tarball + ".tmp";
await tar.c({ gzip: true, file: tmpTarball, cwd: dist }, ["."]);
rmSync(tarball, { force: true });
renameSync(tmpTarball, tarball);

console.log("\n✓ 完成：" + tarball);
console.log("  basePath = " + (process.env.NEXT_BASE_PATH ?? "/etf") +
  "（nginx 反代 /etf 时访问地址为 http://域名/etf）");
