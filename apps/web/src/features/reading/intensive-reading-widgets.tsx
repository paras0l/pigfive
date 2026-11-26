import type { ReactNode } from "react";

import type { AnnotationAnalysisView } from "../../shared/api/contracts";
import {
  type ComponentStyleMap,
  type IntensiveFollowUpTarget,
  intensiveAnalysisSourceLabel,
  SENTENCE_COMPONENT_LABELS,
} from "./intensive-reading";

export function TranslationReview({
  translation,
  review,
  onFollowUp,
}: {
  translation: AnnotationAnalysisView["translation"];
  review: AnnotationAnalysisView["translation_review"];
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  return (
    <section className="intensive-translation-review" aria-labelledby="translation-review-title">
      <h4 id="translation-review-title">翻译诊断</h4>
      {translation ? (
        <div className="intensive-candidate-translation">
          <span>候选译法</span>
          <p>{translation}</p>
        </div>
      ) : null}
      {review ? (
        <>
          <button
            type="button"
            className="intensive-follow-up-card translation-summary"
            onClick={() =>
              onFollowUp({
                kind: "translation_issue",
                label: "翻译诊断总评",
                content: review.summary,
                suggestedQuestions: ["我的翻译最需要先改哪一处？", "这个判断依据原句哪里？"],
              })
            }
          >
            <strong>总体判断</strong>
            <span>{review.summary}</span>
            <small>点击继续追问</small>
          </button>
          {review.strengths.length > 0 ? (
            <ul className="translation-strengths">
              {review.strengths.map((strength) => (
                <li key={strength}>{strength}</li>
              ))}
            </ul>
          ) : null}
          <div className="translation-issue-list">
            {review.issues.map((issue, index) => (
              <button
                type="button"
                className="intensive-follow-up-card translation-issue"
                key={`${issue.kind}:${issue.source_quote}:${index}`}
                onClick={() =>
                  onFollowUp({
                    kind: "translation_issue",
                    label: translationIssueLabel(issue.kind),
                    content: `${issue.source_quote}｜${issue.explanation}｜${issue.suggestion}`,
                    suggestedQuestions: [
                      "为什么这里不能按我的方式翻译？",
                      "如何判断这里的范围或逻辑？",
                    ],
                  })
                }
              >
                <span>{translationIssueLabel(issue.kind)}</span>
                <strong>“{issue.source_quote}”</strong>
                {issue.learner_excerpt ? <small>你的表达：{issue.learner_excerpt}</small> : null}
                <p>{issue.explanation}</p>
                <small>建议：{issue.suggestion} · 点击追问</small>
              </button>
            ))}
          </div>
        </>
      ) : translation ? (
        <button
          type="button"
          className="intensive-follow-up-card translation-summary"
          onClick={() =>
            onFollowUp({
              kind: "translation_issue",
              label: "候选译法",
              content: translation,
              suggestedQuestions: ["候选译法和我的翻译差异在哪里？", "这句应先抓哪层结构？"],
            })
          }
        >
          <span>点击候选译法继续追问</span>
        </button>
      ) : null}
    </section>
  );
}

export function KnowledgeCards({
  cards,
  onFollowUp,
}: {
  cards: NonNullable<AnnotationAnalysisView["knowledge_cards"]>;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  if (cards.length === 0) return null;
  return (
    <section className="intensive-knowledge-section">
      <h4>知识卡片</h4>
      <div className="intensive-knowledge-grid">
        {cards.map((card, index) => (
          <button
            type="button"
            className="intensive-follow-up-card knowledge-card"
            key={`${card.category}:${card.title}:${index}`}
            onClick={() =>
              onFollowUp({
                kind: "knowledge_card",
                label: card.title,
                content: `${card.source_quote}｜${card.rule}｜${card.explanation}`,
                suggestedQuestions: [
                  card.check_question,
                  "这个知识点在本句是怎样成立的？",
                  "能换一个简单例句说明吗？",
                ],
              })
            }
          >
            <span>{knowledgeCategoryLabel(card.category)}</span>
            <strong>{card.title}</strong>
            <q>{card.source_quote}</q>
            <p>{card.rule}</p>
            <small>{card.explanation} · 点击追问</small>
          </button>
        ))}
      </div>
    </section>
  );
}

export function ComponentAnswerSentence({
  sentence,
  candidates,
  styles,
  onFollowUp,
}: {
  sentence: string;
  candidates: AnnotationAnalysisView["sentence_components"];
  styles: ComponentStyleMap;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  const marks = componentAnswerMarks(sentence, candidates);
  if (marks.length === 0) return null;

  const nodes: ReactNode[] = [];
  let cursor = 0;
  for (const mark of marks) {
    if (mark.start > cursor) nodes.push(sentence.slice(cursor, mark.start));
    const label = SENTENCE_COMPONENT_LABELS[mark.role];
    nodes.push(
      <button
        type="button"
        className={`component-mark component-answer-mark component-style-${styles[mark.role]}`}
        key={mark.id}
        aria-label={`${label}：${mark.textQuote}，点击追问`}
        onClick={() =>
          onFollowUp({
            kind: "component_comparison",
            label,
            content: `${label}：${mark.textQuote}｜${mark.explanation}`,
            suggestedQuestions: ["这个成分判断依据是什么？", "如何先找谓语再判断其他成分？"],
          })
        }
      >
        <span>{sentence.slice(mark.start, mark.end)}</span>
        <small aria-hidden="true">{label} · 追问</small>
      </button>,
    );
    cursor = mark.end;
  }
  if (cursor < sentence.length) nodes.push(sentence.slice(cursor));

  return (
    <div className="component-answer-section" role="group" aria-label="句子成分参考划分">
      <span className="step-label">参考划分</span>
      <p className="component-answer-sentence" aria-label="Agent 标准句子成分划分">
        {nodes}
      </p>
      <small className="component-answer-hint">悬停或聚焦标注可继续追问</small>
    </div>
  );
}

function componentAnswerMarks(
  sentence: string,
  candidates: AnnotationAnalysisView["sentence_components"],
) {
  const marks = candidates
    .filter(
      (candidate) =>
        candidate.start >= 0 &&
        candidate.end > candidate.start &&
        candidate.end <= sentence.length &&
        sentence.slice(candidate.start, candidate.end) === candidate.text_quote,
    )
    .sort((left, right) => left.start - right.start || right.end - left.end);

  let cursor = 0;
  return marks.flatMap((candidate, index) => {
    if (candidate.start < cursor) return [];
    cursor = candidate.end;
    return [
      {
        id: `answer-${index}-${candidate.role}-${candidate.start}-${candidate.end}`,
        role: candidate.role,
        start: candidate.start,
        end: candidate.end,
        textQuote: candidate.text_quote,
        explanation: candidate.explanation,
      },
    ];
  });
}

export function AnalysisDegradation({ analysis }: { analysis: AnnotationAnalysisView }) {
  return (
    <div className="intensive-no-relevant-items">
      <p>本句暂未识别出足够可靠的补充项；你的翻译和标记仍然保留。</p>
      <details className="intensive-degradation-reason">
        <summary>为什么只显示这些内容？</summary>
        <dl>
          <div>
            <dt>结果来源</dt>
            <dd>{intensiveAnalysisSourceLabel(analysis.source)}</dd>
          </div>
          <div>
            <dt>参考范围</dt>
            <dd>{analysis.boundary_note}</dd>
          </div>
          <div>
            <dt>补充说明</dt>
            <dd>本轮没有找到能用原句核对的额外讲解。</dd>
          </div>
        </dl>
      </details>
    </div>
  );
}

function translationIssueLabel(
  kind: NonNullable<AnnotationAnalysisView["translation_review"]>["issues"][number]["kind"],
): string {
  return {
    word_meaning: "词义",
    scope: "修饰范围",
    logic: "逻辑关系",
    omission: "信息遗漏",
    tone: "语气",
    structure: "句子结构",
  }[kind];
}

function knowledgeCategoryLabel(
  category: NonNullable<AnnotationAnalysisView["knowledge_cards"]>[number]["category"],
): string {
  return {
    grammar: "语法",
    collocation: "搭配",
    vocabulary: "词义",
    translation: "翻译",
  }[category];
}

export function RelevantItems({
  title,
  items,
  onFollowUp,
}: {
  title: string;
  items: Array<{ text_quote: string; explanation: string }>;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  if (items.length === 0) return null;
  return (
    <section>
      <h4>{title}</h4>
      <div className="intensive-compatible-insights">
        {items.map((item) => (
          <button
            type="button"
            className="intensive-follow-up-card"
            key={`${item.text_quote}:${item.explanation}`}
            onClick={() =>
              onFollowUp({
                kind: "explanation",
                label: title,
                content: `${item.text_quote}｜${item.explanation}`,
                suggestedQuestions: ["这条解释在本句怎样成立？", "判断它的原文线索是什么？"],
              })
            }
          >
            <strong>“{item.text_quote}”</strong>
            <p>{item.explanation}</p>
            <small>点击继续追问</small>
          </button>
        ))}
      </div>
    </section>
  );
}
