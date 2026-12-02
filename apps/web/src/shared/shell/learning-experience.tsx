"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useTransition } from "react";

import {
  getResumeWorkspace,
  getCurrentLevel,
  getLevelAssessmentEvidence,
  getLearnerUsage,
  getTrainingHistory,
  getKnowledgeVaultStatus,
  getObsidianPluginSyncStatus,
  LearnerApiError,
  listLearningAssets,
  type KnowledgeVaultStatus,
  type AssessmentEvidence,
  type LearnerUsage,
  type CurrentLevel,
  type ObsidianPluginSyncStatus,
  type TrainingHistoryPage,
} from "../api/api";
import type { LearnerWorkspaceView } from "../api/contracts";
import { clearResumeRunId, loadResumeRunId } from "../../features/reading/draft-storage";
import {
  type CompletedSessionRecord,
  loadTemporaryTasksCompleted,
  recordTemporaryTask,
} from "../../features/account/experience-storage";
import { useAccountPreferences } from "../../features/account/use-account-preferences";
import type { LearnerIdentity } from "../../features/account/auth-api";
import { EMPTY_LEARNING_ASSETS, type LearningAsset } from "../../features/materials/learning-assets-storage";
import { useArticleImportDraft, useLearningAssetDraft } from "../../features/materials/use-material-drafts";
import { useAssetStarActions } from "../../features/materials/use-asset-star-actions";
import { useTrainingMaterialQueue } from "../../features/materials/use-training-material-queue";
import { getThemeDefinition, type ThemeId } from "../theme/registry";
import { LearningExperienceShell, type LearningSurface } from "./learning-experience-shell";
import { LearningSurfaceContent } from "./learning-surface-content";
import { EMPTY_TRAINING_HISTORY } from "./learning-experience-defaults";
import { READING_STAGES } from "../../features/progress/training-stages";
import { useLevelAssessmentHistory } from "../../features/progress/use-level-assessment-history";
import { useLearningExperienceActions, type StartedWorkspace } from "./use-learning-experience-actions";

export { learnerAssessmentStatusCopy } from "../../features/progress/learner-assessment-display";

function errorMessage(error: unknown): string {
  return error instanceof LearnerApiError
    ? error.message
    : "当前步骤暂时不可用。你的本地草稿不会因此被清空。";
}

export function completedStageProgress(stageIndex: number, stageCount: number): number {
  if (stageIndex <= 0) return 0;
  return Math.round((stageIndex / Math.max(stageCount - 1, 1)) * 100);
}

export function LearningExperience({
  identity,
  onLogout,
}: {
  identity: LearnerIdentity;
  onLogout: () => Promise<void>;
}) {
  const [workspace, setWorkspace] = useState<LearnerWorkspaceView | null>(null);
  const [startedWorkspace, setStartedWorkspace] = useState<StartedWorkspace | null>(null);
  const [temporaryTasksCompleted, setTemporaryTasksCompleted] = useState(() =>
    loadTemporaryTasksCompleted(identity.learner_id),
  );
  const completeTemporaryTask = () => {
    setTemporaryTasksCompleted(recordTemporaryTask(identity.learner_id, temporaryTasksCompleted));
  };
  const [learningAssets, setLearningAssets] = useState(() => EMPTY_LEARNING_ASSETS);
  const assetDraft = useLearningAssetDraft();
  const articleImportDraft = useArticleImportDraft();
  const assetStarActions = useAssetStarActions((asset: LearningAsset) => {
    setLearningAssets((current) => ({
      ...current,
      items: current.items.map((item) => item.assetId === asset.assetId && item.version <= asset.version ? asset : item),
    }));
  });
  const [assetsPending, setAssetsPending] = useState(true);
  const [assetsLoadFailed, setAssetsLoadFailed] = useState(false);
  const [vaultStatus, setVaultStatus] = useState<KnowledgeVaultStatus | null>(null);
  const [pluginSyncStatus, setPluginSyncStatus] = useState<ObsidianPluginSyncStatus | null>(null);
  const [syncPending, setSyncPending] = useState(true);
  const [syncLoadFailed, setSyncLoadFailed] = useState(false);
  const assetsRequest = useRef(0);
  const assetCreateRevision = useRef(0);
  const readingAssets = useRef(false);
  const pluginStatusRequest = useRef(0);
  const {
    materials: trainingMaterials,
    actions: materialQueueActions,
    refresh: refreshTrainingMaterials,
    markStarted: markTrainingMaterialStarted,
  } = useTrainingMaterialQueue(identity.learner_id);
  const [trainingHistory, setTrainingHistory] =
    useState<TrainingHistoryPage>(EMPTY_TRAINING_HISTORY);
  const [latestCompletedSession, setLatestCompletedSession] =
    useState<CompletedSessionRecord | null>(null);
  const [isHistoryPending, setIsHistoryPending] = useState(true);
  const [historyLoadFailed, setHistoryLoadFailed] = useState(false);
  const [currentLevel, setCurrentLevel] = useState<CurrentLevel | null>(null);
  const [levelEvidence, setLevelEvidence] = useState<AssessmentEvidence | null>(null);
  const [isLevelPending, setIsLevelPending] = useState(true);
  const [levelLoadFailed, setLevelLoadFailed] = useState(false);
  const [isEvidencePending, setIsEvidencePending] = useState(false);
  const [evidenceLoadFailed, setEvidenceLoadFailed] = useState(false);
  const [levelRefreshSequence, setLevelRefreshSequence] = useState(0);
  const [learnerUsage, setLearnerUsage] = useState<LearnerUsage | null>(null);
  const [configureObsidianRequested, setConfigureObsidianRequested] = useState(false);
  const [requestedSurface, setSurface] = useState<LearningSurface>("home");
  const studyTopicsAvailable = pluginSyncStatus?.connection_state === "active" && !syncLoadFailed;
  const surface = requestedSurface === "study-topics" && !studyTopicsAvailable ? "assets" : requestedSurface;
  const levelHistory = useLevelAssessmentHistory(surface === "progress", levelRefreshSequence);
  const [themeArtbookOpen, setThemeArtbookOpen] = useState(false);
  const [previewTheme, setPreviewTheme] = useState<ThemeId | null>(null);
  const [resumeChecked, setResumeChecked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const contentRef = useRef<HTMLDivElement>(null);
  const lastLocationRef = useRef<string | null>(null);
  const historyRequestRef = useRef(0);
  const themeArtbookTriggerRef = useRef<HTMLButtonElement>(null);
  const reportPreferencesWriteError = useCallback((reason: unknown) => setError(errorMessage(reason)), []);
  const {
    saved: standalonePreferences,
    active: activePreferences,
    loadState: preferencesLoadState,
    reload: reloadPreferences,
    save: savePreferences,
    navCollapsed,
    toggleNavigation,
    changeCollectorMode,
  } = useAccountPreferences(identity.learner_id, reportPreferencesWriteError);

  const visibleStage = surface === "training" ? workspace?.run.stage : null;
  const location = `${surface}:${visibleStage ?? ""}`;
  useLayoutEffect(() => {
    const contentArea = contentRef.current;
    if (!contentArea || lastLocationRef.current === location) return;
    const previousLocation = lastLocationRef.current;
    lastLocationRef.current = location;
    if (previousLocation === null) return;
    contentArea.scrollTop = 0;
    if (window.scrollY > 0) window.scrollTo(0, 0);
    contentArea.focus({ preventScroll: true });
  }, [location, resumeChecked]);

  useEffect(() => {
    let active = true;
    const refreshUsage = () => {
      void getLearnerUsage()
        .then((usage) => {
          if (active) setLearnerUsage(usage);
        })
        .catch(() => undefined);
    };
    refreshUsage();
    const timer = window.setInterval(refreshUsage, 30_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [identity.learner_id]);

  useEffect(() => {
    let active = true;
    const workflowRunId = loadResumeRunId(identity.learner_id);
    if (!workflowRunId) {
      queueMicrotask(() => {
        if (active) setResumeChecked(true);
      });
      return () => {
        active = false;
      };
    }
    void getResumeWorkspace(workflowRunId)
      .then((value) => {
        if (!active) return;
        if (value.available && value.workspace) {
          setWorkspace(value.workspace);
        } else {
          clearResumeRunId(identity.learner_id);
        }
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof LearnerApiError && reason.status === 404) {
          clearResumeRunId(identity.learner_id);
          return;
        }
        setStartedWorkspace({ runId: workflowRunId, state: "error" });
        setSurface("training");
      })
      .finally(() => {
        if (active) setResumeChecked(true);
      });
    return () => {
      active = false;
    };
  }, [identity.learner_id]);

  const refreshVaultStatus = useCallback(() => getKnowledgeVaultStatus().then(
    (status) => {
      setVaultStatus(status);
      return true;
    },
    () => false,
  ), []);

  const readAssets = useCallback(() => {
    const request = ++assetsRequest.current;
    const creationAtStart = assetCreateRevision.current;
    readingAssets.current = true;
    return listLearningAssets()
      .then((assets) => {
        if (request !== assetsRequest.current || creationAtStart !== assetCreateRevision.current) return;
        setLearningAssets((current) => {
          const currentById = new Map(current.items.map((item) => [item.assetId, item]));
          return {
            ...assets,
            items: assets.items.map((item) => {
              const latest = currentById.get(item.assetId);
              return latest && latest.version > item.version ? latest : item;
            }),
          };
        });
        setAssetsLoadFailed(false);
      })
      .catch(() => {
        if (request === assetsRequest.current) setAssetsLoadFailed(true);
      })
      .finally(() => {
        if (request === assetsRequest.current) {
          readingAssets.current = false;
          setAssetsPending(false);
        }
      });
  }, []);

  const readPluginStatus = useCallback(() => {
    const request = ++pluginStatusRequest.current;
    return getObsidianPluginSyncStatus()
      .then((status) => {
        if (request !== pluginStatusRequest.current) return;
        setPluginSyncStatus(status);
        setSyncLoadFailed(false);
        if (status?.connection_state !== "active") {
          setSurface((current) => current === "study-topics" ? "assets" : current);
        }
      })
      .catch(() => {
        if (request !== pluginStatusRequest.current) return;
        setPluginSyncStatus(null);
        setSyncLoadFailed(true);
        setSurface((current) => current === "study-topics" ? "assets" : current);
      })
      .finally(() => {
        if (request === pluginStatusRequest.current) setSyncPending(false);
      });
  }, []);

  const refreshPluginStatus = useCallback(() => {
    setSyncPending(true);
    setSyncLoadFailed(false);
    void readPluginStatus();
  }, [readPluginStatus]);

  const refreshLearningAssets = useCallback(() => {
    if (readingAssets.current) return;
    setAssetsPending(true);
    void readAssets();
    refreshPluginStatus();
    void refreshVaultStatus();
  }, [readAssets, refreshPluginStatus, refreshVaultStatus]);

  useEffect(() => {
    if (surface !== "assets") return;
    const refresh = () => {
      if (!readingAssets.current) void readAssets();
    };
    void readAssets();
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [readAssets, surface]);

  const readTrainingHistory = useCallback((page: number) => {
    const request = ++historyRequestRef.current;
    void getTrainingHistory(page)
      .then((history) => {
        if (historyRequestRef.current !== request) return;
        setTrainingHistory(history);
        if (page === 1) setLatestCompletedSession(history.items[0] ?? null);
        setHistoryLoadFailed(false);
      })
      .catch(() => {
        if (historyRequestRef.current === request) setHistoryLoadFailed(true);
      })
      .finally(() => {
        if (historyRequestRef.current === request) setIsHistoryPending(false);
      });
  }, []);

  const refreshTrainingHistory = useCallback((page = 1) => {
    setIsHistoryPending(true);
    setHistoryLoadFailed(false);
    readTrainingHistory(page);
  }, [readTrainingHistory]);

  useEffect(() => {
    void readAssets();
    void refreshVaultStatus();
    return () => {
      assetsRequest.current += 1;
    };
  }, [identity.learner_id, readAssets, refreshVaultStatus]);

  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible") void readPluginStatus();
    };
    void readPluginStatus();
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      pluginStatusRequest.current += 1;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [identity.learner_id, readPluginStatus]);

  useEffect(() => {
    readTrainingHistory(1);
    return () => {
      historyRequestRef.current += 1;
    };
  }, [identity.learner_id, readTrainingHistory]);

  useEffect(() => {
    if (surface !== "progress") return;
    let active = true;
    queueMicrotask(() => {
      if (!active) return;
      setIsLevelPending(true);
      setLevelLoadFailed(false);
      setEvidenceLoadFailed(false);
    });
    void getCurrentLevel()
      .then(async (level) => {
        if (!active) return;
        setCurrentLevel(level);
        const assessmentId = level.assessment_id;
        setLevelEvidence((previous) => (
          previous?.assessment_id === assessmentId && previous.record_version === level.record_version
            ? previous : null
        ));
        setIsLevelPending(false);
        if (!assessmentId) {
          setIsEvidencePending(false);
          return;
        }
        setIsEvidencePending(true);
        try {
          const evidence = await getLevelAssessmentEvidence(assessmentId);
          if (!active) return;
          if (evidence.assessment_id !== assessmentId || evidence.record_version !== level.record_version) {
            setEvidenceLoadFailed(true);
            return;
          }
          setLevelEvidence(evidence);
        } catch {
          if (active) setEvidenceLoadFailed(true);
        } finally {
          if (active) setIsEvidencePending(false);
        }
      })
      .catch(() => {
        if (active) {
          setLevelLoadFailed(true);
          setIsLevelPending(false);
          setIsEvidencePending(false);
        }
      });
    return () => {
      active = false;
    };
  }, [identity.learner_id, levelRefreshSequence, surface]);

  const {
    startRecommendedReading,
    retryStartedWorkspace,
    replaceWorkspace,
    replaceTask,
    reportError,
    returnHome: restoreReadingHome,
    resumeTraining,
    captureLearningAsset,
    saveLearningAsset,
    saveVocabularyImport,
    startPersonalizedMaterial,
    startNextReading,
    closeThemeArtbook,
  } = useLearningExperienceActions({
    identity,
    refreshTrainingHistory,
    refreshTrainingMaterials,
    markTrainingMaterialStarted,
    setError,
    setLearningAssets: (update) => {
      assetCreateRevision.current += 1;
      setLearningAssets(update);
    },
    setStartedWorkspace,
    setSurface,
    setThemeArtbookOpen,
    setWorkspace,
    startedWorkspace,
    startTransition,
    themeArtbookTriggerRef,
    trainingMaterials,
    workspace,
  });

  function returnHome() {
    refreshPluginStatus();
    restoreReadingHome();
  }

  if (!resumeChecked) {
    return (
      <main className="loading-shell" aria-busy="true" data-ui-anchor="auth-shell">
        <p className="eyebrow">PigFive · 英语阅读</p>
        <h1>正在检查上次阅读进度…</h1>
      </main>
    );
  }

  const content = (
    <LearningSurfaceContent
      {...{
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
        collectorMode: activePreferences.collectorMode,
        workspace,
        startedWorkspaceState: startedWorkspace?.state,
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
        materialQueueActions,
        refreshTrainingMaterials,
        startPersonalizedMaterial,
        changeCollectorMode,
        savedPreferences: standalonePreferences,
      }}
    />
  );
  const isTrainingSurface = surface === "training" && Boolean(workspace);
  const stages = READING_STAGES;
  const trainingStageIndex = workspace
    ? workspace.run.stage === "completed"
      ? stages.length - 1
      : stages.findIndex((stage) => stage === workspace.run.stage)
    : -1;
  const trainingProgress = completedStageProgress(trainingStageIndex, stages.length);
  const surfaceTitle = {
    home: "阅读首页",
    training: "当前阅读",
    progress: "学习进度",
    preferences: "偏好设置",
    assets: "学习资产",
    "study-topics": "笔记复习",
    "knowledge-review": "复习短测",
  }[surface];
  const surfaceSubtitle = {
    home: "阅读与练习",
    training: "专注阅读",
    progress: "词汇与语法",
    preferences: "呈现与辅助方式",
    assets: "积累与复习",
    "study-topics": "Obsidian 笔记",
    "knowledge-review": "知识点进度",
  }[surface];
  const activeThemeDefinition = getThemeDefinition(previewTheme ?? activePreferences.skin);

  return (
    <LearningExperienceShell
      activePreferences={activePreferences}
      activeThemeLabel={activeThemeDefinition.label}
      content={content}
      contentRef={contentRef}
      error={error}
      identity={identity}
      isTrainingSurface={isTrainingSurface}
      learnerUsage={learnerUsage}
      navCollapsed={navCollapsed}
      onCloseThemeArtbook={closeThemeArtbook}
      onDismissError={() => setError(null)}
      onLogout={onLogout}
      onResumeTraining={resumeTraining}
      onReturnHome={returnHome}
      onSurfaceChange={setSurface}
      onThemeArtbookOpen={() => setThemeArtbookOpen(true)}
      onToggleNavigation={toggleNavigation}
      studyTopicsAvailable={studyTopicsAvailable}
      surface={surface}
      surfaceSubtitle={surfaceSubtitle}
      surfaceTitle={surfaceTitle}
      themeArtbookOpen={themeArtbookOpen}
      themeArtbookTriggerRef={themeArtbookTriggerRef}
      trainingProgress={trainingProgress}
      trainingStageIndex={trainingStageIndex}
      trainingStageOrder={stages}
      workspace={workspace}
      hasStartedWorkspace={Boolean(startedWorkspace)}
    />
  );
}
