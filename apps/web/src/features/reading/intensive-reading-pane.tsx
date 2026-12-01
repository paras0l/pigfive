"use client";

import { useId, useState } from "react";
import type { RefObject } from "react";

import type { AnnotationAnalysisView } from "../../shared/api/contracts";
import type { IntensiveModuleUpdate } from "../../shared/api/intensive-module-update";
import { INTENSIVE_MODULE_DELIVERY_ENABLED } from "../../shared/api/learner-agent-protocol";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { AiSkeleton } from "../../shared/ui/ai-skeleton";
import {
  type ComponentStyleMap,
  type IntensiveAnalysisProgress,
  type IntensiveFollowUpTarget,
  type IntensiveReadingSession,
  type SentenceComponentMark,
  canRefreshComponentMap,
  canRefreshTranslationReview,
  intensiveSkillLabel,
} from "./intensive-reading";
import { intensiveComponentsFor, type IntensiveComponent } from "./intensive-reading-surface";
import { IntensiveComponentMarking } from "./intensive-component-marking";
import { IntensiveDetailDisclosure, type OpenIntensiveDetail } from "./intensive-detail-disclosure";
import { IntensiveSentenceNotes } from "./intensive-sentence-notes";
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
  taskId,
  session,
  materialRef,
  reducedMotion,
  onExit,
  onMarksChange,
  onStylesChange,
  onFollowUp,
  onOpenDetail,
}: {
  taskId?: string;
  session: IntensiveReadingSession;
  materialRef?: RefObject<HTMLElement | null>;
  reducedMotion: boolean;
  onExit: () => void;
  onMarksChange: (marks: SentenceComponentMark[]) => void;
  onStylesChange: (styles: ComponentStyleMap) => void;
  onFollowUp: (target: IntensiveFollowUpTarget, question: string) => void;
  onOpenDetail?: OpenIntensiveDetail;
}) {
  const isReview = session.phase === "review";
  const isAnalyzing = session.phase === "analyzing";
  const composer = useIntensiveFollowUpComposer(onFollowUp, isReview);
  const analysis = analysisForDisplay(session);
  const details = onOpenDetail ? analysis?.intensive_details : undefined;
  const progress = session.analysisProgress;
  const sentence = session.sentence.textQuote;
  const reference = isReview && analysis
    ? intensiveComponentsFor(analysis, session.analysisSurface, "reference")[0]
    : undefined;
  const componentUpdate = progress?.modules.components;
  const partialComponents = componentUpdate?.status === "ready" ? componentUpdate.result : null;
  const candidates = analysis?.component_map_status === "complete" &&
    reference?.artifacts.includes("sentence_components")
      ? analysis.sentence_components
      : partialComponents?.component_map_status === "complete"
        ? partialComponents.sentence_components
        : null;
  const mapOmitted = (isReview && analysis?.component_map_status === "omitted") ||
    componentUpdate?.status === "omitted";
  const teachingUpdate = progress?.modules.teaching;
  const teachingPlan = analysis?.agent_plan ??
    (teachingUpdate?.status === "ready" ? teachingUpdate.result?.agent_plan : null);
  const awaitingComponents = isAnalyzing && !componentUpdate;
  const awaitingTeaching = isAnalyzing && !teachingPlan && !teachingUpdate;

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
          candidates ? (
            <ComponentAnswerSentence
              sentence={sentence}
              candidates={candidates}
              styles={session.styles}
              elapsedMs={session.analysisTiming?.modules.components}
              onFollowUp={isReview ? composer.open : undefined}
            />
          ) : progress || mapOmitted || awaitingComponents ? (
            <div className="component-answer-section" role="group" aria-label="成分划分判断">
              <span className="step-label">成分划分判断</span>
              {awaitingComponents ? <AiSkeleton variant="sentence" /> : (
                <p className="intensive-no-relevant-items">
                  {mapOmitted
                    ? "本轮暂无可靠的参考划分。你的标记仍可查看。"
                    : moduleStatusText(componentUpdate, isAnalyzing)}
                </p>
              )}
            </div>
          ) : null
        }
      />

      {analysis || progress || awaitingTeaching ? (
        <div className="intensive-left-analysis" aria-label="精读 Agent 句子分析">
          {isReview && taskId && analysis?.selection_scope === "sentence_or_paragraph" ? (
            <IntensiveSentenceNotes
              key={analysis.analysis_id}
              notes={analysis.sentence_notes ?? null}
              sentence={session.sentence}
              taskId={taskId}
              analysisId={analysis.analysis_id}
            />
          ) : null}
          {teachingPlan || progress || awaitingTeaching ? (
            <section className="intensive-teaching-plan" aria-label="本轮教学策略">
              <span>本轮教学重点</span>
              {awaitingTeaching ? <AiSkeleton variant="line" /> : (
                <strong>
                  {teachingPlan
                    ? intensiveSkillLabel(teachingPlan.skill_id)
                    : moduleStatusText(teachingUpdate, isAnalyzing)}
                </strong>
              )}
              <AiElapsed milliseconds={session.analysisTiming?.modules.teaching} />
            </section>
          ) : null}
          {analysis ? (
            <>
              {intensiveComponentsFor(analysis, session.analysisSurface, "insights").map((node) => (
                <IntensiveInsightWidget
                  key={node.id}
                  node={node}
                  analysis={analysis}
                  details={details}
                  onFollowUp={composer.open}
                />
              ))}
              {onOpenDetail && (["knowledge_cards", "grammar_points"] as const).map((kind) => {
                const mode = details?.[kind];
                return mode ? (
                  <IntensiveDetailDisclosure
                    key={`${analysis.analysis_id}:${kind}`}
                    analysis={analysis}
                    kind={kind}
                    mode={mode}
                    onOpen={onOpenDetail}
                    onFollowUp={composer.open}
                  />
                ) : null;
              })}
              <IntensiveSentenceFollowUp sentence={sentence} onOpenFollowUp={composer.open} />
              {composer.target ? <FollowUpComposer {...composer} target={composer.target} /> : null}
              <FollowUpHistory
                threads={session.followUps.filter(
                  (thread) => thread.target.kind !== "translation_issue",
                )}
                onContinue={composer.open}
                onRetry={onFollowUp}
              />
            </>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function analysisForDisplay(session: IntensiveReadingSession) {
  return !session.analysisProgress && (session.phase !== "attempt" || session.analysisError)
    ? session.analysis
    : null;
}

function moduleStatusText(update: IntensiveModuleUpdate | undefined, isAnalyzing: boolean) {
  if (update?.status === "omitted") return "本轮暂无足够可靠的内容。";
  if (update?.status === "failed") return "暂未完成，可以重试。";
  return isAnalyzing ? "正在核对…" : "等待重试。";
}

function progressiveFeedback({ modules }: IntensiveAnalysisProgress) {
  const statusText = { ready: "已就绪。", omitted: "暂无结果。", failed: "暂未完成。" };
  const settled = [
    ["成分划分", modules.components],
    ["参考译文", modules.reference],
    ["翻译诊断", modules.translation],
    ["本轮教学重点", modules.teaching],
  ] as const;
  return settled.map(([label, update]) => update ? label + statusText[update.status] : "").join("") ||
    "正在核对翻译和标记，结果会逐项显示。";
}

const insightGroups = [
  ["grammar_points", "相关语法"],
  ["collocations", "固定 / 常用搭配"],
  ["familiar_word_senses", "熟词生义"],
] as const;

function IntensiveInsightWidget({
  node,
  analysis,
  details,
  onFollowUp,
}: {
  node: IntensiveComponent;
  analysis: AnnotationAnalysisView;
  details: AnnotationAnalysisView["intensive_details"];
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  const cards = analysis.knowledge_cards ?? [];
  switch (node.component) {
    case "knowledge_cards":
      return !details?.knowledge_cards && node.artifacts.includes("knowledge_cards") ? (
        <KnowledgeCards cards={cards} onFollowUp={onFollowUp} />
      ) : null;
    case "compatible_insights":
      return insightGroups.map(([artifact, title]) =>
        node.artifacts.includes(artifact) && !(artifact === "grammar_points" && details?.grammar_points) ? (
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
        Object.keys(details ?? {}).length > 0 ||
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
  const progress = session.analysisProgress;
  const isAnalyzing = session.phase === "analyzing";
  const canRetryComponents = isReview && INTENSIVE_MODULE_DELIVERY_ENABLED &&
    canRefreshComponentMap(analysis);
  const staleTranslation = canRefreshTranslationReview(analysis, session.translation);
  const canRetryTranslation = isReview && INTENSIVE_MODULE_DELIVERY_ENABLED && staleTranslation;
  const canRetry = isReview && analysis?.source === "local_fallback" && !analysis.replayed;
  const inputReady = Boolean(session.translation.trim() && session.marks.length > 0);
  const actionUnavailable = isAnalyzing || (isReview && !canRetry && !canRetryComponents && !canRetryTranslation);
  const composer = useIntensiveFollowUpComposer(onFollowUp, isReview);
  const translationNode = analysis
    ? intensiveComponentsFor(analysis, session.analysisSurface, "review")[0]
    : undefined;
  const translationUpdate = progress?.modules.translation;
  const partialTranslation = translationUpdate?.status === "ready" ? translationUpdate.result : null;
  const reference = progress?.modules.reference;
  const translation = staleTranslation ? null : translationNode?.artifacts.includes("translation")
    ? analysis?.translation ?? null
    : partialTranslation?.translation ?? (reference?.status === "ready" ? reference.result?.translation : null) ?? null;
  const review = staleTranslation ? null : translationNode?.artifacts.includes("translation_review")
    ? analysis?.translation_review
    : partialTranslation?.translation_review;
  const hasPartial = progress?.runId != null;
  const awaitingTranslation = isAnalyzing && !translationUpdate && !review;
  const feedback = isAnalyzing
    ? progress ? progressiveFeedback(progress) : "正在核对翻译和标记，结果会显示在这里。"
    : session.analysisError
      ? `${session.analysisError} 你的翻译和标记仍保留。`
      : isReview && analysis
        ? staleTranslation
          ? "上次的参考译文与诊断有矛盾，请重新核对译文。"
          : analysis.replayed
          ? "已恢复已有识别结果。"
          : "本句的翻译和标记已核对。"
        : "";
  const actionLabel = isAnalyzing
    ? "正在识别"
    : session.analysisError
      ? hasPartial ? "重试未完成项" : "重试识别"
      : canRetryTranslation
        ? canRetryComponents ? "重试未完成项" : "重新核对译文"
      : canRetryComponents
        ? "重新核对成分"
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
      <label className="pigfive-floating-field">
        <span
          className="floating-label"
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
        {isReview ? (
          <AiElapsed milliseconds={session.analysisTiming?.elapsedMs} label="整轮耗时" />
        ) : null}
        <p className={feedback ? "action-feedback-status" : "sr-only"} role="status">
          {feedback}
        </p>
        {translation || review || awaitingTranslation || (progress && (isAnalyzing || hasPartial)) ? (
          <TranslationReview
            translation={translation}
            review={review}
            elapsedMs={isReview || translationUpdate?.status === "ready" ? session.analysisTiming?.modules.translation : undefined}
            referenceElapsedMs={session.analysisTiming?.modules.reference}
            isPending={awaitingTranslation}
            onFollowUp={isReview ? composer.open : undefined}
            emptyMessage={review || (translation && translationUpdate?.status !== "failed") ? undefined : moduleStatusText(translationUpdate, isAnalyzing)}
          />
        ) : null}
        {analysis ? (
          <>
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
