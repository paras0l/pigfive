import { CalendarDots, ChartLineUp, MoonStars, Sparkle, SunHorizon } from "@phosphor-icons/react";

import type { PersonalizedTrainingMaterial, TrainingHistoryPage } from "../api/api";
import type { LearnerWorkspaceView } from "../api/contracts";
import type { CompletedSessionRecord } from "../../features/account/experience-storage";
import type { ThemeCollectorMode } from "../theme/contracts";
import { TrainingTaskQueue } from "../../features/materials/training-task-queue";
import type { useArticleImportDraft } from "../../features/materials/use-material-drafts";
import type { MaterialQueueActions, MaterialQueueLoadState } from "../../features/materials/use-training-material-queue";
import {
  difficultyLabel,
  formatSessionDate,
  recommendationFor,
  TRAINING_STAGE_LABELS,
} from "../../features/progress/learning-experience-display";

export interface LearningHomeProps {
  temporaryTasksCompleted: number;
  trainingHistory: TrainingHistoryPage;
  latestCompletedSession: CompletedSessionRecord | null;
  isHistoryPending: boolean;
  historyLoadFailed: boolean;
  onHistoryPageChange: (page: number) => void;
  isPending: boolean;
  resumableWorkspace: LearnerWorkspaceView | null;
  hasCachedWorkspace: boolean;
  trainingMaterials: PersonalizedTrainingMaterial[];
  articleImportDraft: ReturnType<typeof useArticleImportDraft>;
  materialQueueLoadState: MaterialQueueLoadState;
  isMaterialQueueRefreshing: boolean;
  refreshTrainingMaterials: () => void;
  syncedContextCount: number;
  obsidianConfigurationChecked: boolean;
  obsidianConfigured: boolean;
  materialQueueActions: MaterialQueueActions;
  onResume: () => void;
  onContinueSession: (session: CompletedSessionRecord) => void;
  onStartReading: () => void;
  onConfigureObsidian: () => void;
  onOpenTrainingMaterial: (material: PersonalizedTrainingMaterial) => void;
  onOpenProfile: () => void;
  collectorMode: ThemeCollectorMode;
  onCollectorModeChange: (mode: ThemeCollectorMode) => void;
}

export function LearningHome({
  temporaryTasksCompleted,
  trainingHistory,
  latestCompletedSession,
  isHistoryPending,
  historyLoadFailed,
  onHistoryPageChange,
  isPending,
  resumableWorkspace,
  hasCachedWorkspace,
  trainingMaterials,
  articleImportDraft,
  materialQueueLoadState,
  isMaterialQueueRefreshing,
  refreshTrainingMaterials,
  syncedContextCount,
  obsidianConfigurationChecked,
  obsidianConfigured,
  materialQueueActions,
  onResume,
  onContinueSession,
  onStartReading,
  onConfigureObsidian,
  onOpenTrainingMaterial,
  onOpenProfile,
  collectorMode,
  onCollectorModeChange,
}: LearningHomeProps) {
  const sessions = trainingHistory.items;
  const latest = latestCompletedSession;
  const hasHistorySummary = !historyLoadFailed && !isHistoryPending;
  const independentSessions = trainingHistory.summary.independentSessions;
  const hasResumableTask = hasCachedWorkspace || Boolean(resumableWorkspace);
  const currentReading = hasCachedWorkspace ? null : resumableWorkspace;
  const resumableStage = currentReading
    ? TRAINING_STAGE_LABELS[currentReading.run.stage]
    : null;
  const resumableTitle = currentReading?.material?.title.trim();
  const resumeLocation = resumableTitle ? `《${resumableTitle}》` : (resumableStage ?? "当前阅读");
  const savedAnnotations = currentReading?.task?.annotation_count ?? 0;
  const recentReadings = trainingHistory.summary.completedLast7Days;
  const heroDetails = hasResumableTask
    ? [resumableStage, savedAnnotations > 0 ? `已保存 ${savedAnnotations} 条标注` : null]
    : latest
      ? [
          latest.difficultyRating ? difficultyLabel(latest.difficultyRating) : null,
          hasHistorySummary && recentReadings > 0 ? `近 7 天已收尾 ${recentReadings} 次` : null,
        ]
      : ["阅读文章", "标注原文", "回顾理解"];
  const openSystemTask = () =>
    hasResumableTask ? onResume() : latest ? onContinueSession(latest) : onStartReading();

  return (
    <main className="home-shell">
      <header className="home-topbar" data-ui-anchor="workspace-header">
        <div>
          <h1 className="learning-brand-title learning-page-title">语境实验室</h1>
        </div>
        <div className="home-topbar-actions">
          <CollectorModeSwitch mode={collectorMode} onChange={onCollectorModeChange} />
          <button type="button" className="quiet-button" onClick={onOpenProfile}>
            查看学习进度
          </button>
        </div>
      </header>

      <section className="home-hero" aria-labelledby="next-session-title" data-ui-anchor="hero">
        <span data-theme-slot="hero-art" aria-hidden="true" />
        <span data-theme-slot="hero-trail" aria-hidden="true" />
        <span data-theme-slot="hero-sparkle" aria-hidden="true" />
        <div data-ui-anchor="hero-copy">
          <h2 id="next-session-title">
            {hasResumableTask
              ? "继续上次阅读"
              : latest
                ? "开始下一篇阅读"
                : "从一篇英文文章开始"}
          </h2>
          {resumableTitle ? <p className="home-hero-article-title" lang="en">{resumableTitle}</p> : null}
          <p className="home-hero-description">
            {hasCachedWorkspace
              ? "阅读进度已保留，可以重新打开文章。"
              : resumableWorkspace
                ? (
                    <>
                      <span className={resumableTitle || resumableStage ? "home-hero-inline-title" : undefined}>
                        {`上次停在${resumeLocation}，`}
                      </span>
                      已提交的进度会随账号恢复。
                    </>
                  )
                : latest
                  ? recommendationFor(latest.difficultyRating)
                  : "在文章语境中积累词汇、理解句子，并按需练习阅读理解。"}
          </p>
          {heroDetails.some(Boolean) ? (
            <ul className="home-hero-details" role="list">
              {heroDetails.map((detail) => detail ? <li key={detail}>{detail}</li> : null)}
            </ul>
          ) : null}
          <button
            className="primary-button strong-action"
            type="button"
            onClick={openSystemTask}
            disabled={isPending}
          >
            {isPending ? "正在打开阅读…" : hasResumableTask ? "继续阅读" : "开始阅读"}
          </button>
        </div>
      </section>

      <TrainingTaskQueue
        materials={trainingMaterials}
        importDraft={articleImportDraft}
        loadState={materialQueueLoadState}
        isRefreshing={isMaterialQueueRefreshing}
        onRefresh={refreshTrainingMaterials}
        syncedContextCount={syncedContextCount}
        obsidianConfigurationChecked={obsidianConfigurationChecked}
        obsidianConfigured={obsidianConfigured}
        actions={materialQueueActions}
        systemPending={isPending}
        systemTask={{
          title: hasResumableTask
            ? (resumableWorkspace?.material?.title ?? "继续上次阅读")
            : "推荐文章",
          description: hasResumableTask
            ? "可以从原位置继续。"
            : "阅读一篇英文文章，按需使用标注和提示。",
          actionLabel: hasResumableTask ? "继续读这篇" : "打开推荐文章",
          statusLabel: hasResumableTask ? "进行中" : "可阅读",
        }}
        onConfigureObsidian={onConfigureObsidian}
        onOpenSystemTask={openSystemTask}
        onOpenMaterial={onOpenTrainingMaterial}
      />

      <section className="home-grid" data-ui-anchor="primary-actions">
        <article className="weekly-card">
          <CalendarDots className="home-card-icon" size={28} weight="duotone" aria-hidden="true" />
          <div className="weekly-heading">
            <h2>近 7 天阅读</h2>
          </div>
          <div className="evidence-numbers">
            <span>
              <strong>{hasHistorySummary ? trainingHistory.summary.completedLast7Days : "—"}</strong>
              次已收尾
            </span>
          </div>
        </article>
        <article className="evidence-card">
          <ChartLineUp className="home-card-icon" size={28} weight="duotone" aria-hidden="true" />
          <h2 className="step-label">阅读记录</h2>
          <div className="evidence-numbers">
            <span>
              <strong>{hasHistorySummary ? trainingHistory.summary.completedSessions : "—"}</strong>
              次已收尾
            </span>
            <span>
              <strong>{hasHistorySummary ? independentSessions : "—"}</strong>次全程独立
            </span>
          </div>
        </article>
        <article className="intelligence-card">
          <Sparkle className="home-card-icon" size={28} weight="duotone" aria-hidden="true" />
          <h2 className="step-label">辅助练习</h2>
          <div className="evidence-numbers">
            <span>
              <strong>{temporaryTasksCompleted}</strong>次临时练习
            </span>
          </div>
        </article>
      </section>

      <section className="history-section" aria-labelledby="history-title">
        <span data-theme-slot="history-easter-egg" aria-hidden="true" />
        <div className="section-heading"><h2 id="history-title">最近阅读</h2></div>
        {historyLoadFailed ? (
          <div className="empty-history">
            <p role="status">阅读记录暂时无法读取。</p>
            <button
              className="quiet-button"
              type="button"
              onClick={() => onHistoryPageChange(trainingHistory.page)}
            >
              重新读取
            </button>
          </div>
        ) : null}
        {sessions.length > 0 ? (
          <div className="history-list">
            {sessions.slice(0, 5).map((session, index) => (
              <article key={session.workflowRunId}>
                <span className="history-index">
                  {String(
                    trainingHistory.totalItems -
                      (trainingHistory.page - 1) * trainingHistory.pageSize -
                      index,
                  ).padStart(2, "0")}
                </span>
                <div>
                  <h3>
                    阅读练习
                  </h3>
                  <p>
                    {formatSessionDate(session.completedAt)} ·{" "}
                    {difficultyLabel(session.difficultyRating)}
                  </p>
                </div>
                <div className="history-evidence">
                  <span>{session.completedTaskCount} 个任务</span>
                  <span>
                    {session.completedTaskCount === 0
                      ? "无完整作答"
                      : session.supportedTaskCount > 0
                        ? `${session.supportedTaskCount} 个任务用过帮助`
                        : "完整作答未用提示"}
                  </span>
                </div>
              </article>
            ))}
          </div>
        ) : !historyLoadFailed ? (
          <div className="empty-history">
            {isHistoryPending
              ? "正在读取阅读记录…"
              : "结束一篇阅读后，这里会显示作答和难度反馈。"}
          </div>
        ) : null}
        {trainingHistory.totalPages > 1 ? (
          <nav className="history-pagination" aria-label="最近阅读分页">
            <button
              type="button"
              disabled={trainingHistory.page <= 1 || isHistoryPending}
              onClick={() => onHistoryPageChange(trainingHistory.page - 1)}
            >
              上一页
            </button>
            <span>
              第 {trainingHistory.page} / {trainingHistory.totalPages} 页
            </span>
            <button
              type="button"
              disabled={trainingHistory.page >= trainingHistory.totalPages || isHistoryPending}
              onClick={() => onHistoryPageChange(trainingHistory.page + 1)}
            >
              下一页
            </button>
          </nav>
        ) : null}
      </section>
    </main>
  );
}

export function CollectorModeSwitch({
  mode,
  onChange,
}: {
  mode: ThemeCollectorMode;
  onChange: (mode: ThemeCollectorMode) => void;
}) {
  return (
    <div className="collector-mode-switch" role="group" aria-label="典藏昼夜模式">
      <button type="button" aria-pressed={mode === "day"} onClick={() => onChange("day")}>
        <SunHorizon size={15} weight={mode === "day" ? "fill" : "regular"} />
        白昼
      </button>
      <button type="button" aria-pressed={mode === "night"} onClick={() => onChange("night")}>
        <MoonStars size={15} weight={mode === "night" ? "fill" : "regular"} />
        月夜
      </button>
    </div>
  );
}
