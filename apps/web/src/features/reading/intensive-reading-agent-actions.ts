"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import { createClientToken } from "../../shared/ui/client-id";
import { LearnerApiError } from "../../shared/api/api-client";
import type { AnnotationAnalysisView, LearnerTaskView } from "../../shared/api/contracts";
import type { IntensiveModuleUpdate } from "../../shared/api/intensive-module-update";
import { INTENSIVE_MODULE_DELIVERY_ENABLED } from "../../shared/api/learner-agent-protocol";
import {
  canRefreshComponentMap,
  canRefreshTranslationReview,
  type IntensiveAnalysisProgress,
  type IntensiveFollowUpTarget,
  type IntensiveFollowUpThread,
  type IntensiveReadingSession,
} from "./intensive-reading";
import { readIntensiveSurface } from "./intensive-reading-surface";
import { runAnnotationAnalysis } from "../../shared/api/task-api";
import { messageFor } from "./active-workspace-shared";

const INTENSIVE_READING_PROMPT =
  "请联合原句、我的整句翻译和自主成分标记进行精读核对：解释翻译差异，生成本句相关且可锚定的知识卡片，并给出候选句子成分供对比；没有可靠依据的项目请留空。";

type UpdateSession = (
  id: string,
  update: (session: IntensiveReadingSession) => IntensiveReadingSession,
) => void;

interface IntensiveReadingAgentContext {
  task: LearnerTaskView;
  intensiveSessions: Record<string, IntensiveReadingSession>;
  updateIntensiveSession: UpdateSession;
  completeIntensiveTask: (taskItemId: string) => void;
}

function applyFollowUpAnswer(
  thread: IntensiveFollowUpThread,
  answer: AnnotationAnalysisView["follow_up_answer"],
): IntensiveFollowUpThread {
  return {
    ...thread,
    status: "answered",
    answer: answer?.answer ?? "当前没有足够可靠的依据继续展开这个问题。",
    evidenceQuotes: answer?.evidence_quotes ?? [],
    nextQuestions: answer?.next_questions ?? [],
  };
}

function normalizeAnalysis(result: AnnotationAnalysisView): AnnotationAnalysisView {
  return {
    ...result,
    sentence_components: result.sentence_components ?? [],
    grammar_points: result.grammar_points ?? [],
    collocations: result.collocations ?? [],
    familiar_word_senses: result.familiar_word_senses ?? [],
  };
}

export function useIntensiveReadingAgentActions({
  task,
  intensiveSessions,
  updateIntensiveSession,
  completeIntensiveTask,
}: IntensiveReadingAgentContext) {
  const analysisRuns = useRef(new Map<string, AbortController>());
  const followUpRuns = useRef(new Map<string, AbortController>());

  useLayoutEffect(
    () => cancelRunsOnCleanup(analysisRuns.current),
    [task.task_id, task.current_content_version_id, task.version],
  );
  useEffect(
    () => cancelRunsOnCleanup(followUpRuns.current),
    [task.task_id, task.current_content_version_id],
  );

  const analyzeIntensiveReading = async (sessionId: string) => {
    const session = intensiveSessions[sessionId];
    if (
      !session ||
      session.phase === "analyzing" ||
      !session.translation.trim() ||
      session.marks.length === 0 ||
      analysisRuns.current.has(sessionId)
    )
      return;

    const run = new AbortController();
    const startedAt = performance.now();
    const refreshing = INTENSIVE_MODULE_DELIVERY_ENABLED && session.phase === "review" &&
      (canRefreshComponentMap(session.analysis) || canRefreshTranslationReview(session.analysis, session.translation));
    const resumingAnalysis = refreshing || Boolean(session.analysisError && session.analysisProgress?.runId);
    const previousElapsed = resumingAnalysis
      ? session.analysisTiming?.elapsedMs ?? 0
      : 0;
    const attemptElapsed = () => Math.round(performance.now() - startedAt);
    const elapsed = () => previousElapsed + attemptElapsed();
    analysisRuns.current.set(sessionId, run);
    updateIntensiveSession(sessionId, (current) => {
      const progress = INTENSIVE_MODULE_DELIVERY_ENABLED
        ? restartProgress(current.analysisProgress, task.version, refreshing ? session : null)
        : undefined;
      const times = current.analysisTiming?.modules;
      return {
        ...current,
        phase: "analyzing",
        analysisError: null,
        analysisProgress: progress,
        analysisTiming: refreshing ? {
          modules: {
            ...(progress?.modules.components && { components: times?.components }),
            ...(progress?.modules.translation && { translation: times?.translation, reference: times?.reference }),
          },
        } : resumingAnalysis ? current.analysisTiming : undefined,
      };
    });
    let backendRunId: string | null = null;
    const onModule = (update: IntensiveModuleUpdate) => {
      if (run.signal.aborted || analysisRuns.current.get(sessionId) !== run) return;
      if (backendRunId && backendRunId !== update.run_id) return;
      backendRunId = update.run_id;
      const moduleElapsed = refreshing ? attemptElapsed() : elapsed();
      updateIntensiveSession(sessionId, (current) => {
        const progress = current.analysisProgress;
        if (current.phase !== "analyzing" || !progress || progress.taskVersion !== task.version) {
          return current;
        }
        const modules = progress.runId === update.run_id ? progress.modules : {};
        const existing = modules[update.module];
        if (existing && (existing.status !== "failed" || existing.status === update.status)) {
          return current;
        }
        return {
          ...current,
          analysisProgress: {
            ...progress,
            runId: update.run_id,
            modules: { ...modules, [update.module]: update },
          },
          analysisTiming: {
            modules: {
              ...(progress.runId === update.run_id ? current.analysisTiming?.modules : {}),
              ...(update.status === "ready" && { [update.module]: moduleElapsed }),
            },
          },
        };
      });
    };
    try {
      const { result, surface } = await runAnnotationAnalysis(
        task,
        session.sentence,
        INTENSIVE_READING_PROMPT,
        {
          learnerTranslation: session.translation,
          learnerComponentMarks: session.marks,
        },
        run.signal,
        onModule,
      );
      if (run.signal.aborted) return;
      const elapsedMs = elapsed();
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        phase: "review",
        analysis: normalizeAnalysis(result),
        analysisSurface: readIntensiveSurface(surface, result.analysis_id),
        analysisProgress: undefined,
        analysisTiming: result.replayed && !current.analysisTiming
          ? undefined
          : { modules: current.analysisTiming?.modules ?? {}, elapsedMs },
        analysisError: null,
      }));
      completeIntensiveTask(session.taskItemId);
    } catch (error) {
      if (run.signal.aborted) return;
      const taskChanged = error instanceof LearnerApiError && error.code === "SESSION_CONFLICT";
      const elapsedMs = elapsed();
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        phase: "attempt",
        analysisError: messageFor(error),
        ...(taskChanged && { analysis: null, followUps: [] }),
        analysisProgress: !taskChanged && current.analysisProgress?.runId
          ? current.analysisProgress
          : undefined,
        analysisTiming: taskChanged
          ? undefined
          : { modules: current.analysisTiming?.modules ?? {}, elapsedMs },
      }));
    } finally {
      if (analysisRuns.current.get(sessionId) === run) analysisRuns.current.delete(sessionId);
    }
  };

  const askIntensiveFollowUp = async (
    sessionId: string,
    target: IntensiveFollowUpTarget,
    question: string,
  ) => {
    const session = intensiveSessions[sessionId];
    const normalizedQuestion = question.trim();
    if (session?.phase !== "review" || !session.analysis || !normalizedQuestion) return;
    const runKey = JSON.stringify([
      sessionId,
      session.analysis.analysis_id,
      target.kind,
      target.label,
      target.content,
      normalizedQuestion,
    ]);
    if (followUpRuns.current.has(runKey)) return;

    const run = new AbortController();
    const startedAt = performance.now();
    followUpRuns.current.set(runKey, run);
    const failedThread = session.followUps.find((thread) =>
      thread.status === "failed" &&
      thread.question === normalizedQuestion &&
      thread.target.kind === target.kind &&
      thread.target.label === target.label &&
      thread.target.content === target.content,
    );
    const followUpId = failedThread?.id ?? `intensive-follow-up-${createClientToken()}`;
    const pendingThread: IntensiveFollowUpThread = {
      id: followUpId,
      target,
      question: normalizedQuestion,
      status: "asking",
      answer: null,
      evidenceQuotes: [],
      nextQuestions: [],
      error: null,
    };
    updateIntensiveSession(sessionId, (current) => ({
      ...current,
      followUps: failedThread
        ? current.followUps.map((thread) => thread.id === followUpId ? pendingThread : thread)
        : [...current.followUps, pendingThread],
    }));
    try {
      const { result } = await runAnnotationAnalysis(
        task,
        session.sentence,
        normalizedQuestion,
        {
          learnerTranslation: session.translation,
          learnerComponentMarks: session.marks,
          followUp: {
            targetKind: target.kind,
            targetLabel: target.label,
            targetContent: target.content,
            question: normalizedQuestion,
          },
        },
        run.signal,
      );
      if (run.signal.aborted) return;
      const answer = result.follow_up_answer;
      const elapsedMs = Math.round(performance.now() - startedAt);
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        followUps: current.followUps.map((item) =>
          item.id === followUpId
            ? {
                ...applyFollowUpAnswer(item, answer),
                elapsedMs: answer && !result.replayed ? elapsedMs : undefined,
              }
            : item,
        ),
      }));
    } catch (error) {
      if (run.signal.aborted) return;
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        followUps: current.followUps.map((item) =>
          item.id === followUpId ? { ...item, status: "failed", error: messageFor(error) } : item,
        ),
      }));
    } finally {
      if (followUpRuns.current.get(runKey) === run) followUpRuns.current.delete(runKey);
    }
  };

  return { analyzeIntensiveReading, askIntensiveFollowUp };
}

function cancelRunsOnCleanup(runs: Map<string, AbortController>) {
  return () => {
    for (const run of runs.values()) run.abort();
    runs.clear();
  };
}

function restartProgress(
  progress: IntensiveAnalysisProgress | undefined,
  taskVersion: number,
  previous: IntensiveReadingSession | null,
): IntensiveAnalysisProgress {
  const previousAnalysis = previous?.analysis;
  if (previous && previousAnalysis) {
    const runId = previousAnalysis.analysis_id;
    const modules: IntensiveAnalysisProgress["modules"] = {};
    if (!canRefreshTranslationReview(previousAnalysis, previous.translation)) {
      modules.translation = {
        run_id: runId, module: "translation", status: "ready",
        result: {
          translation: previousAnalysis.translation,
          translation_review: previousAnalysis.translation_review ?? null,
        },
      };
    }
    if (!canRefreshComponentMap(previousAnalysis)) {
      modules.components = {
        run_id: runId, module: "components",
        status: previousAnalysis.component_map_status === "complete" ? "ready" : "omitted",
        result: {
          sentence_components: previousAnalysis.sentence_components,
          component_map_status: previousAnalysis.component_map_status,
        },
      };
    }
    return { taskVersion, runId, modules };
  }
  if (progress?.taskVersion !== taskVersion) return { taskVersion, runId: null, modules: {} };
  return {
    ...progress,
    modules: Object.fromEntries(
      Object.entries(progress.modules).filter(([, update]) => update.status !== "failed"),
    ),
  };
}
