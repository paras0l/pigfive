import { MoonStars, SunHorizon } from "@phosphor-icons/react";
import { HintButton } from "../ui/control-hint";
import { ReadingHistoryList } from "./reading-history-list";

import type { PersonalizedTrainingMaterial, TrainingHistoryPage } from "../api/api";
import type { LearnerWorkspaceView } from "../api/contracts";
import type { CompletedSessionRecord } from "../../features/account/experience-storage";
import type { ThemeCollectorMode } from "../theme/contracts";
import { TrainingTaskQueue, type MaterialGenerationConnection } from "../../features/materials/training-task-queue";
import type { useArticleImportDraft, useMaterialGenerationDraft } from "../../features/materials/use-material-drafts";
import { useTrainingMaterialCatalog } from "../../features/materials/use-training-material-catalog";
import type { MaterialQueueActions } from "../../features/materials/use-training-material-queue";
import {
  difficultyLabel,
  recommendationFor,
  TRAINING_STAGE_LABELS,
} from "../../features/progress/learning-experience-display";

export interface LearningHomeProps {
  trainingHistory: TrainingHistoryPage;
  latestCompletedSession: CompletedSessionRecord | null;
  isHistoryPending: boolean;
  historyLoadFailed: boolean;
  onHistoryPageChange: (page: number) => void;
  isPending: boolean;
  resumableWorkspace: LearnerWorkspaceView | null;
  hasCachedWorkspace: boolean;
  trainingMaterials: PersonalizedTrainingMaterial[];
  generationDraft: ReturnType<typeof useMaterialGenerationDraft>;
  articleImportDraft: ReturnType<typeof useArticleImportDraft>;
  refreshTrainingMaterials: () => void;
  syncedContextCount: number;
  hasImportedVocabulary: boolean;
  obsidianConnection: MaterialGenerationConnection;
  onRetryObsidianStatus: () => void;
  materialQueueActions: MaterialQueueActions;
  requestedMaterialId?: string;
  onRequestedMaterialFocused?: () => void;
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
  trainingHistory,
  latestCompletedSession,
  isHistoryPending,
  historyLoadFailed,
  onHistoryPageChange,
  isPending,
  resumableWorkspace,
  hasCachedWorkspace,
  trainingMaterials,
  generationDraft,
  articleImportDraft,
  refreshTrainingMaterials,
  syncedContextCount,
  hasImportedVocabulary,
  obsidianConnection,
  onRetryObsidianStatus,
  materialQueueActions,
  requestedMaterialId,
  onRequestedMaterialFocused,
  onResume,
  onContinueSession,
  onStartReading,
  onConfigureObsidian,
  onOpenTrainingMaterial,
  onOpenProfile,
  collectorMode,
  onCollectorModeChange,
}: LearningHomeProps) {
  const materialCatalog = useTrainingMaterialCatalog(trainingMaterials, requestedMaterialId);
  const sessions = trainingHistory.items;
  const latest = latestCompletedSession;
  const hasResumableTask = hasCachedWorkspace || Boolean(resumableWorkspace);
  const currentReading = hasCachedWorkspace ? null : resumableWorkspace;
  const resumableStage = currentReading
    ? TRAINING_STAGE_LABELS[currentReading.run.stage]
    : null;
  const resumableTitle = currentReading?.material?.title.trim();
  const resumeLocation = resumableTitle ? `《${resumableTitle}》` : (resumableStage ?? "当前阅读");
  const savedAnnotations = currentReading?.task?.annotation_count ?? 0;
  const lastDifficulty = difficultyLabel(latest?.difficultyRating ?? null);
  const heroDetails = hasResumableTask
    ? [resumableStage, savedAnnotations > 0 ? `已保存 ${savedAnnotations} 条标注` : null]
    : latest
      ? [lastDifficulty ? `上次反馈${lastDifficulty}` : null]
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
          {hasCachedWorkspace ? <p className="home-hero-description">阅读进度已保留。</p>
            : resumableWorkspace && !resumableTitle ? <p className="home-hero-description">上次停在{resumeLocation}。</p>
            : !hasResumableTask && latest ? <p className="home-hero-description">{recommendationFor(latest.difficultyRating)}</p>
            : null}
          {heroDetails.some(Boolean) ? (
            <ul className="home-hero-details" role="list">
              {heroDetails.map((detail) => detail ? <li key={detail}>{detail}</li> : null)}
            </ul>
          ) : null}
          <HintButton
            className="primary-button strong-action"
            type="button"
            hint={hasResumableTask ? "已提交的进度会随账号恢复。" : undefined}
            onClick={openSystemTask}
            disabled={isPending}
          >
            {isPending ? "正在打开阅读…" : hasResumableTask ? "继续阅读" : "开始阅读"}
          </HintButton>
        </div>
      </section>

      <TrainingTaskQueue
        materials={trainingMaterials}
        catalog={materialCatalog}
        generationDraft={generationDraft}
        importDraft={articleImportDraft}
        onRefresh={refreshTrainingMaterials}
        syncedContextCount={syncedContextCount}
        hasImportedVocabulary={hasImportedVocabulary}
        obsidianConnection={obsidianConnection}
        onRetryObsidianStatus={onRetryObsidianStatus}
        actions={materialQueueActions}
        requestedMaterialId={requestedMaterialId}
        onRequestedMaterialFocused={onRequestedMaterialFocused}
        systemPending={isPending}
        systemTask={{
          title: hasResumableTask
            ? (resumableWorkspace?.material?.title ?? "继续上次阅读")
            : "推荐文章",
          actionLabel: hasResumableTask ? "继续读这篇" : "打开推荐文章",
          statusLabel: hasResumableTask ? "进行中" : "可阅读",
        }}
        onConfigureObsidian={onConfigureObsidian}
        onOpenSystemTask={openSystemTask}
        onOpenMaterial={onOpenTrainingMaterial}
      />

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
          <ReadingHistoryList sessions={sessions} />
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
        <SunHorizon size={15} weight={mode === "day" ? "fill" : "regular"} aria-hidden="true" />
        白昼
      </button>
      <button type="button" aria-pressed={mode === "night"} onClick={() => onChange("night")}>
        <MoonStars size={15} weight={mode === "night" ? "fill" : "regular"} aria-hidden="true" />
        月夜
      </button>
    </div>
  );
}
