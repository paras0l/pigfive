"use client";

import { ControlHint } from "../../shared/ui/control-hint";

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

const progressIconPaths = {
  level: "M12 2.75a9.25 9.25 0 1 0 0 18.5 9.25 9.25 0 0 0 0-18.5Zm4.3 4.95-2.95 5.65L7.7 16.3l2.95-5.65Z",
  reading: "M3.5 4v15.5h17M7.5 15v-3.5m5 3.5V7.5m5 7.5V4.5",
  evidence: "M7.5 3.25h12v14h-12zM4 7v13.75h12m-5.5-13h6m-6 3.5h4.25",
  history: "M3 6v4.5h4.5M3.6 10a8.55 8.55 0 1 1 .95 6.35M12 7.5V12l3.5 2.25",
};

function ProgressHeadingIcon({ motif }: { motif: keyof typeof progressIconPaths }) {
  return (
    <svg
      className="progress-heading-icon"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d={progressIconPaths[motif]} />
    </svg>
  );
}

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
}) {
  const [correctionTarget, setCorrectionTarget] = useState("projection");
  const [correctionRationale, setCorrectionRationale] = useState("");
  const [correctionKey, setCorrectionKey] = useState(createProfileCorrectionIdempotencyKey);
  const [isCorrectionPending, setIsCorrectionPending] = useState(false);
  const [correctionNotice, setCorrectionNotice] = useState<string | null>(null);
  const levelHeadingRef = useRef<HTMLHeadingElement>(null);
  const evidenceHeadingRef = useRef<HTMLHeadingElement>(null);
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
  const independentTasks = completedTasks - supportedTasks;
  const independence =
    completedTasks > 0 ? Math.round((independentTasks / completedTasks) * 100) : null;
  const levelLabel = currentLevel?.overall_level
    ? adaptationLevelLabel(currentLevel.overall_level)
    : currentLevel ? "证据不足" : levelLoadFailed ? "暂不可用" : "读取中";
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
    <main className="insight-shell learning-progress">
      <header className="progress-masthead">
        <h1 className="learning-page-title">学习进度</h1>
        <p>当前阶段 · {stageLabel}</p>
      </header>

      <div className="progress-overview">
        <section className="progress-level" aria-labelledby="progress-level-heading">
          <h2 id="progress-level-heading" ref={levelHeadingRef} tabIndex={-1}>
            <ProgressHeadingIcon motif="level" />
            当前适配水平
          </h2>
          <p className="progress-level-value" aria-live="polite">{levelLabel}</p>
          {currentLevel?.status === "ready" ? (
            <p>{confidenceLabel(currentLevel.confidence_band)} · {currentLevel.evidence_count} 条可评分证据</p>
          ) : null}
          {levelLoadFailed ? (
            <div className="progress-level-status is-error">
              <strong role="alert">{currentLevel ? "最新变化暂时没有读到" : "学习画像暂时无法读取"}</strong>
              <p>{currentLevel ? "仍显示上次读取的水平。" : "训练记录已保存，可以重新读取。"}</p>
              <button type="button" className="quiet-button" onClick={() => {
                levelHeadingRef.current?.focus();
                onRefreshLevel();
              }}>重新读取画像</button>
            </div>
          ) : currentLevel ? (
            <div className="progress-level-status" aria-live="polite">
              <strong>{statusCopy.title}</strong>
              <p>{statusCopy.description}</p>
              {isLevelPending ? <small>正在检查是否有更新…</small> : null}
            </div>
          ) : <p role="status">正在读取最新评估。</p>}
        </section>

        <article className="next-focus-card" aria-labelledby="progress-next-heading">
          <p className="progress-note-label">下一步建议</p>
          <h2 id="progress-next-heading">
            {currentLevel ? nextEvidenceTitle(currentLevel.next_evidence_constraint, missingDimensions) : "继续阅读并积累作答"}
          </h2>
          {currentLevel ? (
            <ul className="next-evidence-list">
              {nextEvidenceSuggestions(currentLevel.next_evidence_constraint, missingDimensions).map((suggestion) => (
                <li key={suggestion}>{suggestion}</li>
              ))}
            </ul>
          ) : <p>完成一篇阅读中的作答后，就能为下一次评估积累记录。</p>}
        </article>
      </div>

      <section className="progress-section" aria-labelledby="progress-reading-heading">
        <header className="progress-section-heading">
          <h2 id="progress-reading-heading">
            <ProgressHeadingIcon motif="reading" />
            阅读统计
          </h2>
        </header>
        {trainingHistoryLoadFailed ? <div className="profile-section-notice" role="status">
          <p>{historySummaryAvailable ? "暂时无法读取最新训练记录，下方显示上次读取的统计。" : "暂时无法读取训练记录。"}</p>
          <button type="button" className="quiet-button" onClick={() => onRefreshTrainingHistory?.()}>重新读取训练记录</button>
        </div> : null}
        <dl className="progress-metrics">
          <div>
            <dt>近 7 天已收尾的阅读</dt>
            <dd>
              <strong>{historySummaryAvailable ? <>{historySummary.completedLast7Days} <small>轮</small></> : "—"}</strong>
            </dd>
          </div>
          <div>
            <dt>累计收尾的阅读</dt>
            <dd>{historySummaryAvailable ? (
              <><strong>{sessionCount} <small>轮</small></strong><span>完成 {completedTasks} 项任务</span></>
            ) : "待读取"}</dd>
          </div>
          <div>
            <dt>累计独立作答</dt>
            <dd>{independence === null ? (
              <><strong aria-hidden="true">—</strong><span>{historySummaryAvailable ? "暂无已完成的作答" : "待读取"}</span></>
            ) : (
              <><strong>{independence}<small>%</small></strong><span>{independentTasks} / {completedTasks} 项未使用提示</span></>
            )}</dd>
          </div>
          <div>
            <dt>临时迁移任务</dt>
            <dd>
              <strong>{temporaryTasksCompleted} <small>项</small></strong>
              <span>本浏览器记录</span>
            </dd>
          </div>
        </dl>
      </section>

      <section className="progress-section" aria-labelledby="progress-assessment-heading">
        <header className="progress-section-heading">
          <h2 id="progress-assessment-heading">
            <ProgressHeadingIcon motif="evidence" />
            评估依据
          </h2>
        </header>
        <div className="progress-assessment">
          {currentLevel?.status === "ready" ? (
            <section aria-labelledby="assessment-dimensions-heading">
              <h3 id="assessment-dimensions-heading">分项表现</h3>
              <dl className="progress-facts">
                <div>
                  <dt>阅读理解</dt>
                  <dd>{dimensionLevelLabel(currentLevel.dimensions.reading_comprehension)}</dd>
                </div>
                <div>
                  <dt>词汇</dt>
                  <dd>{vocabularyDirectlyMeasured
                    ? dimensionLevelLabel(currentLevel.dimensions.vocabulary)
                    : "尚无直接练习证据"}</dd>
                </div>
                <div>
                  <dt>语法</dt>
                  <dd>{dimensionLevelLabel(currentLevel.dimensions.grammar)}</dd>
                </div>
              </dl>
            </section>
          ) : null}
          <section aria-labelledby="progress-evidence-heading">
            <h3 id="progress-evidence-heading" ref={evidenceHeadingRef} tabIndex={-1}>
              {availableEvidence.length > 0
                ? `本次画像参考了 ${availableEvidence.length} 条可用证据`
                : evidenceRefs.length > 0 ? "暂无可用证据"
                  : isEvidencePending || (!currentLevel && !levelLoadFailed) ? "正在读取作答证据…"
                    : evidenceLoadFailed || (levelLoadFailed && !currentLevel) ? "作答证据暂时无法读取" : "暂无作答证据"}
            </h3>
            {countsByType.length > 0 ? (
              <dl className="progress-facts progress-evidence-types">
                {countsByType.map((item) => (
                  <div key={item.type}>
                    <dt>{evidenceTypeLabel(item.type)}</dt>
                    <dd>{item.count} 条</dd>
                  </div>
                ))}
              </dl>
            ) : null}
            {evidenceLoadFailed ? <div className="profile-section-notice" role="status">
              {evidenceRefs.length ? <p>此处显示上次读取的证据。</p> : null}
              <button type="button" className="quiet-button" onClick={() => {
                evidenceHeadingRef.current?.focus();
                onRefreshLevel();
              }}>重新读取证据</button>
            </div> : null}
            {unscoredReadingCount > 0 ? <p className="profile-empty-copy">
              {unscoredReadingCount} 条阅读记录暂无可评分作答。
            </p> : null}
            {otherUnavailableCount > 0 ? <p className="profile-empty-copy">
              {otherUnavailableCount} 条证据当前不可用。
            </p> : null}
            {availableEvidence.length > 0 ? (
              <details className="progress-disclosure">
                <summary>查看作答记录{availableEvidence.length > 4 ? "（最近 4 条）" : ""}</summary>
                <ul className="progress-evidence-records" role="list">
                  {availableEvidence.slice(0, 4).map((item) => (
                    <li key={item.reference_id}>
                      <span>{evidenceTypeLabel(item.evidence_type)}</span>
                      <strong>{evidenceIndependenceLabel(item.independence)}</strong>
                      <small>{item.seen_before === false ? "新材料 · " : ""}{formatSessionDate(item.observed_at)}</small>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </section>
          {currentLevel?.change_summary || currentLevel?.reason_summary?.length ? (
            <section aria-labelledby="change-heading">
              <h3 id="change-heading">变化与原因</h3>
              {currentLevel.change_summary ? (
                <dl className="progress-facts">
                  <div>
                    <dt>整体适配水平</dt>
                    <dd>{optionalLevelLabel(currentLevel.change_summary.overall_before)} → {optionalLevelLabel(currentLevel.change_summary.overall_after)}</dd>
                  </div>
                  {currentLevel.change_summary.dimension_changes.map((change) => (
                    <div key={change.dimension}>
                      <dt>{dimensionLabel(change.dimension)}</dt>
                      <dd>{optionalLevelLabel(change.before)} → {optionalLevelLabel(change.after)}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
              {currentLevel.reason_summary?.length ? (
                <ul className="progress-reasons">
                  {currentLevel.reason_summary.map((reason) => <li key={reason}>{reason}</li>)}
                </ul>
              ) : null}
            </section>
          ) : null}
        </div>
      </section>

      <section
        className="progress-section assessment-history"
        aria-labelledby="history-heading"
      >
        <header className="progress-section-heading">
          <h2 id="history-heading">
            <ProgressHeadingIcon motif="history" />
            评估历史
          </h2>
          {history?.total_items ? <p>共 {history.total_items} 次评估</p> : null}
        </header>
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
          <ol role="list">
            {historyItems.map((item) => {
              const itemStatus = learnerAssessmentStatusCopy(
                item.assessment_status,
                Boolean(item.overall_level),
              );
              return (
                <li key={item.assessment_id}>
                  <time dateTime={item.completed_at ?? item.updated_at}>{formatSessionDate(item.completed_at ?? item.updated_at)}</time>
                  <div>
                    <strong>{itemStatus.title}</strong>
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
                  </div>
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

      <details className="progress-section progress-disclosure">
        <summary id="profile-correction-trigger" aria-describedby="profile-correction-hint">
          {correctionAvailable ? "提交画像纠正" : "了解画像纠正"}
        </summary>
        <div className="correction-card">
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
              <div className="pigfive-floating-field">
                <label className="floating-label" htmlFor="profile-correction-rationale">请说明哪里不符合实际</label>
                <textarea
                  id="profile-correction-rationale"
                  placeholder=" "
                  value={correctionRationale}
                  rows={4}
                  disabled={correctionLocked}
                  minLength={1}
                  maxLength={1000}
                  required
                  onChange={(event) => updateCorrectionDraft(correctionTarget, event.target.value)}
                />
              </div>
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
        </div>
      </details>
      <ControlHint id="profile-correction-hint" htmlFor="profile-correction-trigger">你的说明会作为新记录进入画像核对流程。历史记录会保留，不会立即改档。</ControlHint>

    </main>
  );
}
