"use client";

import { useState, type Dispatch, type SetStateAction } from "react";
import {
  openLearningAsset,
  type AssessmentEvidence,
  type CurrentLevel,
  type KnowledgeVaultStatus,
  type ObsidianPluginSyncStatus,
  type PersonalizedTrainingMaterial,
  type TrainingHistoryPage,
} from "../api/api";
import type { LearnerIdentity } from "../../features/account/auth-api";
import type { LearnerTaskView, LearnerWorkspaceView } from "../api/contracts";
import type {
  CompletedSessionRecord,
  LearnerPreferences,
} from "../../features/account/experience-storage";
import type {
  LearningAsset,
  LearningAssetInput,
  LearningAssetsState,
  VocabularyImportResult,
} from "../../features/materials/learning-assets-storage";
import { VOCABULARY_IMPORT_SOURCE } from "../../features/materials/learning-assets-storage";
import type { MaterialQueueActions } from "../../features/materials/use-training-material-queue";
import { useMaterialGenerationDraft, type useArticleImportDraft, type useLearningAssetDraft } from "../../features/materials/use-material-drafts";
import type { MaterialGenerationConnection } from "../../features/materials/training-task-queue";
import type { useAssetStarActions } from "../../features/materials/use-asset-star-actions";
import type { useLevelAssessmentHistory } from "../../features/progress/use-level-assessment-history";
import type { ThemeCollectorMode } from "../theme/contracts";
import type { ThemeId } from "../theme/registry";
import { CompletionPanel } from "./learning-experience-overlays";
import { LearningAssetsPanel } from "../../features/materials/learning-assets-panel";
import { StudyTopics } from "../../features/materials/study-topics";
import { AssessmentProgress } from "../../features/learner-assessment/progress";
import { AssessmentReview } from "../../features/learner-assessment/review";
import { LearningHome } from "./learning-home";
import { LearnerProfilePanel } from "../../features/progress/learner-profile-panel";
import { LearningWorkspace } from "../../features/reading/learning-workspace";
import { PreferencesPanel, type PreferencesEditorState } from "../../features/account/preferences-panel";
import type { PreferencesLoadState } from "../../features/account/use-account-preferences";
import type { LearningSurface } from "./learning-experience-shell";

interface LearningSurfaceContentProps {
  surface: LearningSurface;
  temporaryTasksCompleted: number;
  learningAssets: LearningAssetsState;
  assetDraft: ReturnType<typeof useLearningAssetDraft>;
  assetStarActions: ReturnType<typeof useAssetStarActions>;
  assetsPending: boolean;
  assetsLoadFailed: boolean;
  captureLearningAsset: (input: LearningAssetInput) => void;
  saveLearningAsset: (input: LearningAssetInput) => Promise<LearningAsset>;
  saveVocabularyImport: (words: string[]) => Promise<VocabularyImportResult>;
  setError: (message: string | null) => void;
  errorMessage: (reason: unknown) => string;
  vaultStatus: KnowledgeVaultStatus | null;
  refreshVaultStatus: () => Promise<boolean>;
  refreshLearningAssets: () => void;
  pluginSyncStatus: ObsidianPluginSyncStatus | null;
  refreshPluginStatus: () => void;
  syncPending: boolean;
  syncLoadFailed: boolean;
  configureObsidianRequested: boolean;
  setConfigureObsidianRequested: (value: boolean) => void;
  currentLevel: CurrentLevel | null;
  levelEvidence: AssessmentEvidence | null;
  evidenceLoadFailed: boolean;
  isEvidencePending: boolean;
  levelHistory: ReturnType<typeof useLevelAssessmentHistory>;
  trainingHistory: TrainingHistoryPage;
  isLevelPending: boolean;
  levelLoadFailed: boolean;
  setSurface: (surface: LearningSurface) => void;
  setLevelRefreshSequence: Dispatch<SetStateAction<number>>;
  identity: LearnerIdentity;
  savePreferences: (changes: Partial<LearnerPreferences>) => Promise<void>;
  setPreviewTheme: (theme: ThemeId | null) => void;
  isPending: boolean;
  preferencesLoadState: PreferencesLoadState;
  reloadPreferences: () => void;
  collectorMode: ThemeCollectorMode;
  workspace: LearnerWorkspaceView | null;
  startedWorkspaceState?: "loading" | "error";
  retryStartedWorkspace: () => void;
  startNextReading: (previous: { workflowRunId: string; runVersion: number }) => void;
  returnHome: () => void;
  replaceWorkspace: (workspace: LearnerWorkspaceView) => void;
  replaceTask: (task: LearnerTaskView) => void;
  reportError: (message: string | null) => void;
  completeTemporaryTask: () => void;
  latestCompletedSession: CompletedSessionRecord | null;
  isHistoryPending: boolean;
  historyLoadFailed: boolean;
  refreshTrainingHistory: (page?: number) => void;
  resumeTraining: () => void;
  startRecommendedReading: () => void;
  trainingMaterials: PersonalizedTrainingMaterial[];
  articleImportDraft: ReturnType<typeof useArticleImportDraft>;
  refreshTrainingMaterials: () => void;
  materialQueueActions: MaterialQueueActions;
  startPersonalizedMaterial: (material: Pick<PersonalizedTrainingMaterial, "material_id">) => void;
  changeCollectorMode: (mode: ThemeCollectorMode) => void;
  savedPreferences: LearnerPreferences;
}

function materialGenerationConnection(
  status: ObsidianPluginSyncStatus | null,
  pending: boolean,
  failed: boolean,
): MaterialGenerationConnection {
  if (pending) return "checking";
  if (!status || failed) return "unavailable";
  const connected = status.connection_state === "active" || (!status.connection_state && status.last_synced_at);
  return connected ? "connected" : "needs-setup";
}

export function LearningSurfaceContent(props: LearningSurfaceContentProps) {
  const {
    surface,
    temporaryTasksCompleted,
    learningAssets,
    assetDraft,
    assetStarActions,
    assetsPending,
    assetsLoadFailed,
    captureLearningAsset,
    saveLearningAsset,
    saveVocabularyImport,
    setError,
    errorMessage,
    vaultStatus,
    refreshVaultStatus,
    refreshLearningAssets,
    pluginSyncStatus,
    refreshPluginStatus,
    syncPending,
    syncLoadFailed,
    configureObsidianRequested,
    setConfigureObsidianRequested,
    currentLevel,
    levelEvidence,
    evidenceLoadFailed,
    isEvidencePending,
    levelHistory,
    trainingHistory,
    isLevelPending,
    levelLoadFailed,
    setSurface,
    setLevelRefreshSequence,
    identity,
    savePreferences,
    setPreviewTheme,
    isPending,
    preferencesLoadState,
    reloadPreferences,
    collectorMode,
    workspace,
    startedWorkspaceState,
    retryStartedWorkspace,
    startNextReading,
    returnHome,
    replaceWorkspace,
    replaceTask,
    reportError,
    completeTemporaryTask,
    latestCompletedSession,
    isHistoryPending,
    historyLoadFailed,
    refreshTrainingHistory,
    resumeTraining,
    startRecommendedReading,
    trainingMaterials,
    articleImportDraft,
    refreshTrainingMaterials,
    materialQueueActions,
    startPersonalizedMaterial,
    changeCollectorMode,
    savedPreferences,
  } = props;
  const generationDraft = useMaterialGenerationDraft();
  const [requestedMaterialId, setRequestedMaterialId] = useState<string>();
  const [preferencesEditor, setPreferencesEditor] = useState<PreferencesEditorState>({
    changes: {},
    saveStatus: "idle",
  });
  let content;
  if (surface === "assets") {
    content = (
      <LearningAssetsPanel
        state={learningAssets}
        assetDraft={assetDraft}
        onAdd={saveLearningAsset}
        onImportVocabulary={saveVocabularyImport}
        starActions={assetStarActions}
        onOpen={(asset) => {
          setError(null);
          if (asset.documentUri) {
            window.open(asset.documentUri, "_blank", "noopener,noreferrer");
            return;
          }
          void openLearningAsset(asset.assetId).catch((reason: unknown) =>
            setError(errorMessage(reason)),
          );
        }}
        vaultStatus={vaultStatus}
        onRefreshVaultStatus={refreshVaultStatus}
        onRefreshAssets={refreshLearningAssets}
        assetsPending={assetsPending}
        assetsLoadFailed={assetsLoadFailed}
        pluginSyncStatus={pluginSyncStatus}
        syncPending={syncPending}
        syncLoadFailed={syncLoadFailed}
        openVaultSetupInitially={configureObsidianRequested}
        onVaultSetupClose={() => setConfigureObsidianRequested(false)}
      />
    );
  } else if (surface === "study-topics") {
    content = (
      <StudyTopics
        onPracticeQueued={refreshTrainingMaterials}
        onViewPractice={(materialId) => {
          setRequestedMaterialId(materialId);
          setSurface("home");
        }}
      />
    );
  } else if (surface === "knowledge-review") {
    content = (
      <AssessmentReview onStart={startPersonalizedMaterial} onProgress={() => setSurface("progress")} />
    );
  } else if (surface === "progress") {
    content = (
      <LearnerProfilePanel
        knowledgeProgress={<AssessmentProgress onStart={startPersonalizedMaterial} onReview={() => setSurface("knowledge-review")} />}
        temporaryTasksCompleted={temporaryTasksCompleted}
        currentLevel={currentLevel}
        evidence={levelEvidence}
        evidenceLoadFailed={evidenceLoadFailed}
        isEvidencePending={isEvidencePending}
        history={levelHistory.history}
        isLevelHistoryPending={levelHistory.pending}
        failedLevelHistoryPage={levelHistory.failedPage}
        onLevelHistoryPageChange={levelHistory.showPage}
        historySummary={trainingHistory.summary}
        trainingHistoryPending={isHistoryPending}
        trainingHistoryLoadFailed={historyLoadFailed}
        onRefreshTrainingHistory={refreshTrainingHistory}
        isLevelPending={isLevelPending}
        levelLoadFailed={levelLoadFailed}
        onRefreshLevel={() => setLevelRefreshSequence((sequence) => sequence + 1)}
      />
    );
  } else if (surface === "preferences") {
    content = preferencesLoadState === "ready" ? (
      <PreferencesPanel
        preferences={savedPreferences}
        inviteCode={identity.invite_code}
        invitedCount={identity.invited_count ?? 0}
        onSave={savePreferences}
        onThemePreview={setPreviewTheme}
        editor={preferencesEditor}
        setEditor={setPreferencesEditor}
      />
    ) : (
      <main className="insight-shell preferences-shell" aria-busy={preferencesLoadState === "loading"}>
        <header className="insight-heading">
          <h1 className="learning-page-title">偏好设置</h1>
        </header>
        {preferencesLoadState === "error" ? (
          <section>
            <p role="alert">暂时无法读取账号偏好。重试后即可继续编辑。</p>
            <button type="button" className="quiet-button" onClick={reloadPreferences}>
              重新读取偏好
            </button>
          </section>
        ) : <p role="status">正在读取账号偏好…</p>}
      </main>
    );
  } else if (startedWorkspaceState && surface === "training") {
    content = (
      <main className="completion-shell" aria-busy={startedWorkspaceState === "loading"}>
        <h1>{startedWorkspaceState === "loading" ? "正在打开阅读" : "阅读已准备好"}</h1>
        {startedWorkspaceState === "error" ? (
          <>
            <p role="alert">暂时无法打开文章。你的阅读位置已保留。</p>
            <div className="completion-actions">
              <button className="quiet-button" type="button" onClick={returnHome}>返回学习首页</button>
              <button className="primary-button strong-action" type="button" onClick={retryStartedWorkspace}>
                重试打开文章
              </button>
            </div>
          </>
        ) : <p role="status">正在加载文章…</p>}
      </main>
    );
  } else if (workspace?.run.lifecycle === "completed" && surface === "training") {
    content = (
      <CompletionPanel
        workspace={workspace}
        onReview={() => setSurface("knowledge-review")}
        isPending={isPending}
        onContinue={() => startNextReading({
          workflowRunId: workspace.run.workflow_run_id,
          runVersion: workspace.run.version,
        })}
        onHome={returnHome}
      />
    );
  } else if (workspace && surface === "training") {
    content = (
      <LearningWorkspace
        key={
          workspace.task
            ? `${workspace.task.task_id}:${workspace.task.current_content_version_id}`
            : workspace.run.stage
        }
        workspace={workspace}
        onWorkspaceChange={replaceWorkspace}
        onTaskChange={replaceTask}
        onError={reportError}
        preferences={savedPreferences}
        onTemporaryTaskComplete={completeTemporaryTask}
        onLearningAssetCapture={captureLearningAsset}
        onSaveReflection={saveLearningAsset}
      />
    );
  } else {
    content = (
      <LearningHome
        trainingHistory={trainingHistory}
        latestCompletedSession={latestCompletedSession}
        isHistoryPending={isHistoryPending}
        historyLoadFailed={historyLoadFailed}
        onHistoryPageChange={refreshTrainingHistory}
        isPending={isPending}
        resumableWorkspace={workspace?.run.lifecycle === "completed" ? null : workspace}
        hasCachedWorkspace={Boolean(startedWorkspaceState)}
        onResume={resumeTraining}
        onContinueSession={startNextReading}
        onStartReading={startRecommendedReading}
        trainingMaterials={trainingMaterials}
        generationDraft={generationDraft}
        articleImportDraft={articleImportDraft}
        refreshTrainingMaterials={refreshTrainingMaterials}
        syncedContextCount={pluginSyncStatus?.synced_context_count ?? 0}
        hasImportedVocabulary={learningAssets.items.some((item) => item.sourceType === VOCABULARY_IMPORT_SOURCE)}
        obsidianConnection={materialGenerationConnection(pluginSyncStatus, syncPending, syncLoadFailed)}
        onRetryObsidianStatus={refreshPluginStatus}
        materialQueueActions={materialQueueActions}
        requestedMaterialId={requestedMaterialId}
        onRequestedMaterialFocused={() => setRequestedMaterialId(undefined)}
        onConfigureObsidian={() => {
          setConfigureObsidianRequested(true);
          setSurface("assets");
        }}
        onOpenTrainingMaterial={startPersonalizedMaterial}
        onOpenProfile={() => {
          setSurface("progress");
        }}
        collectorMode={collectorMode}
        onCollectorModeChange={changeCollectorMode}
      />
    );
  }

  return content;
}
