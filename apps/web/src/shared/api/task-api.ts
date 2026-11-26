import type {
  AnnotationAnalysisView,
  AnnotationKind,
  GrammarChallengeUpdateView,
  LearnerResumeWorkspaceView,
  LearnerRunView,
  LearnerTaskView,
  LearnerWorkspaceView,
  TextSelection,
} from "./contracts";
import type {
  IntensiveFollowUpTargetKind,
  SentenceComponentMark,
} from "../../features/reading/intensive-reading";
import { idempotencyKey, learnerCommand as command, learnerRequest as request } from "./api-client";
import { requestLearnerAgent } from "./learner-agent-client";

export function createRun(): Promise<LearnerRunView> {
  return command("/v1/runs", "create_run", {});
}

export function continueRun(
  workflowRunId: string,
  expectedVersion: number,
): Promise<LearnerRunView> {
  return command(`/v1/runs/${workflowRunId}/continue`, "continue_run", {
    expected_version: expectedVersion,
  });
}

export function getWorkspace(workflowRunId: string): Promise<LearnerWorkspaceView> {
  return request(`/v1/runs/${workflowRunId}/workspace`);
}

export function getResumeWorkspace(workflowRunId: string): Promise<LearnerResumeWorkspaceView> {
  return request(`/v1/runs/${workflowRunId}/resume-workspace`);
}

export function revealGrammarChallengeHint(taskId: string): Promise<GrammarChallengeUpdateView> {
  return command(`/v1/tasks/${taskId}/grammar-challenge/hint`, "grammar_challenge_hint", {});
}

export function revealGrammarChallengeAnswer(taskId: string): Promise<GrammarChallengeUpdateView> {
  return command(`/v1/tasks/${taskId}/grammar-challenge/answer`, "grammar_challenge_answer", {});
}

export function verifyGrammarChallenge(
  taskId: string,
  correction: string,
): Promise<GrammarChallengeUpdateView> {
  return command(`/v1/tasks/${taskId}/grammar-challenge/verify`, "grammar_challenge_verify", {
    correction,
  });
}

export async function sha256Text(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function saveAnnotation(
  task: LearnerTaskView,
  kind: AnnotationKind,
  selection: TextSelection,
  explanation: string,
  analysis: AnnotationAnalysisView | null = null,
): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/annotations`, "save_annotation", {
    expected_version: task.version,
    kind,
    span: {
      paragraph_id: selection.paragraphId,
      start: selection.start,
      end: selection.end,
      text_quote: selection.textQuote,
      text_hash: await sha256Text(selection.textQuote),
    },
    user_explanation: explanation,
    analysis,
  });
}

export function undoAnnotation(
  task: LearnerTaskView,
  annotationId: string,
): Promise<LearnerTaskView> {
  return command(
    `/v1/tasks/${task.task_id}/annotations/${annotationId}/undo`,
    "remove_annotation",
    { expected_version: task.version },
  );
}

interface IntensiveAnalysisContext {
  learnerTranslation: string;
  learnerComponentMarks: Array<Pick<SentenceComponentMark, "role" | "start" | "end" | "textQuote">>;
  followUp?: {
    targetKind: IntensiveFollowUpTargetKind;
    targetLabel: string;
    targetContent: string;
    question: string;
  };
}

export async function analyzeAnnotation(
  task: LearnerTaskView,
  selection: TextSelection,
  learnerQuestion: string,
  intensiveContext?: IntensiveAnalysisContext,
): Promise<AnnotationAnalysisView> {
  const { result } = await runAnnotationAnalysis(
    task,
    selection,
    learnerQuestion,
    intensiveContext,
  );
  return result;
}

export async function runAnnotationAnalysis(
  task: LearnerTaskView,
  selection: TextSelection,
  learnerQuestion: string,
  intensiveContext?: IntensiveAnalysisContext,
  signal?: AbortSignal,
) {
  const followUp = intensiveContext?.followUp;
  return requestLearnerAgent<AnnotationAnalysisView>(
    task.task_id,
    `/v1/tasks/${task.task_id}/annotations/analyze`,
    {
      expected_version: task.version,
      span: {
        paragraph_id: selection.paragraphId,
        start: selection.start,
        end: selection.end,
        text_quote: selection.textQuote,
        text_hash: await sha256Text(selection.textQuote),
      },
      learner_question: learnerQuestion,
      ...(intensiveContext && {
        analysis_mode: "intensive_reading",
        learner_translation: intensiveContext.learnerTranslation,
        learner_component_marks: intensiveContext.learnerComponentMarks.map((mark) => ({
          role: mark.role,
          start: mark.start,
          end: mark.end,
          text_quote: mark.textQuote,
        })),
        ...(followUp && {
          follow_up: {
            target_kind: followUp.targetKind,
            target_label: followUp.targetLabel,
            target_content: followUp.targetContent,
            question: followUp.question,
          },
        }),
      }),
    },
    { signal },
  );
}

export function saveAttempt(task: LearnerTaskView, text: string): Promise<LearnerTaskView> {
  const independence =
    task.highest_hint_level >= 3
      ? "hinted_high"
      : task.highest_hint_level > 0
        ? "hinted_low"
        : "independent";
  return command(`/v1/tasks/${task.task_id}/attempts`, "save_attempt", {
    expected_version: task.version,
    text,
    independence,
  });
}

export async function requestReadingHint(
  task: LearnerTaskView,
  hintLevel: 1 | 2 | 3 | 4,
): Promise<LearnerTaskView> {
  const latestAttempt = task.attempts.at(-1);
  if (!latestAttempt) throw new Error("An attempt is required before a hint");
  const path = hintLevel === 1 ? "h1" : String(hintLevel);
  const { result } = await requestLearnerAgent<LearnerTaskView>(
    task.task_id,
    `/v1/tasks/${task.task_id}/hints/${path}`,
    {
      expected_version: task.version,
      input_attempt_version_id: latestAttempt.attempt_version_id,
    },
    { idempotencyKey: idempotencyKey(`request_h${hintLevel}`) },
  );
  return result;
}

export function saveRevision(
  task: LearnerTaskView,
  fromAttemptVersionId: string,
  toAttemptVersionId: string,
  interventionId: string,
): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/revisions`, "save_revision", {
    expected_version: task.version,
    from_attempt_version_id: fromAttemptVersionId,
    to_attempt_version_id: toAttemptVersionId,
    intervention_id: interventionId,
    result_status: "needs_review",
  });
}

export function completeTask(task: LearnerTaskView): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/complete`, "complete_task", {
    expected_version: task.version,
  });
}

export function endTaskEarly(task: LearnerTaskView): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/end-early`, "end_task_early", {
    expected_version: task.version,
  });
}

export function pauseTask(task: LearnerTaskView): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/pause`, "pause_task", {
    expected_version: task.version,
  });
}

export function resumeTask(task: LearnerTaskView): Promise<LearnerTaskView> {
  return command(`/v1/tasks/${task.task_id}/resume`, "resume_task", {
    expected_version: task.version,
  });
}

export function advanceRun(run: LearnerRunView): Promise<LearnerRunView> {
  return command(`/v1/runs/${run.workflow_run_id}/advance`, "advance_run", {
    expected_version: run.version,
  });
}

export function recordDifficulty(
  run: LearnerRunView,
  rating: "too_easy" | "matched" | "too_hard" | null,
): Promise<LearnerRunView> {
  return command(`/v1/runs/${run.workflow_run_id}/difficulty-feedback`, "difficulty_feedback", {
    expected_version: run.version,
    rating,
    skipped: rating === null,
  });
}

export function submitMaterialFeedback(
  taskId: string,
  sentiment: "good" | "bad",
): Promise<{ sentiment: "good" | "bad"; created_at: string }> {
  return command(`/v1/tasks/${taskId}/material-feedback`, "material_feedback", {
    sentiment,
  });
}

export function reserveNextTask(run: LearnerRunView): Promise<LearnerRunView> {
  return command(`/v1/runs/${run.workflow_run_id}/next-task-placeholder`, "reserve_next_task", {
    expected_version: run.version,
    planned_task_type: "matched_reading",
    reason_code: "continue_matched_practice",
  });
}

export function completeRun(run: LearnerRunView): Promise<LearnerRunView> {
  return command(`/v1/runs/${run.workflow_run_id}/complete`, "complete_run", {
    expected_version: run.version,
  });
}
