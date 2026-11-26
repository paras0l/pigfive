"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";

export function RefreshButton() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  return (
    <button
      type="button"
      className="control-button"
      disabled={pending}
      onClick={() => startTransition(() => router.refresh())}
    >
      <span aria-hidden="true" className="control-refresh-icon">↻</span>
      {pending ? "正在刷新" : "刷新数据"}
    </button>
  );
}
