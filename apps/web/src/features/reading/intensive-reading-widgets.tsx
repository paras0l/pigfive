import { useId, type ReactNode } from "react";

import type { AnnotationAnalysisView } from "../../shared/api/contracts";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { AiSkeleton } from "../../shared/ui/ai-skeleton";
import { HintButton } from "../../shared/ui/control-hint";
import {
  type ComponentStyleMap,
  type IntensiveFollowUpTarget,
  intensiveAnalysisSourceLabel,
  SENTENCE_COMPONENT_LABELS,
} from "./intensive-reading";

function translationReviewCopy(text: string): string {
  return text.replace(/^学习者(?:的)?译文/u, "你的译文").replace(/^学习者将/u, "你把");
}

export function TranslationReview({
  translation,
  review,
  onFollowUp,
  emptyMessage,
  elapsedMs,
  referenceElapsedMs,
  isPending = false,
}: {
  translation: AnnotationAnalysisView["translation"];
  review: AnnotationAnalysisView["translation_review"];
  onFollowUp?: (target: IntensiveFollowUpTarget) => void;
  emptyMessage?: string;
  elapsedMs?: number;
  referenceElapsedMs?: number;
  isPending?: boolean;
}) {
  const titleId = useId();
  const ReviewCard = onFollowUp ? HintButton : "div";
  const actionProps = onFollowUp ? { type: "button" as const, hint: "就这条翻译诊断继续追问。" } : {};
  const summary = review ? translationReviewCopy(review.summary) : "";
  return (
    <section className="intensive-translation-review" aria-labelledby={titleId}>
      <h4 id={titleId}>翻译诊断</h4>
      <AiElapsed milliseconds={elapsedMs} />
      {translation ? (
        <div className="intensive-candidate-translation">
          <span>参考译文</span>{" "}
          <AiElapsed milliseconds={referenceElapsedMs} />
          <p>{translation}</p>
        </div>
      ) : null}
      {isPending ? <AiSkeleton /> : emptyMessage ? (
        <p className="intensive-no-relevant-items">{emptyMessage}</p>
      ) : null}
      {review ? (
        <>
          <ReviewCard
            {...actionProps}
            className="intensive-follow-up-card translation-summary"
            onClick={onFollowUp && (() =>
              onFollowUp({
                kind: "translation_issue",
                label: "译文整体反馈",
                content: summary,
                suggestedQuestions: ["我的译文可以先看哪一处？", "原句里有哪些判断线索？"],
              }))}
          >
            <strong>整体反馈</strong>
            <span>{summary}</span>
          </ReviewCard>
          {review.strengths.length > 0 ? (
            <ul className="translation-strengths">
              {review.strengths.map((strength) => (
                <li key={strength}>{translationReviewCopy(strength)}</li>
              ))}
            </ul>
          ) : null}
          <div className="translation-issue-list">
            {review.issues.map((issue, index) => {
              const label = translationIssueLabel(issue.kind);
              const explanation = translationReviewCopy(issue.explanation);
              const suggestion = translationReviewCopy(issue.suggestion);
              return (
                <ReviewCard
                  key={`${issue.kind}:${issue.source_quote}:${index}`}
                  {...actionProps}
                  className="intensive-follow-up-card translation-issue"
                  onClick={onFollowUp && (() =>
                    onFollowUp({
                      kind: "translation_issue",
                      label,
                      content: `${issue.source_quote}｜${explanation}｜${suggestion}`,
                      suggestedQuestions: [
                        "这里怎样译更贴近原文？",
                        "原句哪一部分能帮我判断？",
                      ],
                    }))}
                >
                  <span>{label}</span>
                  <strong>“{issue.source_quote}”</strong>
                  {issue.learner_excerpt ? <small>你的表达：{issue.learner_excerpt}</small> : null}
                  <p>{explanation}</p>
                  <small>建议：{suggestion}</small>
                </ReviewCard>
              );
            })}
          </div>
        </>
      ) : translation && onFollowUp ? (
        <button
          type="button"
          className="intensive-follow-up-card translation-summary"
          onClick={() =>
            onFollowUp({
              kind: "translation_issue",
              label: "参考译文",
              content: translation,
              suggestedQuestions: ["参考译文和我的翻译差异在哪里？", "这句应先抓哪层结构？"],
            })
          }
        >
          <span>追问参考译文</span>
        </button>
      ) : null}
    </section>
  );
}

export function KnowledgeCards({
  cards,
  onFollowUp,
  showHeading = true,
}: {
  cards: NonNullable<AnnotationAnalysisView["knowledge_cards"]>;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
  showHeading?: boolean;
}) {
  if (cards.length === 0) return null;
  return (
    <section className="intensive-knowledge-section">
      {showHeading ? <h4>知识卡片</h4> : null}
      <div className="intensive-knowledge-grid">
        {cards.map((card, index) => (
          <HintButton
            type="button"
            className="intensive-follow-up-card knowledge-card"
            hint="围绕这张知识卡片继续追问。"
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
            <small>{card.explanation}</small>
          </HintButton>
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
  elapsedMs,
}: {
  sentence: string;
  candidates: AnnotationAnalysisView["sentence_components"];
  styles: ComponentStyleMap;
  onFollowUp?: (target: IntensiveFollowUpTarget) => void;
  elapsedMs?: number;
}) {
  const marks = componentAnswerMarks(sentence, candidates);
  if (marks.length === 0) return null;

  const nodes: ReactNode[] = [];
  const Marker = onFollowUp ? HintButton : "span";
  let cursor = 0;
  for (const mark of marks) {
    if (mark.start > cursor) nodes.push(sentence.slice(cursor, mark.start));
    const label = SENTENCE_COMPONENT_LABELS[mark.role];
    nodes.push(
      <Marker
        className={`component-mark component-answer-mark component-style-${styles[mark.role]}`}
        key={mark.id}
        {...(onFollowUp && {
          type: "button" as const,
          hint: `${label} · 继续追问这处成分标记。`,
          "aria-label": `${label}：${mark.textQuote}，点击追问`,
          onClick: () => onFollowUp({
            kind: "component_comparison",
            label,
            content: `${label}：${mark.textQuote}｜${mark.explanation}`,
            suggestedQuestions: ["这个成分判断依据是什么？", "如何先找谓语再判断其他成分？"],
          }),
        })}
      >
        {onFollowUp ? null : <span className="sr-only">{label}：</span>}
        <span>{sentence.slice(mark.start, mark.end)}</span>
        {onFollowUp ? null : <small aria-hidden="true">{label}</small>}
      </Marker>,
    );
    cursor = mark.end;
  }
  if (cursor < sentence.length) nodes.push(sentence.slice(cursor));

  return (
    <div className="component-answer-section" role="group" aria-label="句子成分参考划分">
      <span className="step-label">参考划分</span>
      <AiElapsed milliseconds={elapsedMs} />
      <p className="component-answer-sentence" aria-label="Agent 标准句子成分划分">
        {nodes}
      </p>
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
  showHeading = true,
}: {
  title: string;
  items: Array<{ text_quote: string; explanation: string }>;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
  showHeading?: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <section>
      {showHeading ? <h4>{title}</h4> : null}
      <div className="intensive-compatible-insights">
        {items.map((item) => (
          <HintButton
            type="button"
            className="intensive-follow-up-card"
            hint="就这条解释继续追问。"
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
          </HintButton>
        ))}
      </div>
    </section>
  );
}
