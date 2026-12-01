import { readFile } from "fs/promises";
import path from "path";
import { NextResponse } from "next/server";
import { isDbEnabled } from "../../../lib/db";
import { loadEtfDataFromDb } from "../../../lib/repository";

// 每次请求都实时查库，保证抓取脚本写库后页面刷新即生效
export const dynamic = "force-dynamic";

const JSON_FILE = path.join(process.cwd(), "data", "data.json");

/** 兜底：读取 data/data.json（数据库未配置或查询失败时使用） */
async function fromJsonFile(): Promise<NextResponse> {
  const raw = await readFile(JSON_FILE, "utf-8");
  return new NextResponse(raw, {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Data-Source": "json",
    },
  });
}

export async function GET() {
  if (isDbEnabled()) {
    try {
      const data = await loadEtfDataFromDb();
      return NextResponse.json(data, {
        headers: { "Cache-Control": "no-store", "X-Data-Source": "db" },
      });
    } catch (e) {
      // 数据库异常不影响页面可用性：退回本地 JSON，并在服务端日志留下记录
      console.warn("[api/data] 数据库读取失败，回退 data/data.json：", e);
    }
  }

  try {
    return await fromJsonFile();
  } catch (e) {
    return NextResponse.json(
      { error: "数据读取失败（数据库未配置且 data/data.json 不存在）", detail: String(e) },
      { status: 500 }
    );
  }
}
