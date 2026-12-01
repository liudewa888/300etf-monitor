import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "国家队ETF动向追踪",
  description:
    "监控 16 只国家队重仓宽基ETF的份额变动、估算净申赎与中信期货席位股指期货持仓动向",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
