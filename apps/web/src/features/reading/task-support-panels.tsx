"use client";

import { useState } from "react";
import { classifySelection, selectionScope } from "./annotation-selection";
import type {
  AttemptView,
  InterventionView,
  LearnerTaskView,
  ReadingMaterialView,
  ReviewedReadingMaterialView,
  RevisionView,
  TextSelection,
} from "../../shared/api/contracts";
import type { LearnerPreferences } from "../account/experience-storage";
import { attemptDraft, preferenceAdjustedFeedback, readingOptionLabel } from "./workspace-domain";

interface AttemptTimelineProps {
  attempts: AttemptView[];
  interventions: InterventionView[];
  revisions: RevisionView[];
  preferences: LearnerPreferences;
}

function inlineAssistanceResult(
  focus: "meaning" | "structure" | "logic" | "evidence",
  quote: string,
  paragraph: string,
) {
  const normalized = quote.trim();
  if (focus === "meaning") {
    return {
      title: "先用上下文限定它在这里的意思",
      explanation: `不要先找孤立中文义。把“${normalized}”替换成一个能同时接住前后句的短语，再检查整段意思是否仍连贯。`,
    };
  }
  if (focus === "structure") {
    const connector = /\b(but|while|although|because|which|that|when|if|yet)\b/iu.exec(
      normalized,
    )?.[0];
    return {
      title: connector ? `先以 ${connector} 为边界拆成两层` : "先找谓语，再把修饰成分暂时括起来",
      explanation: connector
        ? `先读连接词前后的两个动作，再判断后半部分是在转折、补充还是说明原因。暂时不要逐词翻译。`
        : "先圈出谁做了什么，再把介词短语、从句或插入成分放到第二遍处理。",
    };
  }
  if (focus === "logic") {
    const nearby = paragraph.indexOf(normalized);
    return {
      title: "把这句放回段落的变化链",
      explanation:
        nearby >= 0
          ? "检查它是在描述旧问题、引入改变，还是报告改变后的结果。题目通常考的是三者之间的关系，不是单句翻译。"
          : "检查前一句提出了什么，这一句是支持、转折还是结果，再用箭头写成最短关系。",
    };
  }
  return {
    title: "先判断它能证明什么，不能证明什么",
    explanation: `用一句话补全：“这段原文说明了……，因此支持……；但它没有说明……。”这样可以避免把“${normalized}”的范围扩大。`,
  };
}

export function ImmediateFeedback({
  task,

  linkedRevision,
  hasUnansweredIntervention,
}: {
  task: LearnerTaskView;

  linkedRevision: RevisionView | undefined;
  hasUnansweredIntervention: boolean;
}) {
  const attempts = task.attempts.length;
  const latestIntervention = task.interventions.at(-1);
  let title = "独立版本已保存";
  let detail =
    "你已经留下判断，并用自己的话解释了证据关系。系统先确认这次独立输出，不会把它夸大成能力结论。";

  if (linkedRevision) {
    title = "修改版已保存";
    detail = "可以对照修改前后的作答和对应反馈。";
  } else if (hasUnansweredIntervention) {
    title = "已收到本轮反馈";
    detail = "先按反馈检查一个地方，再用自己的话修改作答。";
  } else if (attempts > 1) {
    title = "修改版已保存";
    detail = "保存它与反馈的关联后，就可以确认完成本步。";
  }

  return (
    <section className="immediate-feedback" role="status" aria-live="polite">
      <div>
        <p className="step-label">刚刚反馈</p>
        <h2>{title}</h2>
        <p>{detail}</p>
      </div>
      <dl>
        <div>
          <dt>已保存</dt>
          <dd>V{attempts}</dd>
        </div>
        <div>
          <dt>帮助等级</dt>
          <dd>H{latestIntervention?.hint_level ?? 0}</dd>
        </div>
      </dl>
    </section>
  );
}

export function AttemptTimeline({
  attempts,
  interventions,
  revisions,
  preferences,
}: AttemptTimelineProps) {
  const [decisionTraceOpen, setDecisionTraceOpen] = useState(false);
  const latestIntervention = interventions.at(-1);
  const isPriorityFeedback = latestIntervention?.intervention_type === "priority_feedback";
  const linkedRevision = latestIntervention
    ? revisions.find((revision) => revision.intervention_id === latestIntervention.intervention_id)
    : undefined;
  return (
    <section className="attempt-timeline" aria-labelledby="attempt-timeline-title">
      <div className="attempt-timeline-heading">
        <div>
          <p className="step-label">版本与帮助证据</p>
          <h3 id="attempt-timeline-title">
            {attempts.length > 1 ? `已保留 ${attempts.length} 版作答` : "V1 已保存，尚未结束本步"}
          </h3>
        </div>
        <span>最高 H{latestIntervention?.hint_level ?? 0}</span>
      </div>
      <details className="attempt-versions-disclosure">
        <summary>回看作答</summary>
        <div className="attempt-versions">
          {attempts.map((attempt, index) => {
            const draft = attemptDraft(attempt);
            return (
              <article key={attempt.attempt_version_id}>
                <strong>V{index + 1}</strong>
                <span>{attempt.independence === "independent" ? "独立作答" : "反馈后作答"}</span>
                <p tabIndex={0} aria-label={`V${index + 1} 作答正文，可滚动查看`}>
                  {draft.choice ? `选择 ${readingOptionLabel(draft.choice)}。\n${draft.text}` : attempt.text}
                </p>
              </article>
            );
          })}
        </div>
      </details>
      {latestIntervention ? (
        <aside
          className="delivered-hint"
          aria-label={
            isPriorityFeedback ? "已收到单项反馈" : `已领取 H${latestIntervention.hint_level}`
          }
        >
          <div>
            <strong>
              {isPriorityFeedback
                ? "单项反馈 · 只改一个优先问题"
                : `H${latestIntervention.hint_level} · 只检查一个方向`}
            </strong>
            <span>
              基于这次反馈前的作答
            </span>
          </div>
          <p>{preferenceAdjustedFeedback(latestIntervention.delivered_content, preferences)}</p>
          {preferences.feedbackDetail === "detailed" ? (
            <p className="feedback-detail-next-step">
              先处理指出的一个问题，再对照修改前后的作答。
            </p>
          ) : null}
        </aside>
      ) : (
        <p className="no-hint-evidence">当前仍是 H0；不领取帮助可以直接完成本步。</p>
      )}
      {latestIntervention && preferences.showDecisionTrace ? (
        <details
          className="decision-trace"
          open={decisionTraceOpen}
          onToggle={(event) => setDecisionTraceOpen(event.currentTarget.open)}
        >
          <summary>查看这条反馈为什么出现</summary>
          <dl>
            <div>
              <dt>观察输入</dt>
              <dd>仅使用 V1 与当前材料版本，不读取其他账号或站外数据。</dd>
            </div>
            <div>
              <dt>触发依据</dt>
              <dd>{reasonLabel(latestIntervention.reason_code)}</dd>
            </div>
            <div>
              <dt>系统动作</dt>
              <dd>只选择一个优先检查方向，并绑定到 V1；不生成替代答案。</dd>
            </div>
            <div>
              <dt>仍不确定</dt>
              <dd>系统不能仅凭本次修改确认能力提升，需要新材料或延迟任务再次验证。</dd>
            </div>
          </dl>
          <p className="trace-boundary">这是可核对的决策摘要，不展示内部推理过程。</p>
        </details>
      ) : null}
      {linkedRevision ? (
        <p className="revision-link-confirmed">
          已保留本条反馈和前后作答的关联。
        </p>
      ) : latestIntervention && attempts.length > 1 ? (
        <p className="revision-link-pending">修改版已保存，等待关联反馈。</p>
      ) : null}
    </section>
  );
}

export function readingQuestionTypeLabel(
  questionType: NonNullable<ReviewedReadingMaterialView["question"]["question_type"]>,
) {
  return {
    vocabulary_in_context: "语境词义",
    grammar_cloze: "语法填空",
    detail_comprehension: "细节理解",
    main_idea: "主旨判断",
    inference: "推断题",
    rhetorical_purpose: "写作目的",
    sentence_insertion: "句子插入",
    paragraph_logic: "篇章逻辑",
    evidence_reasoning: "证据推理",
  }[questionType];
}

export function readingDifficultyLabel(
  tier: NonNullable<ReviewedReadingMaterialView["question"]["difficulty_tier"]>,
) {
  return {
    foundation: "基础层",
    standard: "标准层",
    advanced: "进阶层",
  }[tier];
}

function reasonLabel(reasonCode: string): string {
  if (reasonCode.includes("logic")) return "V1 的逻辑连接是当前最值得先检查的单点。";
  if (reasonCode.includes("claim")) return "V1 的核心主张表达是当前最值得先检查的单点。";
  const requestedHint = /requested_h([1-4])/u.exec(reasonCode)?.[1];
  if (requestedHint) return `你在保存独立版本后主动请求了 H${requestedHint}。`;
  if (reasonCode.includes("fallback")) return "本次检查未通过完整校验，系统已使用审核过的反馈。";
  return `系统按规则 ${reasonCode} 生成了这次最小介入。`;
}

export function InlineAssistancePanel({
  selection,
  material,
  focus,
  onFocus,
}: {
  selection: TextSelection;
  material: ReadingMaterialView;
  focus: "meaning" | "structure" | "logic" | "evidence" | null;
  onFocus: (focus: "meaning" | "structure" | "logic" | "evidence" | null) => void;
}) {
  const paragraph = material.paragraphs.find(
    (item) => item.paragraph_id === selection.paragraphId,
  )?.text;
  const scale = classifySelection(selection.textQuote, paragraph ?? "");
  const scope = selectionScope(scale);
  const labels = {
    meaning: scope === "word_or_phrase" ? "查语境义" : "关键词义",
    structure: scope === "word_or_phrase" ? "看词组结构" : "翻译 + 拆结构",
    logic: "看逻辑",
    evidence: "证据作用",
  } as const;
  const result = focus ? inlineAssistanceResult(focus, selection.textQuote, paragraph ?? "") : null;
  return (
    <section className="inline-assistance" aria-labelledby="inline-assistance-title">
      <div className="inline-assistance-heading">
        <div>
          <p className="step-label">Inline Assistance · 绑定当前选区</p>
          <h4 id="inline-assistance-title">
            {scope === "word_or_phrase" ? "先把这个词或短语放回语境" : "先理解整句，再看结构层级"}
          </h4>
        </div>
        {focus ? (
          <button type="button" onClick={() => onFocus(null)}>
            收起
          </button>
        ) : null}
      </div>
      <div className="inline-assistance-actions" role="group" aria-label="行内辅助类型">
        {(Object.keys(labels) as Array<keyof typeof labels>).map((key) => (
          <button
            key={key}
            type="button"
            className={focus === key ? "selected" : ""}
            onClick={() => onFocus(key)}
          >
            {labels[key]}
          </button>
        ))}
      </div>
      {result ? (
        <div className="inline-assistance-result" role="status">
          <span>即时分析</span>
          <strong>{result.title}</strong>
          <p>{result.explanation}</p>
          <small>依据：当前选区 + 所在段落。这里只拆理解动作，不判断选项对错。</small>
        </div>
      ) : null}
    </section>
  );
}
