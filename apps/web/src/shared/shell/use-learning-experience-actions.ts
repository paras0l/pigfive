"use client";

import { useCallback } from "react";

import {
  continueRun,
  createLearningAsset,
  createRun,
  getWorkspace,
  importVocabularyWords,
  LearnerApiError,
  startPersonalizedReading,
  type PersonalizedTrainingMaterial,
} from "../api/api";
import type { LearnerTaskView, LearnerWorkspaceView } from "../api/contracts";
import { clearResumeRunId, saveResumeRunId } from "../../features/reading/draft-storage";
import type { LearnerIdentity } from "../../features/account/auth-api";
import { type LearningAssetInput } from "../../features/materials/learning-assets-storage";
import { type LearningSurface } from "./learning-experience-shell";

export { learnerAssessmentStatusCopy } from "../../features/progress/learner-assessment-display";

import type { Dispatch, RefObject, SetStateAction, TransitionStartFunction } from "react";
import type { LearningAssetsState } from "../../features/materials/learning-assets-storage";

function errorMessage(error: unknown): string {
  return error instanceof LearnerApiError
    ? error.message
    : "当前步骤暂时不可用。你的本地草稿不会因此被清空。";
}

export interface StartedWorkspace {
  runId: string;
  state: "loading" | "error";
}

interface LearningExperienceActionsContext {
  identity: LearnerIdentity;
  refreshTrainingHistory: (page?: number) => void;
  refreshTrainingMaterials: () => Promise<void>;
  markTrainingMaterialStarted: (materialId: string) => void;
  setError: Dispatch<SetStateAction<string | null>>;
  setLearningAssets: Dispatch<SetStateAction<LearningAssetsState>>;
  setStartedWorkspace: Dispatch<SetStateAction<StartedWorkspace | null>>;
  setSurface: Dispatch<SetStateAction<LearningSurface>>;
  setThemeArtbookOpen: Dispatch<SetStateAction<boolean>>;
  setWorkspace: Dispatch<SetStateAction<LearnerWorkspaceView | null>>;
  startedWorkspace: StartedWorkspace | null;
  startTransition: TransitionStartFunction;
  themeArtbookTriggerRef: RefObject<HTMLButtonElement | null>;
  trainingMaterials: PersonalizedTrainingMaterial[];
  workspace: LearnerWorkspaceView | null;
}

export function useLearningExperienceActions(context: LearningExperienceActionsContext) {
  const {
    identity,
    refreshTrainingHistory,
    refreshTrainingMaterials,
    markTrainingMaterialStarted,
    setError,
    setLearningAssets,
    setStartedWorkspace,
    setSurface,
    setThemeArtbookOpen,
    setWorkspace,
    startedWorkspace,
    startTransition,
    themeArtbookTriggerRef,
    trainingMaterials,
    workspace,
  } = context;
  const openStartedWorkspace = useCallback(async (runId: string) => {
    setStartedWorkspace({ runId, state: "loading" });
    saveResumeRunId(identity.learner_id, runId);
    setSurface("training");
    try {
      setWorkspace(await getWorkspace(runId));
      setStartedWorkspace(null);
    } catch {
      setStartedWorkspace({ runId, state: "error" });
    }
  }, [identity.learner_id, setStartedWorkspace, setSurface, setWorkspace]);

  const retryStartedWorkspace = useCallback(() => {
    if (startedWorkspace?.state !== "error") return;
    startTransition(() => openStartedWorkspace(startedWorkspace.runId));
  }, [openStartedWorkspace, startedWorkspace, startTransition]);

  const startRecommendedReading = useCallback(
    (previous?: { workflowRunId: string; runVersion: number }) => {
      if (startedWorkspace) {
        retryStartedWorkspace();
        return;
      }
      setError(null);
      startTransition(async () => {
        try {
          const run = previous
            ? await continueRun(previous.workflowRunId, previous.runVersion)
            : await createRun();
          await openStartedWorkspace(run.workflow_run_id);
        } catch (reason) {
          setError(errorMessage(reason));
        }
      });
    },
    [openStartedWorkspace, retryStartedWorkspace, setError, startedWorkspace, startTransition],
  );

  const replaceWorkspace = useCallback(
    (next: LearnerWorkspaceView) => {
      setWorkspace(next);
      if (next.run.lifecycle === "completed") {
        clearResumeRunId(identity.learner_id);
        refreshTrainingHistory(1);
        void refreshTrainingMaterials();
      }
    },
    [identity.learner_id, refreshTrainingHistory, refreshTrainingMaterials, setWorkspace],
  );

  const replaceTask = useCallback(
    (task: LearnerTaskView) => {
      setWorkspace((current) => (current ? { ...current, task } : current));
    },
    [setWorkspace],
  );

  const reportError = useCallback((message: string | null) => setError(message), [setError]);
  const returnHome = useCallback(() => {
    if (!startedWorkspace && workspace?.run.lifecycle === "completed") {
      clearResumeRunId(identity.learner_id);
      setWorkspace(null);
    } else if (!startedWorkspace && workspace) {
      saveResumeRunId(identity.learner_id, workspace.run.workflow_run_id);
    }
    setSurface("home");
    setError(null);
  }, [identity.learner_id, setError, setSurface, setWorkspace, startedWorkspace, workspace]);

  const resumeTraining = useCallback(() => {
    if (startedWorkspace) {
      setSurface("training");
      setError(null);
      return;
    }
    if (!workspace) return;
    saveResumeRunId(identity.learner_id, workspace.run.workflow_run_id);
    setSurface("training");
    setError(null);
  }, [identity.learner_id, setError, setSurface, startedWorkspace, workspace]);

  const saveLearningAsset = useCallback(async (input: LearningAssetInput) => {
    const asset = await createLearningAsset(input);
    setLearningAssets((current) => ({
      ...current,
      items: [asset, ...current.items.filter((item) => item.assetId !== asset.assetId)],
    }));
    return asset;
  }, [setLearningAssets]);

  const saveVocabularyImport = useCallback(async (words: string[]) => {
    const result = await importVocabularyWords(words);
    if (result.items.length) {
      const added = new Set(result.items.map((item) => item.assetId));
      setLearningAssets((current) => ({
        ...current,
        items: [...result.items, ...current.items.filter((item) => !added.has(item.assetId))],
      }));
    }
    return result;
  }, [setLearningAssets]);

  const captureLearningAsset = useCallback((input: LearningAssetInput) => {
    void saveLearningAsset(input).catch((reason: unknown) => setError(errorMessage(reason)));
  }, [saveLearningAsset, setError]);

  const startPersonalizedMaterial = useCallback(
    (material: Pick<PersonalizedTrainingMaterial, "material_id">) => {
      if (startedWorkspace) {
        retryStartedWorkspace();
        return;
      }
      setError(null);
      startTransition(async () => {
        try {
          const next = await startPersonalizedReading(material.material_id);
          markTrainingMaterialStarted(material.material_id);
          setWorkspace(next);
          saveResumeRunId(identity.learner_id, next.run.workflow_run_id);
          setSurface("training");
        } catch (reason) {
          setError(errorMessage(reason));
        }
      });
    },
    [
      identity.learner_id,
      markTrainingMaterialStarted,
      retryStartedWorkspace,
      setError,
      setSurface,
      setWorkspace,
      startedWorkspace,
      startTransition,
    ],
  );

  const startNextReading = useCallback(
    (previous: { workflowRunId: string; runVersion: number }) => {
      const [readyMaterial] = trainingMaterials
        .filter(
          (material) =>
            material.status === "ready" &&
            material.quality_status === "semantic_reviewed" &&
            (material.training_eligible || material.start_block_reason === "active_training"),
        )
        .sort((left, right) => Date.parse(right.created_at) - Date.parse(left.created_at));
      if (readyMaterial) {
        startPersonalizedMaterial(readyMaterial);
        return;
      }
      startRecommendedReading(previous);
    },
    [startPersonalizedMaterial, startRecommendedReading, trainingMaterials],
  );

  const closeThemeArtbook = useCallback(() => {
    setThemeArtbookOpen(false);
    requestAnimationFrame(() => themeArtbookTriggerRef.current?.focus());
  }, [setThemeArtbookOpen, themeArtbookTriggerRef]);
  return {
    startRecommendedReading,
    retryStartedWorkspace,
    replaceWorkspace,
    replaceTask,
    reportError,
    returnHome,
    resumeTraining,
    captureLearningAsset,
    saveLearningAsset,
    saveVocabularyImport,
    startPersonalizedMaterial,
    startNextReading,
    closeThemeArtbook,
  };
}
