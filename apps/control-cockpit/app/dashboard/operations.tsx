import { revokeSessions } from "../actions";
import { Badge, ConfirmAction, DataTable, Empty, Pagination, Subnav, Timestamp } from "./components";
import { formatCount, href, jobLabels } from "./format";
import type { Invocation, InvocationKind, Job, JobKind, Page, User } from "./types";

export function UsersView({ page, notice, revoked }: { page: Page<User>; notice?: string; revoked?: string }) {
  const revokedCount = typeof revoked === "string" && /^\d+$/.test(revoked) ? Number(revoked) : null;

  return (
    <section className="control-panel" aria-labelledby="control-users-title">
      <div className="control-panel-heading">
        <h2 id="control-users-title">账户列表</h2>
        <span className="control-panel-note">{formatCount(page.total)} 个账户</span>
      </div>
      {notice === "revoke-error" ? <p className="control-notice" role="alert" data-tone="failure">撤销会话失败，请刷新后重试。</p> : null}
      {revokedCount !== null ? <p className="control-notice" role="status" data-tone="success">已撤销 {formatCount(revokedCount)} 个会话。</p> : null}
      {page.items.length > 0 ? (
        <DataTable label="账户列表" headings={["账户", "类型", "创建时间（UTC）", "有效会话", "操作"]}>
          {page.items.map((user) => (
            <tr key={user.learner_id}>
              <th scope="row" className="control-identity">
                <span>{user.nickname || "未命名账户"}</span>
                <code>{user.learner_id}</code>
              </th>
              <td><Badge status={user.account_type} /></td>
              <td><Timestamp value={user.created_at} /></td>
              <td className="control-number">{formatCount(user.active_sessions)}</td>
              <td>{user.active_sessions > 0 ? (
                <ConfirmAction
                  key={`${user.learner_id}:${user.active_sessions}`}
                  label="撤销会话"
                  description="该账户在所有设备上都需要重新登录。"
                  submitLabel="确认撤销"
                  action={revokeSessions}
                  fields={{ learner_id: user.learner_id, offset: page.offset }}
                  danger
                />
              ) : <span aria-label="无有效会话">—</span>}</td>
            </tr>
          ))}
        </DataTable>
      ) : <Empty>此页暂无账户。</Empty>}
      <Pagination page={page} query={{ view: "users" }} />
    </section>
  );
}

export function JobsView({ page, kind }: { page: Page<Job>; kind?: JobKind }) {
  const kinds = Object.keys(jobLabels) as JobKind[];
  const filters = [
    { label: "全部", href: href({ view: "jobs" }), current: !kind },
    ...kinds.map((key) => ({ label: jobLabels[key], href: href({ view: "jobs", kind: key }), current: kind === key })),
  ];

  return (
    <>
      <Subnav label="按任务类型筛选" items={filters} />
      <section className="control-panel" aria-labelledby="control-jobs-title">
        <div className="control-panel-heading">
          <h2 id="control-jobs-title">{kind ? jobLabels[kind] : "全部后台任务"}</h2>
        </div>
        {page.items.length > 0 ? (
          <DataTable label="后台任务列表" headings={["任务", "状态", "尝试次数", "创建时间（UTC）", "完成时间（UTC）"]}>
            {page.items.map((job) => (
              <tr key={`${job.kind}:${job.job_id}`}>
                <th scope="row" className="control-identity"><span>{jobLabels[job.kind]}</span><code>{job.job_id}</code></th>
                <td><Badge status={job.status} /></td>
                <td className="control-number">{formatCount(job.attempt_count)}</td>
                <td><Timestamp value={job.created_at} /></td>
                <td><Timestamp value={job.completed_at} /></td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty>此页暂无后台任务。</Empty>}
        <Pagination page={page} query={kind ? { view: "jobs", kind } : { view: "jobs" }} />
      </section>
    </>
  );
}

const auditLabels = { model: "模型调用", tool: "工具调用", audit: "审计事件" } as const;
const auditHeadings: Record<InvocationKind, string[]> = {
  model: ["调用", "计量方式", "模型", "Tokens", "费用（USD）", "时间（UTC）"],
  tool: ["工具", "工作流", "时间（UTC）"],
  audit: ["事件", "结果或原因", "操作者类型", "对象", "时间（UTC）"],
};
const auditActions = new Map([
  ["enable_tool", "启用工具"],
  ["disable_tool", "停用工具"],
  ["revoke_learner_sessions", "撤销学习账户会话"],
  ["revoke_sessions", "撤销学习账户会话"],
]);

export function InvocationsView({ page, kind }: { page: Page<Invocation>; kind: InvocationKind }) {
  const kinds = Object.keys(auditLabels) as InvocationKind[];
  return (
    <>
      <Subnav label="调用与审计类别" items={kinds.map((key) => ({ label: auditLabels[key], href: href({ view: "invocations", kind: key }), current: kind === key }))} />
      <section className="control-panel" aria-labelledby="control-invocations-title">
        <div className="control-panel-heading">
          <h2 id="control-invocations-title">{auditLabels[kind]}</h2>
        </div>
        {page.items.length > 0 ? (
          <DataTable label={auditLabels[kind]} headings={auditHeadings[kind]}>
            {page.items.map((entry) => (
              <tr key={entry.id}>
                <th scope="row" className="control-identity"><span>{auditActions.get(entry.name) ?? entry.name}</span><code>{entry.id}</code></th>
                {kind !== "tool" ? <td>{entry.status ? <Badge status={entry.status} /> : "—"}</td> : null}
                {kind === "model" ? (
                  <>
                    <td><span>{entry.model ?? "—"}</span>{entry.provider ? <small className="control-cell-note">{entry.provider}</small> : null}</td>
                    <td className="control-number">{entry.total_tokens === null ? "—" : formatCount(entry.total_tokens)}</td>
                    <td className="control-number">{entry.cost_usd ?? "—"}</td>
                  </>
                ) : kind === "tool" ? <td><code>{entry.workflow_run_id ?? "—"}</code></td> : (
                  <>
                    <td>{entry.actor_type === "local_operator" ? "控制舱操作者" : entry.actor_type ?? "—"}</td>
                    <td><code>{entry.target_id ?? entry.workflow_run_id ?? "—"}</code></td>
                  </>
                )}
                <td><Timestamp value={entry.created_at} /></td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty>此页暂无记录。</Empty>}
        <Pagination page={page} query={{ view: "invocations", kind }} />
      </section>
    </>
  );
}
