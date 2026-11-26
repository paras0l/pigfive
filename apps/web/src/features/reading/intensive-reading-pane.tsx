"use client";

import { useId, useState } from "react";
import type { RefObject } from "react";

import type { AnnotationAnalysisView } from "../../shared/api/contracts";
import {
  type ComponentStyleMap,
  type IntensiveFollowUpTarget,
  type IntensiveReadingSession,
  type SentenceComponentMark,
  intensiveSkillLabel,
} from "./intensive-reading";
import { intensiveComponentsFor, type IntensiveComponent } from "./intensive-reading-surface";
import { IntensiveComponentMarking } from "./intensive-component-marking";
import {
  FollowUpComposer,
  FollowUpHistory,
  IntensiveAnalysisDeliveryNotice,
  IntensiveSelfCheck,
  IntensiveSentenceFollowUp,
  useIntensiveFollowUpComposer,
} from "./intensive-reading-follow-up";
import {
  AnalysisDegradation,
  ComponentAnswerSentence,
  KnowledgeCards,
  RelevantItems,
  TranslationReview,
} from "./intensive-reading-widgets";
import styles from "./intensive-reading-feedback.module.css";

export function IntensiveReadingPane({
  session,
  materialRef,
  reducedMotion,
  onExit,
  onMarksChange,
  onStylesChange,
  onFollowUp,
}: {
  session: IntensiveReadingSession;
  materialRef?: RefObject<HTMLElement | null>;
  reducedMotion: boolean;
  onExit: () => void;
  onMarksChange: (marks: SentenceComponentMark[]) => void;
  onStylesChange: (styles: ComponentStyleMap) => void;
  onFollowUp: (target: IntensiveFollowUpTarget, question: string) => void;
}) {
  const composer = useIntensiveFollowUpComposer(onFollowUp, session.phase === "review");
  const analysis = analysisForDisplay(session);
  const sentence = session.sentence.textQuote;
  const reference = analysis
    ? intensiveComponentsFor(analysis, session.analysisSurface, "reference")[0]
    : undefined;

  return (
    <article
      id="reading-passage"
      className={`intensive-reading-pane${reducedMotion ? " reduced-motion" : ""}`}
      ref={materialRef}
      tabIndex={-1}
      aria-labelledby="intensive-reading-title"
    >
      <a className="workspace-jump-link" href="#reading-task">前往本步任务</a>
      <IntensiveComponentMarking
        session={session}
        onExit={onExit}
        onMarksChange={onMarksChange}
        onStylesChange={onStylesChange}
        answer={
          analysis?.component_map_status === "complete" &&
          reference?.artifacts.includes("sentence_components") ? (
            <ComponentAnswerSentence
              sentence={sentence}
              candidates={analysis.sentence_components ?? []}
              styles={session.styles}
              onFollowUp={composer.open}
            />
          ) : analysis?.component_map_status === "omitted" ? (
            <p className="intensive-no-relevant-items" role="status">
              参考划分未通过完整性校验，本轮不作为标准答案展示。
            </p>
          ) : null
        }
      />

      {analysis ? (
        <div className="intensive-left-analysis" aria-label="精读 Agent 句子分析">
          {analysis.agent_plan ? (
            <section className="intensive-teaching-plan" aria-label="本轮教学策略">
              <span>本轮教学重点</span>
              <strong>{intensiveSkillLabel(analysis.agent_plan.skill_id)}</strong>
            </section>
          ) : null}
          {intensiveComponentsFor(analysis, session.analysisSurface, "insights").map((node) => (
            <IntensiveInsightWidget
              key={node.id}
              node={node}
              analysis={analysis}
              onFollowUp={composer.open}
            />
          ))}
          <IntensiveSentenceFollowUp sentence={sentence} onOpenFollowUp={composer.open} />
          {composer.target ? <FollowUpComposer {...composer} target={composer.target} /> : null}
          <FollowUpHistory
            threads={session.followUps.filter(
              (thread) => thread.target.kind !== "translation_issue",
            )}
            onContinue={composer.open}
            onRetry={onFollowUp}
          />
        </div>
      ) : null}
    </article>
  );
}

function analysisForDisplay(session: IntensiveReadingSession) {
  return session.phase !== "attempt" || session.analysisError ? session.analysis : null;
}

const insightGroups = [
  ["grammar_points", "相关语法"],
  ["collocations", "固定 / 常用搭配"],
  ["familiar_word_senses", "熟词生义"],
] as const;

function IntensiveInsightWidget({
  node,
  analysis,
  onFollowUp,
}: {
  node: IntensiveComponent;
  analysis: AnnotationAnalysisView;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  const cards = analysis.knowledge_cards ?? [];
  switch (node.component) {
    case "knowledge_cards":
      return node.artifacts.includes("knowledge_cards") ? (
        <KnowledgeCards cards={cards} onFollowUp={onFollowUp} />
      ) : null;
    case "compatible_insights":
      return insightGroups.map(([artifact, title]) =>
        node.artifacts.includes(artifact) ? (
          <RelevantItems
            key={artifact}
            title={title}
            items={analysis[artifact] ?? []}
            onFollowUp={onFollowUp}
          />
        ) : null,
      );
    case "self_check":
      return node.artifacts.includes("next_check") && analysis.next_check ? (
        <IntensiveSelfCheck nextCheck={analysis.next_check} onOpenFollowUp={onFollowUp} />
      ) : null;
    case "degradation_notice": {
      const hasEvidence =
        cards.length > 0 ||
        (analysis.sentence_components?.length ?? 0) > 0 ||
        insightGroups.some(([artifact]) => analysis[artifact]?.length);
      return !hasEvidence || analysis.agent_plan?.status === "abstained" ? (
        <AnalysisDegradation analysis={analysis} />
      ) : null;
    }
    default:
      return null;
  }
}

export function IntensiveTemporaryTaskBody({
  session,
  onTranslationChange,
  onAnalyze,
  onFollowUp,
}: {
  session: IntensiveReadingSession;
  onTranslationChange: (value: string) => void;
  onAnalyze: () => void;
  onFollowUp: (target: IntensiveFollowUpTarget, question: string) => void;
}) {
  const resultId = useId();
  const resultTitleId = `${resultId}-title`;
  const [entrySession] = useState(() =>
    session.phase === "attempt" && !session.translation.trim() ? session.id : null,
  );
  const [requestedSession, setRequestedSession] = useState<string | null>(null);
  const isReview = session.phase === "review";
  const analysis = analysisForDisplay(session);
  const isAnalyzing = session.phase === "analyzing";
  const canRetry = isReview && analysis?.source === "local_fallback" && !analysis.replayed;
  const inputReady = Boolean(session.translation.trim() && session.marks.length > 0);
  const actionUnavailable = isAnalyzing || (isReview && !canRetry);
  const composer = useIntensiveFollowUpComposer(onFollowUp, isReview);
  const feedback = isAnalyzing
    ? "正在核对翻译和标记，结果会显示在这里。"
    : session.analysisError
      ? `${session.analysisError} 你的翻译和标记仍保留。`
      : isReview && analysis
        ? analysis.replayed
          ? "已恢复已有识别结果。"
          : "本句的翻译和标记已核对。"
        : "";
  const actionLabel = isAnalyzing
    ? "正在识别"
    : session.analysisError
      ? "重试识别"
      : canRetry
        ? "重新核对"
        : isReview
          ? "识别完成"
          : "查看识别内容";

  function requestAnalysis() {
    if (actionUnavailable || !inputReady) return;
    setRequestedSession(session.id);
    onAnalyze();
  }

  return (
    <div className="intensive-task-body">
      <label>
        <span
          data-feedback-highlight={
            entrySession === session.id && requestedSession !== session.id &&
            session.phase === "attempt" ? true : undefined
          }
        >
          我的整句翻译
        </span>
        <textarea
          value={session.translation}
          readOnly={isAnalyzing}
          onChange={(event) => onTranslationChange(event.target.value)}
          placeholder="按自己的理解翻译；可以随时切到左侧标句子成分。"
        />
      </label>
      <div className="intensive-mark-gate">
        <p>
          翻译{session.translation.trim() ? "已写" : "未写"} · 已标 {session.marks.length} 处
        </p>
        <button
          type="button"
          className={`primary-button ${styles.recognitionAction}${actionUnavailable ? "" : " strong-action"}`}
          aria-controls={resultId}
          aria-disabled={actionUnavailable || undefined}
          disabled={!actionUnavailable && !inputReady}
          onClick={requestAnalysis}
        >
          {isAnalyzing ? <span className={styles.recognitionSpinner} aria-hidden="true" /> : null}
          {actionLabel}
        </button>
      </div>
      <section
        id={resultId}
        className="intensive-analysis-review"
        aria-labelledby={resultTitleId}
      >
        <h3
          id={resultTitleId}
          className={feedback ? styles.resultHeading : "sr-only"}
          data-feedback-highlight={isReview && requestedSession === session.id ? true : undefined}
        >
          识别结果
        </h3>
        <p className={feedback ? "action-feedback-status" : "sr-only"} role="status">
          {feedback}
        </p>
        {analysis ? (
          <>
            {intensiveComponentsFor(analysis, session.analysisSurface, "review").map((node) => {
              const translation = node.artifacts.includes("translation")
                ? analysis.translation
                : null;
              const review = node.artifacts.includes("translation_review")
                ? analysis.translation_review
                : null;
              return translation || review ? (
                <TranslationReview
                  key={node.id}
                  translation={translation}
                  review={review}
                  onFollowUp={composer.open}
                />
              ) : null;
            })}
            <IntensiveAnalysisDeliveryNotice
              source={analysis.source}
              replayed={analysis.replayed === true}
            />
            {composer.target ? <FollowUpComposer {...composer} target={composer.target} /> : null}
            <FollowUpHistory
              threads={session.followUps.filter(
                (thread) => thread.target.kind === "translation_issue",
              )}
              onContinue={composer.open}
              onRetry={onFollowUp}
            />
          </>
        ) : null}
      </section>
    </div>
  );
}
