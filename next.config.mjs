import path from "node:path";
import { fileURLToPath } from "node:url";

// 兼容 Node < 20.11（无 import.meta.dirname）：用 fileURLToPath 求出项目根目录
const ROOT = path.dirname(fileURLToPath(import.meta.url));

// 部署在 nginx 子路径 /etf 下（location ^~/etf 且 proxy_pass 不带斜杠，前缀不剥离）
// 本地想在根路径调试：NEXT_BASE_PATH= npm run dev
const BASE_PATH = process.env.NEXT_BASE_PATH ?? "/etf";

/** @type {import('next').NextConfig} */
const nextConfig = {
  basePath: BASE_PATH,
  // 传给客户端代码（客户端拿不到非 NEXT_PUBLIC_ 变量），供 fetch 手写绝对路径时加前缀
  env: { NEXT_PUBLIC_BASE_PATH: BASE_PATH },
  // 独立产物：构建后 .next/standalone 自带精简 node_modules，服务器无需 npm install
  output: "standalone",
  // 构建目录可用 NEXT_DIST_DIR 覆盖（本机 .next 可能被中断构建锁死时换目录绕开）
  distDir: process.env.NEXT_DIST_DIR || ".next",
  // 明确工作区根目录：不定死的话 Next 可能猜到上级目录，导致 standalone 产物嵌套
  outputFileTracingRoot: ROOT,
  // 数据库驱动包含原生依赖，交给 Node 直接 require，不参与打包
  serverExternalPackages: ["pg", "mysql2"],
};

export default nextConfig;
