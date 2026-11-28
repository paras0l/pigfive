import Link from "next/link";
import type { CSSProperties } from "react";
import { ArrowUpRightIcon } from "@phosphor-icons/react/dist/ssr/ArrowUpRight";
import { CpuIcon } from "@phosphor-icons/react/dist/ssr/Cpu";
import { MonitorIcon } from "@phosphor-icons/react/dist/ssr/Monitor";
import { StackIcon } from "@phosphor-icons/react/dist/ssr/Stack";
import { UsersIcon } from "@phosphor-icons/react/dist/ssr/Users";

import { DataTable, Empty, Snapshot } from "./components";
import { formatCount, formatPercent, href, jobLabels, statusLabel, statusTone } from "./format";
import type { JobKind, Overview } from "./types";

type Queue = { kind: JobKind; total: number; statuses: Overview["job_counts"] };

function jobScale(maximum: number) {
  const approximateStep = Math.max(1, maximum / 4);
  const magnitude = 10 ** Math.floor(Math.log10(approximateStep));
  const step = ([1, 2, 5, 10].find((factor) => factor * magnitude >= approximateStep) ?? 10) * magnitude;
  const intervals = Math.max(1, Math.ceil(maximum / step));
  return { maximum: intervals * step, ticks: Array.from({ length: intervals + 1 }, (_, i) => i * step) };
}

function TaskVolume({ queues }: { queues: Queue[] }) {
  const scale = jobScale(Math.max(...queues.map((queue) => queue.total)));
  return (
    <section className="control-panel">
      <div className="control-panel-heading">
        <h2>后台任务分布</h2>
        <span className="control-panel-note">单位 · 条</span>
      </div>
      {queues.some((queue) => queue.total > 0) ? (
        <div className="control-volume" style={{ "--tick-width": `${100 / (scale.ticks.length - 1)}%` } as CSSProperties}>
          <ul className="control-volume-rows">
            {queues.map(({ kind, total }) => (
              <li key={kind}>
                <Link prefetch={false} href={href({ view: "jobs", kind })}>{jobLabels[kind]}</Link>
                <span className="control-volume-track" aria-hidden="true">
                  <span style={{ inlineSize: `${100 * total / scale.maximum}%` }} />
                </span>
                <strong>{formatCount(total)}</strong>
              </li>
            ))}
          </ul>
          <div className="control-volume-axis" aria-hidden="true">
            {scale.ticks.map((tick) => <span key={tick}>{formatCount(tick)}</span>)}
          </div>
        </div>
      ) : <Empty>暂无后台任务记录。</Empty>}
    </section>
  );
}

function AccountMix({ users }: { users: Overview["users"] }) {
  const categories = [
    { label: "注册账户", value: users.registered, color: "var(--chart-blue)" },
    { label: "体验账户", value: users.experience, color: "var(--chart-teal)" },
    { label: "访客", value: users.guest, color: "var(--chart-slate)" },
  ];
  let end = 0;
  const stops = categories.map(({ value, color }) => {
    const start = end;
    end += users.total ? value / users.total * 100 : 0;
    return `${color} ${start}% ${end}%`;
  });
  return (
    <section className="control-panel">
      <div className="control-panel-heading">
        <h2>账户构成</h2>
        <Link prefetch={false} href={href({ view: "users" })}>查看用户 <ArrowUpRightIcon aria-hidden="true" /></Link>
      </div>
      <div className="control-mix">
        <div className="control-donut" aria-hidden="true" style={{ background: users.total ? `conic-gradient(${stops.join(", ")})` : undefined }}>
          <div><strong>{formatCount(users.total)}</strong><span>账户总数</span></div>
        </div>
        <dl className="control-mix-legend">
          {categories.map(({ label, value, color }) => (
            <div key={label}>
              <dt><i aria-hidden="true" className="control-dot" style={{ background: color }} />{label}</dt>
              <dd>{formatCount(value)}<small>{users.total ? formatPercent(value / users.total) : "—"}</small></dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

export function OverviewView({ data }: { data: Overview }) {
  const { users, model_usage_24h: usage } = data;
  const queues = (Object.keys(jobLabels) as JobKind[]).map((kind) => {
    const statuses = data.job_counts.filter((job) => job.kind === kind);
    return { kind, statuses, total: statuses.reduce((sum, row) => sum + row.count, 0) };
  }).sort((left, right) => right.total - left.total);
  const total = queues.reduce((sum, queue) => sum + queue.total, 0);
  const metrics = [
    { label: "学习账户", value: users.total, unit: "个", icon: UsersIcon, note: `其中注册账户 ${formatCount(users.registered)} 个` },
    { label: "有效会话", value: users.active_sessions, unit: "个", icon: MonitorIcon, note: "未过期且未撤销" },
    { label: "后台任务", value: total, unit: "条", icon: StackIcon, note: `其中个性化材料 ${formatCount(queues.find((queue) => queue.kind === "material")?.total ?? 0)} 条` },
    { label: "近 24 小时模型调用", value: usage.events, unit: "次", icon: CpuIcon, note: `用量 ${formatCount(usage.tokens)} tokens` },
  ];

  return (
    <>
      <Snapshot checkedAt={data.checked_at}><i className="control-status-dot" aria-hidden="true" />控制 API 已就绪</Snapshot>
      <dl className="control-kpis control-overview-kpis">
        {metrics.map(({ label, value, unit, icon: Icon, note }) => (
          <div key={label}>
            <dt>{label}<Icon size={19} aria-hidden="true" /></dt>
            <dd>{formatCount(value)}<span className="control-unit">{unit}</span></dd>
            <dd className="control-kpi-note">{note}</dd>
          </div>
        ))}
      </dl>
      <div className="control-overview-grid">
        <TaskVolume queues={queues} />
        <AccountMix users={users} />
      </div>
      <section className="control-panel control-queue-panel" aria-labelledby="control-queue-detail-title">
        <div className="control-panel-heading">
          <h2 id="control-queue-detail-title">任务状态明细</h2>
          <Link prefetch={false} href={href({ view: "jobs" })}>查看任务 <ArrowUpRightIcon aria-hidden="true" /></Link>
        </div>
        {total === 0 ? <Empty>暂无任务状态记录。</Empty> : (
          <DataTable label="任务状态明细" headings={["任务类型", "当前状态与数量", "任务数", "占全部任务"]} numericColumns={[2, 3]}>
            {queues.map(({ kind, total: count, statuses }) => (
              <tr key={kind}>
                <th scope="row"><Link prefetch={false} href={href({ view: "jobs", kind })}>{jobLabels[kind]}</Link></th>
                <td>{statuses.length ? (
                  <ul className="control-status-list">
                    {statuses.map((entry) => (
                      <li key={entry.status}><i className="control-dot" data-tone={statusTone(entry.status)} aria-hidden="true" />
                        {statusLabel(entry.status)} <b>{formatCount(entry.count)}</b>
                      </li>
                    ))}
                  </ul>
                ) : "—"}</td>
                <td className="control-number">{formatCount(count)}</td>
                <td className="control-number">{formatPercent(count / total)}</td>
              </tr>
            ))}
          </DataTable>
        )}
      </section>
    </>
  );
}
