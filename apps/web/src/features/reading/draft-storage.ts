import type {
  ImportedExercise,
  ImportedExerciseAnswers,
  LearnerTaskView,
  LearnerWorkspaceView,
} from "../../shared/api/contracts";
import { readIntensiveModuleUpdate } from "../../shared/api/intensive-module-update";
import { INTENSIVE_MODULE_DELIVERY_ENABLED } from "../../shared/api/learner-agent-protocol";
import { sameTranslation, type IntensiveAnalysisProgress, type IntensiveReadingSession } from "./intensive-reading";

const RESUME_PREFIX = "pigfive:learner-resume:v1:";
const DRAFT_PREFIX = "pigfive:learner-draft:v1:";
const NOTE_PREFIX = "pigfive:workspace-note:v1:";
const TEMPORARY_TASK_PREFIX = "pigfive:temporary-task-workspace:v1:";

export interface LocalDraft {
  schemaVersion: 1;
  taskId: string;
  contentVersionId: string;
  choice: string;
  text: string;
  updatedAt: string;
}

export interface WorkspaceNoteV1 {
  schemaVersion: 1;
  taskId: string;
  contentVersionId: string;
  text: string;
  updatedAt: string;
}

export type WorkspaceNoteAnchor =
  | {
      scope: "span" | "paragraph";
      paragraphId: string;
      start: number | null;
      end: number | null;
      textQuote: string;
    }
  | { scope: "article" };

export interface WorkspaceNoteEntry {
  noteId: string;
  text: string;
  anchor: WorkspaceNoteAnchor;
  createdAt: string;
  updatedAt: string;
}

export interface WorkspaceNote {
  schemaVersion: 2;
  taskId: string;
  contentVersionId: string;
  entries: WorkspaceNoteEntry[];
  /** Compatibility projection for the existing single-text editor. */
  text: string;
  updatedAt: string;
}

export type WorkspaceNoteInput = WorkspaceNote | WorkspaceNoteV1;

export interface StoredTemporaryTaskCopy {
  title: string;
  prompt: string;
  selfCheck: string;
  targetText?: string;
  sourceText?: string;
  answerHint?: string;
}

export interface StoredTemporaryTaskItem {
  id: string;
  promptIndex: number;
  answer: string;
  completed: boolean;
  taskType?: "intensive_reading" | "annotation_review" | "method_transfer" | "self_practice";
  sourceKey?: string;
  copy?: StoredTemporaryTaskCopy;
  intensiveSessionId?: string;
}

export interface TemporaryTaskWorkspaceSnapshot {
  schemaVersion: 1;
  taskId: string;
  contentVersionId: string;
  tasks: StoredTemporaryTaskItem[];
  expandedTaskId: string | null;
  intensiveSessions: Record<string, IntensiveReadingSession>;
  activeIntensiveSessionId: string | null;
  taskCounter: number;
  updatedAt: string;
}

export function loadResumeRunId(learnerId: string): string | null {
  try {
    const raw = localStorage.getItem(`${RESUME_PREFIX}${learnerId}`);
    if (!raw) return null;
    const value = JSON.parse(raw) as {
      schemaVersion?: number;
      workflowRunId?: unknown;
    };
    return value.schemaVersion === 1 && typeof value.workflowRunId === "string"
      ? value.workflowRunId
      : null;
  } catch {
    return null;
  }
}

export function saveResumeRunId(learnerId: string, workflowRunId: string): void {
  try {
    localStorage.setItem(
      `${RESUME_PREFIX}${learnerId}`,
      JSON.stringify({ schemaVersion: 1, workflowRunId }),
    );
  } catch {
    // Local recovery is best effort; server facts remain authoritative.
  }
}

export function clearResumeRunId(learnerId: string): void {
  try {
    localStorage.removeItem(`${RESUME_PREFIX}${learnerId}`);
  } catch {
    // Storage may be disabled.
  }
}

export function loadDraft(workspace: LearnerWorkspaceView): LocalDraft | null {
  const task = workspace.task;
  if (!task) return null;
  try {
    const raw = localStorage.getItem(`${DRAFT_PREFIX}${task.task_id}`);
    if (!raw) return null;
    const value = JSON.parse(raw) as Partial<LocalDraft>;
    if (
      value.schemaVersion !== 1 ||
      value.taskId !== task.task_id ||
      value.contentVersionId !== task.current_content_version_id ||
      typeof value.choice !== "string" ||
      typeof value.text !== "string" ||
      typeof value.updatedAt !== "string"
    ) {
      return null;
    }
    return value as LocalDraft;
  } catch {
    return null;
  }
}

export function saveDraft(draft: LocalDraft): boolean {
  try {
    localStorage.setItem(`${DRAFT_PREFIX}${draft.taskId}`, JSON.stringify(draft));
    return true;
  } catch {
    // The UI keeps the in-memory draft and does not claim it was persisted.
    return false;
  }
}

export function clearDraft(taskId: string): void {
  try {
    localStorage.removeItem(`${DRAFT_PREFIX}${taskId}`);
  } catch {
    // Storage may be disabled.
  }
}

function importedAnswersDraftKey(task: LearnerTaskView): string {
  return `pigfive:imported-answers:v1:${task.task_id}:${task.current_content_version_id}`;
}

export function loadImportedAnswersDraft(
  task: LearnerTaskView,
  exercises: ImportedExercise[],
): ImportedExerciseAnswers {
  try {
    const raw = localStorage.getItem(importedAnswersDraftKey(task));
    if (!raw) return {};
    const stored = JSON.parse(raw) as ImportedExerciseAnswers | null;
    if (!stored || typeof stored !== "object" || Array.isArray(stored)) return {};
    return Object.fromEntries(
      exercises.flatMap(({ number, options }) => {
        const answer = stored[number];
        return options.some((option) => option.option_id === answer) ? [[number, answer]] : [];
      }),
    );
  } catch {
    return {};
  }
}

export function saveImportedAnswersDraft(task: LearnerTaskView, answers: ImportedExerciseAnswers): void {
  try {
    localStorage.setItem(importedAnswersDraftKey(task), JSON.stringify(answers));
  } catch {
    // The task panel retains the in-memory choices.
  }
}

export function clearImportedAnswersDraft(task: LearnerTaskView): void {
  try {
    localStorage.removeItem(importedAnswersDraftKey(task));
  } catch {
    // Storage may be disabled.
  }
}

function isWorkspaceNoteAnchor(value: unknown): value is WorkspaceNoteAnchor {
  if (!value || typeof value !== "object") return false;
  const anchor = value as Partial<WorkspaceNoteAnchor> & Record<string, unknown>;
  if (anchor.scope === "article") return true;
  return (
    (anchor.scope === "span" || anchor.scope === "paragraph") &&
    typeof anchor.paragraphId === "string" &&
    (anchor.start === null || typeof anchor.start === "number") &&
    (anchor.end === null || typeof anchor.end === "number") &&
    typeof anchor.textQuote === "string"
  );
}

function isWorkspaceNoteEntry(value: unknown): value is WorkspaceNoteEntry {
  if (!value || typeof value !== "object") return false;
  const entry = value as Partial<WorkspaceNoteEntry>;
  return (
    typeof entry.noteId === "string" &&
    typeof entry.text === "string" &&
    isWorkspaceNoteAnchor(entry.anchor) &&
    typeof entry.createdAt === "string" &&
    typeof entry.updatedAt === "string"
  );
}

export function workspaceNoteText(entries: WorkspaceNoteEntry[]): string {
  return entries
    .filter((entry) => entry.text.trim().length > 0)
    .map((entry) => entry.text)
    .join("\n\n");
}

export function normalizeWorkspaceNote(note: WorkspaceNoteInput): WorkspaceNote {
  if (note.schemaVersion === 1) {
    const entries: WorkspaceNoteEntry[] = note.text.trim()
      ? [
          {
            noteId: `legacy:${note.taskId}:${note.contentVersionId}`,
            text: note.text,
            anchor: { scope: "article" },
            createdAt: note.updatedAt,
            updatedAt: note.updatedAt,
          },
        ]
      : [];
    return {
      schemaVersion: 2,
      taskId: note.taskId,
      contentVersionId: note.contentVersionId,
      entries,
      text: workspaceNoteText(entries),
      updatedAt: note.updatedAt,
    };
  }

  const entries = note.entries.filter(
    (entry, index, all) =>
      entry.text.trim().length > 0 &&
      all.findIndex((item) => item.noteId === entry.noteId) === index,
  );
  return { ...note, entries, text: workspaceNoteText(entries) };
}

export function loadWorkspaceNote(taskId: string, contentVersionId: string): WorkspaceNote | null {
  try {
    const raw = localStorage.getItem(`${NOTE_PREFIX}${taskId}`);
    if (!raw) return null;
    const value = JSON.parse(raw) as Partial<WorkspaceNoteInput>;
    if (value.taskId !== taskId || value.contentVersionId !== contentVersionId) return null;
    if (
      value.schemaVersion === 1 &&
      typeof value.text === "string" &&
      typeof value.updatedAt === "string"
    ) {
      return normalizeWorkspaceNote(value as WorkspaceNoteV1);
    }
    if (
      value.schemaVersion === 2 &&
      Array.isArray(value.entries) &&
      value.entries.every(isWorkspaceNoteEntry) &&
      typeof value.updatedAt === "string"
    ) {
      return normalizeWorkspaceNote(value as WorkspaceNote);
    }
    return null;
  } catch {
    return null;
  }
}

export function saveWorkspaceNote(note: WorkspaceNoteInput): boolean {
  try {
    const normalized = normalizeWorkspaceNote(note);
    localStorage.setItem(`${NOTE_PREFIX}${note.taskId}`, JSON.stringify(normalized));
    return true;
  } catch {
    return false;
  }
}

export function loadTemporaryTaskWorkspace(
  taskId: string,
  contentVersionId: string,
  taskVersion?: number,
): TemporaryTaskWorkspaceSnapshot | null {
  try {
    const raw = sessionStorage.getItem(`${TEMPORARY_TASK_PREFIX}${taskId}`);
    if (!raw) return null;
    const value = JSON.parse(raw) as Partial<TemporaryTaskWorkspaceSnapshot>;
    if (
      value.schemaVersion !== 1 ||
      value.taskId !== taskId ||
      value.contentVersionId !== contentVersionId ||
      !Array.isArray(value.tasks) ||
      !value.intensiveSessions ||
      typeof value.intensiveSessions !== "object" ||
      typeof value.taskCounter !== "number" ||
      !Number.isInteger(value.taskCounter) ||
      value.taskCounter < 0 ||
      typeof value.updatedAt !== "string"
    ) {
      return null;
    }
    const intensiveSessions = Object.fromEntries(
      Object.entries(value.intensiveSessions).map(([sessionId, session]) => [
        sessionId,
        {
          ...session,
          analysisProgress: restoreIntensiveProgress(session.analysisProgress, session.translation, taskVersion),
          followUps: Array.isArray(session.followUps)
            ? session.followUps.map((thread) =>
                thread.status === "asking"
                  ? {
                      ...thread,
                      status: "failed" as const,
                      error: "上次追问因离开页面中断，请重新发送。",
                    }
                  : thread,
              )
            : [],
          ...(session.phase === "analyzing"
            ? {
                phase: "attempt" as const,
                analysisError: "上次识别因离开页面中断，请重试。",
              }
            : {}),
        },
      ]),
    );
    return {
      ...(value as TemporaryTaskWorkspaceSnapshot),
      intensiveSessions,
      expandedTaskId: typeof value.expandedTaskId === "string" ? value.expandedTaskId : null,
      activeIntensiveSessionId:
        typeof value.activeIntensiveSessionId === "string" ? value.activeIntensiveSessionId : null,
    };
  } catch {
    return null;
  }
}

function restoreIntensiveProgress(
  progress: IntensiveAnalysisProgress | undefined,
  learnerTranslation: string,
  taskVersion?: number,
): IntensiveAnalysisProgress | undefined {
  if (
    !INTENSIVE_MODULE_DELIVERY_ENABLED || !progress?.runId || !progress.modules ||
    (taskVersion !== undefined && progress.taskVersion !== taskVersion)
  ) return undefined;
  const modules: IntensiveAnalysisProgress["modules"] = {};
  for (const event of Object.values(progress.modules)) {
    const update = readIntensiveModuleUpdate(event);
    if (update?.run_id !== progress.runId) continue;
    Object.assign(modules, { [update.module]: update });
  }
  // An interrupted older run could already have published the learner's answer as its reference.
  const translated = modules.translation?.result;
  if (!modules.reference && learnerTranslation && translated?.translation_review && translated.translation &&
      sameTranslation(translated.translation, learnerTranslation)) {
    delete modules.translation;
  }
  return { ...progress, modules };
}

export function saveTemporaryTaskWorkspace(snapshot: TemporaryTaskWorkspaceSnapshot): boolean {
  try {
    sessionStorage.setItem(`${TEMPORARY_TASK_PREFIX}${snapshot.taskId}`, JSON.stringify(snapshot));
    return true;
  } catch {
    return false;
  }
}
