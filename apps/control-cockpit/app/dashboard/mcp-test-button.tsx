"use client";

import { useFormStatus } from "react-dom";

export function McpTestButton() {
  const { pending } = useFormStatus();
  return (
    <button type="submit" className="control-button" disabled={pending}>
      {pending ? "正在测试…" : "测试连接"}
    </button>
  );
}
