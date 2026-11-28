import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./styles.css";
import "../../../shared/ui/floating-field.css";

export const metadata: Metadata = {
  title: "PigEnglish 开发者控制舱",
  description: "PigEnglish 用户管理、后台任务与 Agent 运行观测",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
