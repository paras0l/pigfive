import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowSquareOutIcon } from "@phosphor-icons/react/dist/ssr/ArrowSquareOut";
import { ClockIcon } from "@phosphor-icons/react/dist/ssr/Clock";

import { formatCount, formatTimestamp, href, statusLabel, statusTone } from "./format";
import type { LangfuseLinks, Page } from "./types";

export function Badge({ status, children }: { status: string; children?: ReactNode }) {
  return (
    <span className="control-badge" data-tone={statusTone(status)}>
      {children ?? statusLabel(status)}
    </span>
  );
}

export function Timestamp({ value, withSeconds }: { value: string | null; withSeconds?: boolean }) {
  return value ? <time dateTime={value} title={value}>{formatTimestamp(value, withSeconds)}</time> : <span aria-label="暂无">—</span>;
}

export function LangfuseLink({ links }: { links: LangfuseLinks }) {
  const url = links.langfuse_traces_url ?? links.langfuse_dashboard_url;
  if (!url) return null;

  return (
    <a className="control-external-link" href={url} target="_blank" rel="noopener noreferrer">
      {links.langfuse_traces_url ? "查看 Langfuse 轨迹" : "打开 Langfuse"}
      <ArrowSquareOutIcon size={15} aria-hidden="true" />
      <span className="control-visually-hidden">（在新标签页打开）</span>
    </a>
  );
}

export function Snapshot({ checkedAt, children }: { checkedAt: string; children: ReactNode }) {
  return (
    <div className="control-snapshot">
      <span>{children}</span>
      <span><ClockIcon size={15} aria-hidden="true" />更新于 <Timestamp value={checkedAt} /> UTC</span>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="control-empty">{children}</p>;
}

export function DataTable({ label, headings, numericColumns = [], children }: {
  label: string;
  headings: string[];
  numericColumns?: number[];
  children: ReactNode;
}) {
  return (
    <div className="control-table-scroll" role="region" aria-label={label} tabIndex={0}>
      <table className="control-table">
        <caption className="control-visually-hidden">{label}</caption>
        <thead>
          <tr>{headings.map((heading, index) => (
            <th key={heading} scope="col" className={numericColumns.includes(index) ? "control-number" : undefined}>{heading}</th>
          ))}</tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Subnav({ label, items }: {
  label: string;
  items: { label: string; href: string; current: boolean }[];
}) {
  return (
    <nav aria-label={label} className="control-subnav">
      {items.map((item) => (
        <Link key={item.href} href={item.href} prefetch={false} aria-current={item.current ? "page" : undefined}>
          {item.label}
        </Link>
      ))}
    </nav>
  );
}

export function Pagination({ page, query }: {
  page: Page<unknown>;
  query: Record<string, string>;
}) {
  const { items, limit, offset, total } = page;
  if (total === 0 && offset === 0) return null;

  const hasPrevious = offset > 0;
  const hasNext = offset + limit < total;
  const previousOffset = Math.min(Math.max(0, offset - limit), Math.floor(Math.max(0, total - 1) / limit) * limit);
  return (
    <nav className="control-pagination" aria-label="列表分页">
      <span>{items.length ? `${formatCount(offset + 1)}–${formatCount(offset + items.length)} / ` : "共 "}{formatCount(total)} 条</span>
      {hasPrevious || hasNext ? (
        <div className="control-pagination-links">
          {hasPrevious ? <Link className="control-button" prefetch={false} href={href({ ...query, offset: previousOffset })}>上一页</Link> : <span className="control-button" aria-disabled="true">上一页</span>}
          {hasNext ? <Link className="control-button" prefetch={false} href={href({ ...query, offset: offset + limit })}>下一页</Link> : <span className="control-button" aria-disabled="true">下一页</span>}
        </div>
      ) : null}
    </nav>
  );
}

export function ConfirmAction({ label, description, submitLabel, action, fields, danger = false }: {
  label: string;
  description: string;
  submitLabel: string;
  action: (formData: FormData) => Promise<void>;
  fields: Record<string, string | number>;
  danger?: boolean;
}) {
  return (
    <details className="control-confirm">
      <summary>{label}</summary>
      <form action={action} className="control-confirm-form">
        {Object.entries(fields).map(([name, value]) => <input key={name} type="hidden" name={name} value={value} />)}
        <p>{description}</p>
        <button type="submit" className="control-button" data-danger={danger ? "true" : undefined}>
          {submitLabel}
        </button>
      </form>
    </details>
  );
}

export function CodeList({ items }: { items: readonly string[] }) {
  if (items.length === 0) return <span aria-label="暂无">—</span>;
  return (
    <ul className="control-code-list">
      {items.map((item) => <li key={item}><code>{item}</code></li>)}
    </ul>
  );
}
