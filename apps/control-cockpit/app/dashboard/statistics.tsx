import type { ReactNode } from "react";

import { BookOpenTextIcon } from "@phosphor-icons/react/dist/ssr/BookOpenText";
import { CaretRightIcon } from "@phosphor-icons/react/dist/ssr/CaretRight";
import { ChatsCircleIcon } from "@phosphor-icons/react/dist/ssr/ChatsCircle";
import { CalendarDotsIcon } from "@phosphor-icons/react/dist/ssr/CalendarDots";

import { DataTable, Empty, Snapshot } from "./components";
import { formatCount, formatPercent } from "./format";
import type { Outcomes, Statistics } from "./types";

const stageNames: Record<string, string> = {
  prepare_context: "读取材料来源与学习档案",
  prepare_objective: "制定训练目标",
  checkpoint: "读取或保存检查点",
  graph_execution: "执行生成流程",
  article: "文章生成",
  assessment: "题目与语法练习生成",
  question: "题目生成",
  language: "语法标注",
  quality: "质量校验",
  review: "语义审核",
  publish: "材料发布",
  worker: "后台任务执行",
  unknown: "环节未记录",
};

const reasonNames: Record<string, string> = {
  unknown: "原因未记录",
  learner_model_balance_insufficient: "学习者词元额度已用完",
  learner_usage_limit_exhausted: "学习者词元额度已用完",
  model_provider_balance_insufficient: "模型服务余额不足",
  provider_balance_insufficient: "模型服务余额不足",
  workflow_token_budget_exhausted: "本次流程的词元额度已用完",
  model_budget_exhausted: "本次流程的模型调用预算已用完",
  intensive_module_budget_reserved: "可用预算正被其他模块占用",
  model_timeout: "模型响应超时",
  provider_timeout: "模型服务超时",
  operation_timeout: "操作超时",
  provider_rate_limited: "模型服务限流",
  provider_server_error: "模型服务内部错误",
  provider_transport_error: "连接模型服务失败",
  provider_request_rejected: "模型服务拒绝请求",
  model_adapter_error: "模型适配器调用失败",
  remote_model_calls_disabled: "远程模型调用已关闭",
  model_output_schema_invalid: "模型输出格式校验失败",
  model_evidence_not_in_context: "回答引用的证据无法在原文定位",
  model_selection_assistance_mismatch: "回答内容与选句或请求不匹配",
  component_map_invalid: "句子成分标注校验失败",
  annotation_analysis_fixture: "仅返回本地示例反馈",
  annotation_analysis_fallback: "仅返回降级提示",
  follow_up_answer_missing: "缺少追问回答",
  intensive_feedback_missing: "缺少参考译文或译文反馈",
  intensive_reading_attempt_required: "缺少译文或自主成分标记",
  intensive_reading_component_span_invalid: "自主标记与原文位置不符",
  expected_version_mismatch: "提交时任务版本已变化",
  intensive_module_in_progress: "相同模块正在执行",
  intensive_module_unavailable: "精读模块执行失败",
  intensive_delivery_failed: "精读回答交付失败",
  tool_timeout: "工具执行超时",
  tool_disabled: "分析工具已停用",
  tool_call_limit_exceeded: "工具调用次数达到上限",
  article_coherence_failed: "文章连贯性未通过审核",
  question_not_answerable: "题目无法依据材料作答",
  grammar_parse_low_confidence: "语法分析置信度不足",
  automated_quality_review_rejected: "自动质量审核拒绝",
  human_semantic_review_rejected: "人工语义审核拒绝",
  review_rejected: "审核拒绝",
  imported_article_grammar_target_unavailable: "导入文章缺少适用的语法目标",
  personalized_article_grammar_target_missing: "文章未覆盖目标语法",
  personalized_paragraph_duplicate: "文章含重复段落",
  personalized_source_titles_invalid: "文章引用的来源不在选材范围内",
  source_permission_denied: "材料来源授权校验失败",
  schema_invalid: "输出结构不符合要求",
  contract_invalid: "材料内容校验失败",
  question_contract_invalid: "题目格式或证据校验失败",
  grammar_contract_invalid: "语法标注校验失败",
  grammar_targets_mismatch: "语法标注与训练目标不符",
  generation_runtime_error: "生成流程执行异常",
  generation_lease_expired: "任务租约到期，已重新入队",
};

function Reason({ code }: { code: string }) {
  return Object.hasOwn(reasonNames, code)
    ? <>{reasonNames[code]}{code !== "unknown" ? <code className="control-cell-note">{code}</code> : null}</>
    : <code>{code}</code>;
}

function RateCard({ title, icon, results, unit, failureDetails, children }: {
  title: string; icon: ReactNode; results: Outcomes; unit: "份" | "次"; failureDetails: string; children: ReactNode;
}) {
  const { succeeded, failed, success_rate: rate } = results;
  const sample = succeeded + failed;
  return (
    <section className="control-panel control-rate-card">
      <div className="control-rate-heading"><span className="control-icon-box">{icon}</span><h2>{title}</h2></div>
      <div className="control-rate-line">
        <p className="control-rate" data-empty={rate === null}>{rate === null ? "暂无样本" : formatPercent(rate)}</p>
        <span>已统计 <strong>{formatCount(sample)}</strong> {unit}</span>
      </div>
      <div className="control-outcome-bar" aria-hidden="true" data-empty={rate === null}>
        {rate !== null ? <span style={{ inlineSize: `${rate * 100}%` }} /> : null}
      </div>
      <div className="control-rate-legend">
        <span><i className="control-dot" data-tone="success" />成功 <b>{formatCount(succeeded)}</b> {unit}</span>
        <a href={failureDetails} title="查看失败原因"><i className="control-dot" data-tone="failure" />失败 <b>{formatCount(failed)}</b> {unit}</a>
      </div>
      <div className="control-rate-foot">{children}</div>
    </section>
  );
}

function MaterialFailures({ failures }: { failures: Statistics["materials"]["failures"] }) {
  const total = failures.reduce((sum, item) => sum + item.count, 0);
  return (
    <section id="material-failures" className="control-panel" aria-label="材料生成失败环节与原因">
      <div className="control-panel-heading"><h2>材料生成失败环节与原因</h2><span className="control-panel-note">{formatCount(total)} 次</span></div>
      <p className="control-panel-description">按发生次数排序，同一份材料可多次重试或修复。</p>
      {failures.length === 0 ? <Empty>暂无材料生成失败记录。</Empty> : failures.map((stage, index) => {
        const name = Object.hasOwn(stageNames, stage.stage) ? stageNames[stage.stage] : stage.stage;
        return (
          <details className="control-stage" key={stage.stage} open={index === 0}>
            <summary>
              <CaretRightIcon size={13} aria-hidden="true" />
              <span className="control-stage-name">{name}</span>
              <span className="control-mini-track" aria-hidden="true"><i style={{ inlineSize: `${total ? stage.count / total * 100 : 0}%` }} /></span>
              <span className="control-stage-count">{formatCount(stage.count)} 次</span>
            </summary>
            <DataTable label={`${name}失败原因`} headings={["失败原因", "次数", "处理结果"]} numericColumns={[1]}>
              {stage.causes.map((cause) => (
                <tr key={cause.reason}>
                  <th scope="row"><Reason code={cause.reason} /></th>
                  <td className="control-number">{formatCount(cause.count)}</td>
                  <td><ul className="control-stat-actions">
                    {cause.terminal > 0 ? <li>任务终止 <b>{formatCount(cause.terminal)}</b></li> : null}
                    {cause.retry > 0 ? <li>任务重试 <b>{formatCount(cause.retry)}</b></li> : null}
                    {cause.repair > 0 ? <li>流程内修复 <b>{formatCount(cause.repair)}</b></li> : null}
                  </ul></td>
                </tr>
              ))}
            </DataTable>
          </details>
        );
      })}
    </section>
  );
}

function AnswerBreakdown({ id, title, firstColumn, denominator, rows, empty, description }: {
  id?: string;
  title: string;
  firstColumn: string;
  denominator: number;
  rows: { key: string; label: ReactNode; count: number }[];
  empty: string;
  description?: string;
}) {
  return (
    <section id={id} className="control-panel control-ranking" aria-label={title}>
      <div className="control-panel-heading"><h2>{title}</h2><span className="control-panel-note">{formatCount(denominator)} 次</span></div>
      {description ? <p className="control-panel-description">{description}</p> : null}
      {rows.length === 0 ? <Empty>{empty}</Empty> : (
        <DataTable label={title} headings={[firstColumn, "占比", "次数"]} numericColumns={[1, 2]}>
          {rows.map(({ key, label, count }) => {
            const share = denominator ? count / denominator : 0;
            return (
              <tr key={key}>
                <th scope="row">{label}</th>
                <td className="control-number"><span className="control-share">
                  <span className="control-mini-track" aria-hidden="true"><i style={{ inlineSize: `${share * 100}%` }} /></span>
                  {formatPercent(share)}
                </span></td>
                <td className="control-number">{formatCount(count)}</td>
              </tr>
            );
          })}
        </DataTable>
      )}
    </section>
  );
}

export function StatisticsView({ data }: { data: Statistics }) {
  const { materials, intensive_reading: answers } = data;
  const answerCount = answers.succeeded + answers.failed;
  return (
    <>
      <Snapshot checkedAt={data.checked_at}><CalendarDotsIcon size={15} aria-hidden="true" />累计统计</Snapshot>
      <div className="control-stat-pair">
        <RateCard title="材料生成成功率" icon={<BookOpenTextIcon size={20} aria-hidden="true" />} results={materials} unit="份" failureDetails="#material-failures">
          <span>已发布计为成功，另有 <b>{formatCount(materials.pending)}</b> 份排队、生成或审核中。</span>
        </RateCard>
        <RateCard title="整句精读回答成功率" icon={<ChatsCircleIcon size={20} aria-hidden="true" />} results={answers} unit="次" failureDetails="#answer-failures">
          <span>首答成功 <b>{formatCount(answers.initial.succeeded)} / {formatCount(answers.initial.succeeded + answers.initial.failed)}</b></span>
          <span>追问成功 <b>{formatCount(answers.follow_up.succeeded)} / {formatCount(answers.follow_up.succeeded + answers.follow_up.failed)}</b></span>
        </RateCard>
      </div>
      <div className="control-stat-pair control-stat-detail">
        <MaterialFailures failures={materials.failures} />
        <div className="control-answer-panels">
          <AnswerBreakdown title="整句精读 Skill 选用次数" firstColumn="最终选用的 Skill" denominator={answerCount}
            empty="暂无精读回答记录。" rows={answers.skills.map((skill) => ({
              key: skill.skill_id ?? "none", count: skill.count,
              label: <>{skill.name ?? (skill.skill_id ? null : "未选用 Skill")}
                {skill.skill_id ? <code className={skill.name ? "control-cell-note" : undefined}>{skill.skill_id}</code> : null}</>,
            }))} />
          <AnswerBreakdown id="answer-failures" title="整句精读回答失败原因" firstColumn="主要失败原因" denominator={answers.failed}
            description="执行失败、仅返回降级提示或缺少回答均计入失败。" empty="暂无精读回答失败记录。"
            rows={answers.failures.map((item) => ({ key: item.reason, label: <Reason code={item.reason} />, count: item.count }))} />
        </div>
      </div>
      <section className="control-panel" aria-label="精读补充讲解展开率">
        <div className="control-panel-heading"><h2>精读补充讲解展开率</h2></div>
        {answers.optional_details?.length ? (
          <DataTable label="精读补充讲解" headings={["讲解", "生成时机", "可展开", "已展开", "展开率"]}
            numericColumns={[2, 3, 4]}>
            {answers.optional_details.map((item) => (
              <tr key={`${item.kind}:${item.mode}`}>
                <th scope="row">{item.kind === "knowledge_cards" ? "知识卡片" : "句法详解"}</th>
                <td>{item.mode === "eager" ? "首答生成" : "展开时生成"}</td>
                <td className="control-number">{formatCount(item.offered)}</td>
                <td className="control-number">{formatCount(item.opened)}</td>
                <td className="control-number">{formatPercent(item.open_rate)}</td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty>暂无可展开的补充讲解记录。</Empty>}
      </section>
      <p className="control-stat-method">精读自回答埋点启用起统计，每次实际首答或追问计一次，缓存回放不重复计数。</p>
    </>
  );
}
