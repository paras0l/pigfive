"use client";

import { useEffect, useRef } from "react";

import { createClientToken } from "../../shared/ui/client-id";
import type { AnnotationAnalysisView, LearnerTaskView } from "../../shared/api/contracts";
import type {
  IntensiveFollowUpTarget,
  IntensiveFollowUpThread,
  IntensiveReadingSession,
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
  const runs = useRef(new Map<string, AbortController>());

  useEffect(() => {
    const activeRuns = runs.current;
    return () => {
      for (const run of activeRuns.values()) run.abort();
      activeRuns.clear();
    };
  }, [task.task_id]);

  const analyzeIntensiveReading = async (sessionId: string) => {
    const session = intensiveSessions[sessionId];
    if (
      !session ||
      session.phase === "analyzing" ||
      !session.translation.trim() ||
      session.marks.length === 0 ||
      runs.current.has(sessionId)
    )
      return;

    const run = new AbortController();
    runs.current.set(sessionId, run);
    updateIntensiveSession(sessionId, (current) => ({
      ...current,
      phase: "analyzing",
      analysisError: null,
    }));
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
      );
      if (run.signal.aborted) return;
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        phase: "review",
        analysis: normalizeAnalysis(result),
        analysisSurface: readIntensiveSurface(surface, result.analysis_id),
        analysisError: null,
      }));
      completeIntensiveTask(session.taskItemId);
    } catch (error) {
      if (run.signal.aborted) return;
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        phase: "attempt",
        analysisError: messageFor(error),
      }));
    } finally {
      if (runs.current.get(sessionId) === run) runs.current.delete(sessionId);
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
    if (runs.current.has(runKey)) return;

    const run = new AbortController();
    runs.current.set(runKey, run);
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
      updateIntensiveSession(sessionId, (current) => ({
        ...current,
        followUps: current.followUps.map((item) =>
          item.id === followUpId ? applyFollowUpAnswer(item, answer) : item,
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
      if (runs.current.get(runKey) === run) runs.current.delete(runKey);
    }
  };

  return { analyzeIntensiveReading, askIntensiveFollowUp };
}
