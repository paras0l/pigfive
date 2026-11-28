import { ArrowsClockwiseIcon } from "@phosphor-icons/react/dist/ssr/ArrowsClockwise";

import type { SearchParams } from "./types";

export function RefreshButton({ searchParams }: { searchParams: SearchParams }) {
  return (
    <form action="/" method="get">
      {Object.entries(searchParams).map(([name, value]) => (
        (Array.isArray(value) ? value : [value]).map((entry, index) => entry !== undefined && (
          <input key={`${name}:${index}`} type="hidden" name={name} value={entry} />
        ))
      ))}
      <button type="submit" className="control-button control-refresh">
        <ArrowsClockwiseIcon aria-hidden="true" size={16} />刷新数据
      </button>
    </form>
  );
}
