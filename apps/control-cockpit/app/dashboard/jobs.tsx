import Link from "next/link";
import { CaretRightIcon } from "@phosphor-icons/react/dist/ssr/CaretRight";

import { Badge, DataTable, Empty, Pagination, Subnav, Timestamp } from "./components";
import { formatCount, href, jobLabels, statusLabel } from "./format";
import type { Job, JobDetail, JobKind, Page } from "./types";

function jobsQuery(kind?: JobKind): Record<string, string> {
  return kind ? { view: "jobs", kind } : { view: "jobs" };
}

export function JobsView({ page, kind }: { page: Page<Job>; kind?: JobKind }) {
  const kinds = Object.keys(jobLabels) as JobKind[];
  const filters = [
    { label: "全部", href: href(jobsQuery()), current: !kind },
    ...kinds.map((key) => ({ label: jobLabels[key], href: href(jobsQuery(key)), current: kind === key })),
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
                <th scope="row" className="control-identity">
                  <span>{jobLabels[job.kind]}</span>
                  <code>{job.job_id}</code>
                  <Link className="control-job-link" prefetch={false}
                    href={href({ ...jobsQuery(kind), job_kind: job.kind, job_id: job.job_id, offset: page.offset })}
                    aria-label={`查看${jobLabels[job.kind]}任务详情 ${job.job_id}`}>
                    查看详情<CaretRightIcon size={13} aria-hidden="true" />
                  </Link>
                </th>
                <td><Badge status={job.status} /></td>
                <td className="control-number">{formatCount(job.attempt_count)}</td>
                <td><Timestamp value={job.created_at} /></td>
                <td><Timestamp value={job.completed_at} /></td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty>此页暂无后台任务。</Empty>}
        <Pagination page={page} query={jobsQuery(kind)} />
      </section>
    </>
  );
}

const eventLabels = new Map([
  ["article_imported", "已导入正文"],
  ["checkpoint_resume_started", "从检查点恢复"],
  ["delivery_attempt", "投递尝试"],
  ["generation_failed", "生成失败"],
  ["generation_requested", "已加入队列"],
  ["generation_retry_scheduled", "已安排重试"],
  ["generation_started", "生成任务已领取"],
  ["generation_step", "生成步骤"],
  ["lease_recovered", "租约过期后重新排队"],
  ["manual_retry_requested", "已发起手动重试"],
  ["semantic_review_approved", "质量复核已通过"],
  ["semantic_review_rejected", "质量复核未通过"],
  ["semantic_review_requested", "已发起质量复核"],
]);
const stageLabels = new Map([
  ["article", "阅读正文"],
  ["language", "语法标注"],
  ["prepare", "准备学习目标"],
  ["publish", "保存训练材料"],
  ["quality", "材料校验"],
  ["question", "阅读题"],
  ["queue", "任务队列"],
  ["review", "质量复核"],
  ["workflow", "材料处理"],
]);
const resultLabels = new Map([
  ["started", "已开始"],
  ["finished", "已结束"],
  ["reused", "已复用"],
  ["leased", "已领取"],
  ["applied_reported", "已回报写入"],
  ["observed_back", "已回读验证"],
  ["reconciled", "已完成核对"],
  ["retry", "等待重试"],
  ["canceled", "已取消"],
  ["dead_letter", "投递失败"],
  ["projection_updated", "已更新水平画像"],
  ["no_change", "水平无变化"],
  ["needs_more_evidence", "需要更多证据"],
]);

function stageLabel(value: string) {
  return stageLabels.get(value) ?? resultLabels.get(value.toLowerCase()) ?? statusLabel(value.toLowerCase());
}

export function JobDetailView({ job, offset, kind }: { job: JobDetail | null; offset: number; kind?: JobKind }) {
  const back = <Link href={href({ ...jobsQuery(kind), offset })} prefetch={false}>返回任务列表</Link>;
  if (job === null) {
    return (
      <section className="control-panel" aria-labelledby="control-job-title">
        <div className="control-panel-heading"><h2 id="control-job-title">任务详情</h2>{back}</div>
        <p className="control-notice" role="alert" data-tone="failure">未找到该任务，请检查任务类型和任务 ID。</p>
      </section>
    );
  }

  const expired = job.lease_expires_at !== null && Date.parse(job.lease_expires_at) <= Date.parse(job.checked_at);
  const attempts = job.max_attempts === null ? formatCount(job.attempt_count)
    : `${formatCount(job.attempt_count)} / ${formatCount(job.max_attempts)}`;
  const facts = [
    { label: "任务状态", value: <Badge status={job.status} /> },
    { label: "尝试次数", value: attempts },
    {
      label: job.kind === "material" ? "最近记录环节" : job.kind === "outbox" ? "投递命令状态" : "执行环节",
      value: job.stage && stageLabel(job.stage),
    },
    { label: "最近异常", value: job.error_code && <code>{job.error_code === "unknown" ? "原因未记录" : job.error_code}</code> },
    { label: "运行方式", value: job.runtime_kind && <code>{job.runtime_kind}</code> },
    { label: "执行 Worker", value: job.claimed_by && <code>{job.claimed_by}</code> },
    {
      label: "领取期限（UTC）",
      value: job.lease_expires_at && (
        <span className="control-job-lease">
          <Timestamp value={job.lease_expires_at} withSeconds />
          {expired ? <Badge status="failed">已过期</Badge> : null}
        </span>
      ),
    },
    { label: job.kind === "outbox" ? "可领取时间（UTC）" : "下次可尝试时间（UTC）", value: job.next_attempt_at && <Timestamp value={job.next_attempt_at} withSeconds /> },
    { label: "创建时间（UTC）", value: <Timestamp value={job.created_at} withSeconds /> },
    { label: "开始时间（UTC）", value: job.started_at && <Timestamp value={job.started_at} withSeconds /> },
    { label: "最近更新（UTC）", value: job.updated_at && <Timestamp value={job.updated_at} withSeconds /> },
    { label: "完成时间（UTC）", value: job.completed_at && <Timestamp value={job.completed_at} withSeconds /> },
    { label: "执行结果", value: job.outcome && (resultLabels.get(job.outcome) ?? job.outcome) },
    { label: job.kind === "outbox" ? "事件主题" : "触发来源", value: job.trigger && <code>{job.trigger}</code> },
    { label: job.kind === "assessment" ? "触发工作流 ID" : "关联对象 ID", value: job.reference_id && <code>{job.reference_id}</code> },
    { label: "账户 ID", value: job.learner_id && <code>{job.learner_id}</code> },
  ];

  return (
    <div className="control-job-detail">
      <section className="control-panel" aria-labelledby="control-job-title">
        <div className="control-panel-heading"><h2 id="control-job-title">{jobLabels[job.kind]}任务详情</h2>{back}</div>
        <p className="control-job-identity"><code>{job.job_id}</code>
          <span className="control-panel-note">更新于 <Timestamp value={job.checked_at} withSeconds /> UTC</span>
        </p>
        <dl className="control-job-facts">
          {facts.filter((fact) => fact.value).map(({ label, value }) => (
            <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
          ))}
        </dl>
      </section>
      <section className="control-panel" aria-labelledby="control-job-events">
        <div className="control-panel-heading"><h2 id="control-job-events">最近执行记录</h2></div>
        {job.events.length > 0 ? (
          <DataTable label="最近执行记录" headings={["事件", "环节", "结果", "尝试序号", "时间（UTC）"]} numericColumns={[3]}>
            {job.events.map((event) => (
              <tr key={event.event_id}>
                <th scope="row">{eventLabels.get(event.name) ?? event.name}</th>
                <td>{event.stage ? stageLabel(event.stage) : "—"}</td>
                <td>
                  {event.result ? resultLabels.get(event.result.toLowerCase()) ?? event.result : null}
                  {event.reason_code ? <code className="control-cell-note">{event.reason_code === "unknown" ? "原因未记录" : event.reason_code}</code> : null}
                  {event.result || event.reason_code ? null : "—"}
                </td>
                <td className="control-number">{event.attempt === null ? "—" : formatCount(event.attempt)}</td>
                <td><Timestamp value={event.occurred_at} withSeconds /></td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty>这条任务暂无单独的执行记录。</Empty>}
      </section>
    </div>
  );
}
