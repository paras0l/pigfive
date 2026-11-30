import Link from "next/link";
import { MagnifyingGlassIcon } from "@phosphor-icons/react/dist/ssr/MagnifyingGlass";

import { revokeSessions } from "../actions";
import { Badge, ConfirmAction, DataTable, Empty, Pagination, Subnav, Timestamp } from "./components";
import { formatCount, href, jobLabels, statusLabel, userAccountTypes, userSearchMaxLength, userSessionLabels, type UserFilters } from "./format";
import type { InvocationKind, InvocationPage, Job, JobKind, Page, User } from "./types";

export function UsersView({ page, filters, notice, revoked }: {
  page: Page<User>; filters: UserFilters; notice?: string; revoked?: string;
}) {
  const revokedCount = typeof revoked === "string" && /^\d+$/.test(revoked) ? Number(revoked) : null;
  const filtered = Boolean(filters.q || filters.account_type || filters.session_status);
  const listQuery = { view: "users", ...filters };

  return (
    <section className="control-panel" aria-labelledby="control-users-title">
      <div className="control-panel-heading">
        <h2 id="control-users-title">账户列表</h2>
        <span className="control-panel-note">{filtered ? "匹配 " : "共 "}{formatCount(page.total)} 个账户</span>
      </div>
      {notice === "revoke-error" ? <p className="control-notice" role="alert" data-tone="failure">撤销会话失败，请刷新后重试。</p> : null}
      {notice === "usage-user-invalid" ? <p className="control-notice" role="alert" data-tone="failure">请输入有效的账户 ID。</p> : null}
      {revokedCount !== null ? <p className="control-notice" role="status" data-tone="success">已撤销 {formatCount(revokedCount)} 个会话。</p> : null}
      <search aria-label="账户搜索与筛选">
        <form className="control-user-filters control-inline-form" action="/" method="get">
          <input type="hidden" name="view" value="users" />
          <div className="control-user-keyword pigfive-floating-field">
            <label className="floating-label" htmlFor="control-user-query">昵称、注册邮箱或账户 ID</label>
            <input id="control-user-query" name="q" type="search" defaultValue={filters.q ?? ""}
              placeholder="输入全部或部分内容" maxLength={userSearchMaxLength} autoCapitalize="none"
              autoCorrect="off" autoComplete="off" spellCheck={false} enterKeyHint="search" />
          </div>
          <div>
            <label htmlFor="control-user-type">账户类型</label>
            <select id="control-user-type" name="account_type" defaultValue={filters.account_type ?? ""}>
              <option value="">全部类型</option>
              {userAccountTypes.map((type) => <option key={type} value={type}>{statusLabel(type)}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="control-user-session">会话状态</label>
            <select id="control-user-session" name="session_status" defaultValue={filters.session_status ?? ""}>
              <option value="">全部状态</option>
              {Object.entries(userSessionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <button className="control-button control-search-submit" type="submit"><MagnifyingGlassIcon size={16} aria-hidden="true" />查询账户</button>
          {filtered ? <Link className="control-clear-filters" href={href({ view: "users" })} prefetch={false}>清除筛选</Link> : null}
        </form>
      </search>
      {page.items.length > 0 ? (
        <DataTable label="账户列表" headings={["账户", "类型", "创建时间（UTC）", "有效会话", "操作"]} numericColumns={[3]}>
          {page.items.map((user) => (
            <tr key={user.learner_id}>
              <th scope="row" className="control-identity">
                <span>{user.nickname || "未命名账户"}</span>
                <code>{user.learner_id}</code>
              </th>
              <td><Badge status={user.account_type} /></td>
              <td><Timestamp value={user.created_at} /></td>
              <td className="control-number">{formatCount(user.active_sessions)}</td>
              <td>
                <div className="control-user-actions">
                  <Link
                    className="control-button"
                    href={href({ ...listQuery, learner_id: user.learner_id, offset: page.offset })}
                    prefetch={false}
                  >词元用量</Link>
                  {user.active_sessions > 0 ? (
                    <ConfirmAction
                      key={`${user.learner_id}:${user.active_sessions}`}
                      label="撤销会话"
                      description="该账户在所有设备上都需要重新登录。"
                      submitLabel="确认撤销"
                      action={revokeSessions}
                      fields={{ ...filters, learner_id: user.learner_id, offset: page.offset }}
                      danger
                    />
                  ) : null}
                </div>
              </td>
            </tr>
          ))}
        </DataTable>
      ) : <Empty>{filtered && page.total === 0 ? "没有符合条件的账户，请调整关键词或筛选条件。" : "此页暂无账户。"}</Empty>}
      <Pagination page={page} query={listQuery} />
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
          <DataTable label="后台任务列表" headings={["任务", "状态", "尝试次数", "创建时间（UTC）", "完成时间（UTC）"]} numericColumns={[2]}>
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
  ["set_learner_token_limit", "调整用户词元额度"],
  ["clear_learner_token_limit", "恢复用户默认词元额度"],
  ["reset_learner_usage", "重置用户词元用量"],
  ["revoke_sessions", "撤销学习账户会话"],
]);

export function InvocationsView({ page, kind }: { page: InvocationPage; kind: InvocationKind }) {
  const kinds = Object.keys(auditLabels) as InvocationKind[];
  return (
    <>
      <Subnav label="调用与审计类别" items={kinds.map((key) => ({ label: auditLabels[key], href: href({ view: "invocations", kind: key }), current: kind === key }))} />
      <section className="control-panel" aria-labelledby="control-invocations-title">
        <div className="control-panel-heading">
          <h2 id="control-invocations-title">{auditLabels[kind]}</h2>
          {page.langfuse_traces_url ? <a href={page.langfuse_traces_url}>在 Langfuse 查看轨迹</a> : null}
        </div>
        {page.items.length > 0 ? (
          <DataTable label={auditLabels[kind]} headings={auditHeadings[kind]} numericColumns={kind === "model" ? [3, 4] : []}>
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
