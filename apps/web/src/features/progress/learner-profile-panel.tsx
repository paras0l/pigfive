"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  createProfileCorrection,
  createProfileCorrectionIdempotencyKey,
  LearnerApiError,
  type AssessmentDimension,
  type AssessmentEvidence,
  type CurrentLevel,
  type LevelAssessmentHistoryPage,
  type TrainingHistoryPage,
} from "../../shared/api/api";
import type { LearnerWorkspaceView } from "../../shared/api/contracts";
import { Select } from "../../shared/ui/select";
import { formatSessionDate, TRAINING_STAGE_LABELS } from "./learning-experience-display";
import {
  adaptationLevelLabel,
  confidenceLabel,
  dimensionLabel,
  dimensionLevelLabel,
  evidenceIndependenceLabel,
  evidenceTypeLabel,
  isUnscoredReading,
  learnerAssessmentStatusCopy,
  nextEvidenceSuggestions,
  nextEvidenceTitle,
  optionalLevelLabel,
  summarizeEvidence,
} from "./learner-assessment-display";

export function LearnerProfilePanel({
  temporaryTasksCompleted,
  workspace,
  currentLevel,
  evidence,
  evidenceLoadFailed,
  isEvidencePending = false,
  history,
  isLevelHistoryPending = false,
  failedLevelHistoryPage = null,
  onLevelHistoryPageChange,
  historySummary,
  trainingHistoryPending = false,
  trainingHistoryLoadFailed = false,
  onRefreshTrainingHistory,
  isLevelPending,
  levelLoadFailed,
  onRefreshLevel,
  onLearn,
}: {
  temporaryTasksCompleted: number;
  workspace: LearnerWorkspaceView | null;
  currentLevel: CurrentLevel | null;
  evidence: AssessmentEvidence | null;
  evidenceLoadFailed: boolean;
  isEvidencePending?: boolean;
  history: LevelAssessmentHistoryPage | null;
  isLevelHistoryPending?: boolean;
  failedLevelHistoryPage?: number | null;
  onLevelHistoryPageChange?: (page: number) => void;
  historySummary: TrainingHistoryPage["summary"];
  trainingHistoryPending?: boolean;
  trainingHistoryLoadFailed?: boolean;
  onRefreshTrainingHistory?: () => void;
  isLevelPending: boolean;
  levelLoadFailed: boolean;
  onRefreshLevel: () => void;
  onLearn?: () => void;
}) {
  const [correctionTarget, setCorrectionTarget] = useState("projection");
  const [correctionRationale, setCorrectionRationale] = useState("");
  const [correctionKey, setCorrectionKey] = useState(createProfileCorrectionIdempotencyKey);
  const [isCorrectionPending, setIsCorrectionPending] = useState(false);
  const [correctionNotice, setCorrectionNotice] = useState<string | null>(null);
  const correctionStatusRef = useRef<HTMLParagraphElement>(null);
  const [hasRetriedHistory, setHasRetriedHistory] = useState(false);
  const completedTasks = historySummary.completedTasks;
  const historySummaryAvailable = historySummary.completedSessions > 0 ||
    (!trainingHistoryPending && !trainingHistoryLoadFailed);
  const stageLabel = workspace && workspace.run.lifecycle !== "completed"
    ? TRAINING_STAGE_LABELS[workspace.run.stage]
    : historySummary.completedSessions > 0
      ? "等待下一轮阅读"
      : historySummaryAvailable ? "可以开始阅读" : "暂未确认";
  const supportedTasks = historySummary.supportedTasks;
  const sessionCount = historySummary.completedSessions;
  const independence =
    completedTasks > 0 ? Math.round(((completedTasks - supportedTasks) / completedTasks) * 100) : null;
  const evidenceLevel = completedTasks > 0 ? "已积累作答" : "证据不足";
  const levelLabel = currentLevel?.overall_level
    ? adaptationLevelLabel(currentLevel.overall_level)
    : "待积累";
  const vocabularyDirectlyMeasured =
    currentLevel?.status === "ready" &&
    !(currentLevel.reason_codes ?? []).includes("vocabulary:not_directly_measured");
  const assessmentStatus = currentLevel?.assessment_status ?? "not_started";
  const statusCopy = learnerAssessmentStatusCopy(
    assessmentStatus,
    currentLevel?.status === "ready",
  );
  const missingDimensions = currentLevel?.missing_dimensions ?? [];
  const historyItems = history?.items ?? [];
  const historyPage = history?.page ?? 1;
  const historyPageCount = history?.total_pages ?? 0;
  const showHistoryRetry = failedLevelHistoryPage !== null || hasRetriedHistory;
  const evidenceMatchesLevel = evidence?.assessment_id === currentLevel?.assessment_id &&
    evidence?.record_version === currentLevel?.record_version;
  const evidenceRefs = evidenceMatchesLevel ? evidence?.evidence_refs ?? [] : [];
  const { available: availableEvidence, countsByType, unscoredReadingCount, otherUnavailableCount } = summarizeEvidence(evidenceRefs);
  const correctionAvailable = Boolean(currentLevel?.assessment_id && currentLevel.record_version);
  const evidenceTargetUnavailable = correctionTarget.startsWith("evidence:") &&
    !evidenceRefs.some((item) => correctionTarget === `evidence:${item.reference_id}`);
  const correctionLocked = isCorrectionPending || isLevelPending || isEvidencePending;

  useEffect(() => {
    if (correctionNotice) correctionStatusRef.current?.focus();
  }, [correctionNotice]);

  const updateCorrectionDraft = (nextTarget: string, nextRationale: string) => {
    setCorrectionTarget(nextTarget);
    setCorrectionRationale(nextRationale);
    setCorrectionKey(createProfileCorrectionIdempotencyKey());
    setCorrectionNotice(null);
  };

  const submitCorrection = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (
      !currentLevel?.assessment_id || !currentLevel.record_version ||
      correctionLocked || evidenceTargetUnavailable || !correctionRationale.trim()
    ) return;
    const dimension = correctionTarget.startsWith("dimension:")
      ? (correctionTarget.slice("dimension:".length) as AssessmentDimension)
      : null;
    const evidenceRef = correctionTarget.startsWith("evidence:")
      ? correctionTarget.slice("evidence:".length)
      : null;
    setIsCorrectionPending(true);
    setCorrectionNotice(null);
    try {
      await createProfileCorrection({
        assessment_id: currentLevel.assessment_id,
        expected_version: currentLevel.record_version,
        dimension,
        evidence_ref: evidenceRef,
        correction_kind: evidenceRef
          ? "evidence_disputed"
          : dimension
            ? "dimension_disputed"
            : "projection_disputed",
        rationale: correctionRationale.trim(),
        idempotency_key: correctionKey,
      });
      setCorrectionNotice("已记录你的说明。当前档位不会被直接改写，系统会沿原有评估流程重新核对。");
      setCorrectionTarget("projection");
      setCorrectionRationale("");
      setCorrectionKey(createProfileCorrectionIdempotencyKey());
      onRefreshLevel();
    } catch (reason) {
      if (reason instanceof LearnerApiError && reason.status === 409) {
        setCorrectionNotice(
          reason.detail === "assessment_expected_version_conflict"
            ? "画像刚刚有了新版本。已为你刷新，请核对后再次提交；刚才的文字仍保留。"
            : "这次说明与已记录内容不一致。请调整说明后再提交，避免重复记录。",
        );
        onRefreshLevel();
      } else if (reason instanceof LearnerApiError && reason.status === 404) {
        setCorrectionNotice("这项评估或证据已不可用。已为你刷新画像，请选择仍可见的项目再提交。");
        onRefreshLevel();
      } else {
        setCorrectionNotice("暂时无法记录。你的文字仍在，可以稍后重试。重复点击不会产生重复记录。");
      }
    } finally {
      setIsCorrectionPending(false);
    }
  };

  return (
    <main className="insight-shell">
      <header className="insight-heading profile-heading">
        <div>
          <h1>学习进度</h1>
          <p>查看阅读记录、已积累的学习证据，以及接下来可以练习的内容。</p>
        </div>
      </header>

      {isLevelPending && !currentLevel ? (
        <section className="profile-load-state" role="status" aria-live="polite">
          <strong>正在整理最新学习画像…</strong>
          <p>训练不受影响，画像会在证据读取完成后出现。</p>
        </section>
      ) : null}

      {levelLoadFailed ? (
        <section className="profile-load-state is-error" role="alert">
          <strong>{currentLevel ? "最新变化暂时没有读到" : "学习画像暂时无法读取"}</strong>
          <p>
            {currentLevel ? "下方仍显示上次读取的画像。" : "训练记录仍安全保存，你可以稍后重试。"}
          </p>
          <button type="button" className="secondary-button" disabled={isLevelPending} onClick={onRefreshLevel}>
            重新读取画像
          </button>
        </section>
      ) : null}

      {currentLevel ? (
        <section
          className={`assessment-status-banner tone-${statusCopy.tone}`}
          aria-label="画像更新状态"
          aria-live="polite"
        >
          <div>
            <span>画像更新状态</span>
            <strong>{statusCopy.title}</strong>
          </div>
          <p>{statusCopy.description}</p>
          {isLevelPending ? <small>正在检查是否有更新…</small> : null}
        </section>
      ) : null}

      {trainingHistoryLoadFailed ? <div className="profile-section-notice" role="status">
        <p>{historySummaryAvailable ? "暂时无法读取最新训练记录，下方显示上次读取的统计。" : "暂时无法读取训练记录。"}</p>
        <button type="button" className="quiet-button" onClick={() => onRefreshTrainingHistory?.()}>重新读取训练记录</button>
      </div> : null}

      <section className="profile-overview profile-metrics" aria-label="近期阅读">
        <article>
          <span>当前阅读阶段</span>
          <strong>{stageLabel}</strong>
        </article>
        <article>
          <span>近 7 天已收尾的阅读</span>
          <strong>{historySummaryAvailable ? `${historySummary.completedLast7Days} 轮` : "待读取"}</strong>
        </article>
        <article>
          <span>未用提示完成的任务</span>
          <strong>{historySummaryAvailable ? `${completedTasks - supportedTasks} 项` : "待读取"}</strong>
        </article>
      </section>

      <section className="profile-overview profile-metrics" aria-label="画像概览">
        <article>
          <span>当前适配水平</span>
          <strong>{levelLabel}</strong>
          <p>
            {currentLevel?.status === "ready"
              ? `${confidenceLabel(currentLevel.confidence_band)} · ${currentLevel.evidence_count} 条可评分证据`
              : currentLevel
                ? "还没有足够证据形成当前档位"
                : "画像读取后显示"}
          </p>
        </article>
        <article>
          <span>证据状态</span>
          <strong>{historySummaryAvailable ? evidenceLevel : "待读取"}</strong>
          {historySummaryAvailable ? <p>已收尾 {sessionCount} 轮，完成 {completedTasks} 项任务。</p> : null}
        </article>
        <article>
          <span>独立完成比例</span>
          <strong>{independence === null ? "待积累" : `${independence}%`}</strong>
          <p>{independence === null ? "完成任务后会显示此项。" : "在已完成任务中，没有使用提示的比例。"}</p>
        </article>
        <article>
          <span>临时迁移任务</span>
          <strong>{temporaryTasksCompleted}</strong>
          <p>用于检验刚学方法能否离开原题使用</p>
        </article>
      </section>

      <section className="assessment-detail-grid" aria-label="评估依据与下一步">
        <article className="profile-dimension-card">
          <p className="step-label">证据摘要</p>
          <h2>
            {availableEvidence.length > 0
              ? `本次画像参考了 ${availableEvidence.length} 条可用证据`
              : evidenceRefs.length > 0 ? "暂无可用证据"
                : isEvidencePending ? "正在读取证据摘要…" : evidenceLoadFailed ? "证据摘要暂时无法读取" : "还没有可展开的证据摘要"}
          </h2>
          {countsByType.length > 0 ? (
            <ul className="evidence-summary-list" role="list">
              {countsByType.map((item) => (
                <li key={item.type}>
                  <strong>{evidenceTypeLabel(item.type)}</strong>
                  <span>{item.count} 条</span>
                </li>
              ))}
            </ul>
          ) : !evidenceRefs.length && !isEvidencePending && !evidenceLoadFailed ? (
            <p className="profile-empty-copy">
              完成有评分的训练后，这里会显示画像参考的作答记录。
            </p>
          ) : null}
          {evidenceLoadFailed ? <div className="profile-section-notice" role="status">
            {evidenceRefs.length ? <p>下方显示上次读取的证据。</p> : null}
            <button type="button" className="quiet-button" onClick={onRefreshLevel}>重新读取证据</button>
          </div> : null}
          {unscoredReadingCount > 0 ? <p className="profile-empty-copy">
            {unscoredReadingCount} 条阅读记录暂无可评分作答。
          </p> : null}
          {otherUnavailableCount > 0 ? <p className="profile-empty-copy">
            {otherUnavailableCount} 条证据当前不可用。
          </p> : null}
          {availableEvidence.slice(0, 4).map((item) => (
            <div className="evidence-summary-row" key={item.reference_id}>
              <span>{evidenceTypeLabel(item.evidence_type)}</span>
              <strong>{evidenceIndependenceLabel(item.independence)}</strong>
              <small>
                {item.seen_before === false ? "新材料 · " : ""}
                {formatSessionDate(item.observed_at)}
              </small>
            </div>
          ))}
        </article>

        <article className="profile-dimension-card next-focus-card">
          <p className="step-label">下一步最值得补充</p>
          <h2>{nextEvidenceTitle(currentLevel?.next_evidence_constraint, missingDimensions)}</h2>
          <ul className="next-evidence-list">
            {nextEvidenceSuggestions(currentLevel?.next_evidence_constraint, missingDimensions).map(
              (suggestion) => (
                <li key={suggestion}>{suggestion}</li>
              ),
            )}
          </ul>
          {onLearn ? <button type="button" className="quiet-button profile-learn-action" onClick={onLearn}>返回学习首页</button> : null}
        </article>
      </section>

      <section
        className="profile-dimension-card assessment-reasons"
        aria-labelledby="change-heading"
      >
        <p className="step-label">变化与原因</p>
        <h2 id="change-heading">这次画像为什么保持或变化</h2>
        {currentLevel?.change_summary ? (
          <div className="change-summary">
            <p>
              整体适配水平：
              {optionalLevelLabel(currentLevel.change_summary.overall_before)} →{" "}
              {optionalLevelLabel(currentLevel.change_summary.overall_after)}
            </p>
            {currentLevel.change_summary.dimension_changes.map((change) => (
              <p key={change.dimension}>
                {dimensionLabel(change.dimension)}：{optionalLevelLabel(change.before)} →{" "}
                {optionalLevelLabel(change.after)}
              </p>
            ))}
          </div>
        ) : null}
        {(currentLevel?.reason_summary ?? []).length > 0 ? (
          <ul>
            {(currentLevel?.reason_summary ?? []).map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : (
          <p className="profile-empty-copy">有新的可解释变化后，这里会用学习语言说明原因。</p>
        )}
      </section>

      {currentLevel?.status === "ready" ? (
        <section className="profile-dimension-card assessment-dimensions" aria-labelledby="assessment-dimensions-heading">
          <h2 id="assessment-dimensions-heading">材料会按这些维度调整</h2>
          <ul>
            <li>
              <strong>阅读理解：</strong>
              {dimensionLevelLabel(currentLevel.dimensions.reading_comprehension)}
            </li>
            <li>
              <strong>词汇：</strong>
              {vocabularyDirectlyMeasured
                ? dimensionLevelLabel(currentLevel.dimensions.vocabulary)
                : "尚无直接练习证据"}
            </li>
            <li>
              <strong>语法：</strong>
              {dimensionLevelLabel(currentLevel.dimensions.grammar)}
            </li>
          </ul>
        </section>
      ) : null}

      <section
        className="profile-dimension-card assessment-history"
        aria-labelledby="history-heading"
      >
        <div className="assessment-section-heading">
          <div>
            <p className="step-label">历史变化</p>
            <h2 id="history-heading">画像如何随新证据更新</h2>
          </div>
          {history?.total_items ? <span>共 {history.total_items} 次评估</span> : null}
        </div>
        {showHistoryRetry ? <div className="profile-section-notice">
          <p role="status">{isLevelHistoryPending ? "正在读取画像历史…" : failedLevelHistoryPage !== null
            ? historyItems.length ? `暂时无法读取第 ${failedLevelHistoryPage} 页，下方仍显示第 ${historyPage} 页。` : "暂时无法读取画像历史。"
            : "画像历史已更新。"}</p>
          {onLevelHistoryPageChange ? <button type="button" className="quiet-button" aria-disabled={isLevelHistoryPending} onClick={() => {
            if (isLevelHistoryPending) return;
            setHasRetriedHistory(true);
            onLevelHistoryPageChange(failedLevelHistoryPage ?? historyPage);
          }}>{failedLevelHistoryPage !== null ? "重新读取画像历史" : "刷新当前历史页"}</button> : null}
        </div> : null}
        {historyItems.length > 0 ? (
          <ol>
            {historyItems.map((item) => {
              const itemStatus = learnerAssessmentStatusCopy(
                item.assessment_status,
                Boolean(item.overall_level),
              );
              return (
                <li key={item.assessment_id}>
                  <div>
                    <strong>{itemStatus.title}</strong>
                    <span>{formatSessionDate(item.completed_at ?? item.updated_at)}</span>
                  </div>
                  <p>
                    {item.overall_level
                      ? `${adaptationLevelLabel(item.overall_level)} · ${item.confidence_band ? confidenceLabel(item.confidence_band) : "置信度待确认"}`
                      : itemStatus.description}
                  </p>
                  {item.change_summary ? (
                    <small>
                      整体：
                      {optionalLevelLabel(item.change_summary.overall_before)} →{" "}
                      {optionalLevelLabel(item.change_summary.overall_after)}
                    </small>
                  ) : null}
                </li>
              );
            })}
          </ol>
        ) : !showHistoryRetry ? (
          <p className="profile-empty-copy" role="status">
            {isLevelHistoryPending
              ? "正在读取历史变化…"
              : "还没有历史评估。继续正常训练即可积累第一条记录。"}
          </p>
        ) : null}
        {historyPageCount > 1 && onLevelHistoryPageChange ? (
          <nav className="assessment-history-pagination" aria-label="画像历史分页">
            <button type="button" className="quiet-button" aria-disabled={isLevelHistoryPending || historyPage <= 1} onClick={() => {
              if (!isLevelHistoryPending && historyPage > 1) onLevelHistoryPageChange(historyPage - 1);
            }}>上一页</button>
            <p role="status">{isLevelHistoryPending && !showHistoryRetry ? "正在读取画像历史…" : `第 ${historyPage} / ${historyPageCount} 页`}</p>
            <button type="button" className="quiet-button" aria-disabled={isLevelHistoryPending || historyPage >= historyPageCount} onClick={() => {
              if (!isLevelHistoryPending && historyPage < historyPageCount) onLevelHistoryPageChange(historyPage + 1);
            }}>下一页</button>
          </nav>
        ) : null}
      </section>

      <section
        className="profile-dimension-card correction-card"
        aria-labelledby="correction-heading"
      >
        <p className="step-label">质疑或纠正</p>
        <h2 id="correction-heading">有一项与你的实际情况不符？</h2>
        <p>
          你的说明会作为一条新事实追加记录，并进入同一画像核对流程；它不会覆盖历史，也不会立刻改档。
        </p>
        {correctionAvailable ? (
          <form onSubmit={submitCorrection} aria-busy={correctionLocked}>
            <label htmlFor="profile-correction-target">要核对的内容</label>
            <Select
              id="profile-correction-target"
              disabled={correctionLocked}
              value={correctionTarget}
              onChange={(event) => updateCorrectionDraft(event.target.value, correctionRationale)}
            >
              <option value="projection">当前整体适配水平</option>
              {evidenceTargetUnavailable ? <option value={correctionTarget} disabled>原证据已不可用，请重新选择</option> : null}
              {(["reading_comprehension", "vocabulary", "grammar"] as const).map((dimension) => (
                <option key={dimension} value={`dimension:${dimension}`}>
                  {dimensionLabel(dimension)}维度
                </option>
              ))}
              {evidenceRefs.map((item, index) => (
                <option key={item.reference_id} value={`evidence:${item.reference_id}`}>
                  证据 {index + 1}：{isUnscoredReading(item) ? "阅读记录 · 暂无可评分作答"
                    : item.availability === "available" ? evidenceTypeLabel(item.evidence_type) : "当前不可用"}（
                  {formatSessionDate(item.observed_at)}）
                </option>
              ))}
            </Select>
            <label htmlFor="profile-correction-rationale">请说明哪里不符合实际</label>
            <textarea
              id="profile-correction-rationale"
              value={correctionRationale}
              rows={4}
              disabled={correctionLocked}
              minLength={1}
              maxLength={1000}
              required
              onChange={(event) => updateCorrectionDraft(correctionTarget, event.target.value)}
            />
            <div className="correction-actions">
              <small>{correctionRationale.length} / 1000</small>
              <button
                type="submit"
                className="primary-button"
                disabled={correctionLocked || evidenceTargetUnavailable || correctionRationale.trim().length === 0}
              >
                {isCorrectionPending ? "正在记录…" : "提交说明并重新核对"}
              </button>
            </div>
          </form>
        ) : (
          <p className="profile-empty-copy">
            形成第一条可追溯画像后，就可以在这里针对具体判断提交说明。
          </p>
        )}
        {correctionNotice ? (
          <p
            ref={correctionStatusRef}
            className="correction-notice"
            role="status"
            aria-live="polite"
            tabIndex={-1}
          >
            {correctionNotice}
          </p>
        ) : null}
      </section>

    </main>
  );
}
