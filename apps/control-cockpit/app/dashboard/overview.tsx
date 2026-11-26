import Link from "next/link";

import { Empty, Timestamp } from "./components";
import { formatCount, href, jobLabels, statusLabel, statusTone } from "./format";
import type { JobKind, Overview } from "./types";

export function OverviewView({ data }: { data: Overview }) {
  const { users, model_usage_24h: usage, job_counts: jobs } = data;
  const jobTotal = jobs.reduce((sum, job) => sum + job.count, 0);
  const jobKinds = Object.keys(jobLabels) as JobKind[];
  const accountBreakdown = [
    { label: "注册账户", value: users.registered, tone: "running" },
    { label: "体验账户", value: users.experience, tone: "success" },
    { label: "访客", value: users.guest, tone: "pending" },
  ];

  return (
    <>
      <section className="control-overview-banner" aria-label="控制接口状态">
        <div>
          <p className="control-overview-status"><span /> 控制 API 已就绪</p>
          <p className="control-overview-update">数据更新时间 <Timestamp value={data.checked_at} /> UTC</p>
        </div>
      </section>
      <dl className="control-kpis">
        <div><dt>学习账户</dt><dd>{formatCount(users.total)}</dd></div>
        <div><dt>有效会话</dt><dd>{formatCount(users.active_sessions)}</dd></div>
        <div><dt>后台任务记录</dt><dd>{formatCount(jobTotal)}</dd></div>
        <div><dt>模型调用 · 近 24 小时</dt><dd>{formatCount(usage.events)}</dd><dd className="control-kpi-note">{formatCount(usage.tokens)} tokens</dd></div>
      </dl>

      <div className="control-overview-grid">
        <section className="control-panel" aria-labelledby="control-queues-title">
          <div className="control-panel-heading">
            <h2 id="control-queues-title">后台任务分布</h2>
            <Link href={href({ view: "jobs" })} prefetch={false}>查看任务 <span aria-hidden="true">→</span></Link>
          </div>
          {jobTotal === 0 ? <Empty>暂无后台任务记录。</Empty> : (
            <ul className="control-queue-list">
              {jobKinds.map((kind) => {
                const counts = jobs.filter((job) => job.kind === kind);
                const total = counts.reduce((sum, entry) => sum + entry.count, 0);
                return (
                  <li key={kind} className="control-queue">
                    <div className="control-queue-heading">
                      <Link href={href({ view: "jobs", kind })} prefetch={false}>{jobLabels[kind]}</Link>
                      <span>{formatCount(total)}</span>
                    </div>
                    <div className="control-bar" aria-hidden="true">
                      {counts.map((entry) => <span key={entry.status} data-tone={statusTone(entry.status)} style={{ flexGrow: entry.count }} />)}
                    </div>
                    {counts.length > 0 ? (
                      <ul className="control-queue-legend">
                        {counts.map((entry) => <li key={entry.status}><span className="control-dot" data-tone={statusTone(entry.status)} />{statusLabel(entry.status)} {formatCount(entry.count)}</li>)}
                      </ul>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="control-panel" aria-labelledby="control-accounts-title">
          <div className="control-panel-heading">
            <h2 id="control-accounts-title">账户构成</h2>
            <Link href={href({ view: "users" })} prefetch={false}>查看用户 <span aria-hidden="true">→</span></Link>
          </div>
          <div className="control-bar control-account-bar" aria-hidden="true">
            {accountBreakdown.filter((entry) => entry.value > 0).map((entry) => <span key={entry.label} data-tone={entry.tone} style={{ flexGrow: entry.value }} />)}
          </div>
          <dl className="control-account-breakdown">
            {accountBreakdown.map((entry) => (
              <div key={entry.label}>
                <dt><span className="control-dot" data-tone={entry.tone} />{entry.label}</dt>
                <dd>{formatCount(entry.value)}</dd>
              </div>
            ))}
          </dl>
        </section>
      </div>
    </>
  );
}
