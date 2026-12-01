"use client";

import { useEffect, useLayoutEffect, useRef, useState, useTransition } from "react";

import { createClientToken } from "../../shared/ui/client-id";
import type {
  AnnotationAnalysisView,
  AnnotationKind,
  TextSelection,
} from "../../shared/api/contracts";
import {
  loadDraft,
  loadTemporaryTaskWorkspace,
  loadWorkspaceNote,
  saveDraft,
  saveTemporaryTaskWorkspace,
  saveWorkspaceNote,
  workspaceNoteText,
  type WorkspaceNoteAnchor,
  type WorkspaceNoteEntry,
} from "./draft-storage";
import { invalidateIntensiveReadingProgress, type IntensiveReadingSession } from "./intensive-reading";
import { attemptDraft } from "./workspace-domain";
import { type TemporaryTaskItem } from "./temporary-task-panel";

import type { ActiveTaskWorkspaceProps } from "./active-workspace-shared";
import { type SelectionAnchor, type WorkspaceTab } from "./active-workspace-shared";

type NoteAssetState = "saving" | "saved" | "failed";

function workspaceNoteAssetKey(entry: WorkspaceNoteEntry) {
  return JSON.stringify([entry.noteId, entry.text.trimEnd()]);
}

export function useActiveWorkspaceStore({
  workspace,
  preferences,
  onSaveLearningAsset,
}: Pick<ActiveTaskWorkspaceProps, "workspace" | "preferences" | "onSaveLearningAsset">) {
  const { material, task } = workspace;
  const restoredAttempt = attemptDraft(task.attempts.at(-1));
  const [stored] = useState(() => loadDraft(workspace));
  const [storedTemporaryWorkspace] = useState(() =>
    loadTemporaryTaskWorkspace(task.task_id, task.current_content_version_id, task.version),
  );
  const initialLatestAttempt = task.attempts.at(-1);
  const initialLatestIntervention = task.interventions.at(-1);
  const canRestoreLocalDraft =
    !initialLatestAttempt ||
    initialLatestAttempt.attempt_version_id === initialLatestIntervention?.input_attempt_version_id;
  const [choice, setChoice] = useState(
    canRestoreLocalDraft ? (stored?.choice ?? restoredAttempt.choice) : restoredAttempt.choice,
  );
  const [text, setText] = useState(
    canRestoreLocalDraft ? (stored?.text ?? restoredAttempt.text) : restoredAttempt.text,
  );
  const [saveState, setSaveState] = useState<"clean" | "pending" | "local" | "memory">(
    canRestoreLocalDraft && stored ? "local" : "clean",
  );
  const [selection, setSelection] = useState<TextSelection | null>(null);
  const [originalSelection, setOriginalSelection] = useState<TextSelection | null>(null);
  const [selectionAnchor, setSelectionAnchor] = useState<SelectionAnchor | null>(null);
  const [showSelectionToolbar, setShowSelectionToolbar] = useState(false);
  const [annotationKind, setAnnotationKind] = useState<AnnotationKind>("vocabulary");
  const [annotationExplanation, setAnnotationExplanation] = useState("");
  const [annotationAnalysis, setAnnotationAnalysis] = useState<AnnotationAnalysisView | null>(null);
  const [annotationAnalysisError, setAnnotationAnalysisError] = useState<string | null>(null);
  const [isAnnotationAnalysisPending, setIsAnnotationAnalysisPending] = useState(false);
  const [isAnnotationPersistPending, setIsAnnotationPersistPending] = useState(false);
  const [savedAnnotationId, setSavedAnnotationId] = useState<string | null>(null);
  const storedIntensiveId = storedTemporaryWorkspace?.activeIntensiveSessionId ?? null;
  const restoredIntensiveSessionId =
    preferences.temporaryTasksEnabled &&
    storedIntensiveId &&
    storedTemporaryWorkspace?.intensiveSessions[storedIntensiveId] &&
    storedTemporaryWorkspace.tasks.some((item) => item.intensiveSessionId === storedIntensiveId)
      ? storedIntensiveId
      : null;
  const [activeWorkspaceTab, setActiveWorkspaceTab] = useState<WorkspaceTab>(
    restoredIntensiveSessionId ? "temporary" : "task",
  );
  const [progressMessage, setProgressMessage] = useState<string | null>(null);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [showThinkingGuide, setShowThinkingGuide] = useState(false);
  const [showSavedAnnotations, setShowSavedAnnotations] = useState(true);
  const [annotationMode, setAnnotationMode] = useState(false);
  const [inlineAssistanceFocus, setInlineAssistanceFocus] = useState<
    "meaning" | "structure" | "logic" | "evidence" | null
  >(null);
  const [temporaryTasks, setTemporaryTasks] = useState<TemporaryTaskItem[]>(
    storedTemporaryWorkspace?.tasks ?? [],
  );
  const [expandedTemporaryTaskId, setExpandedTemporaryTaskId] = useState<string | null>(
    restoredIntensiveSessionId
      ? (storedTemporaryWorkspace?.intensiveSessions[restoredIntensiveSessionId]?.taskItemId ?? null)
      : (storedTemporaryWorkspace?.expandedTaskId ?? null),
  );
  const [intensiveSessions, setIntensiveSessions] = useState<
    Record<string, IntensiveReadingSession>
  >(storedTemporaryWorkspace?.intensiveSessions ?? {});
  const [intensiveTaskVersion, setIntensiveTaskVersion] = useState(task.version);
  if (intensiveTaskVersion !== task.version) {
    setIntensiveTaskVersion(task.version);
    setIntensiveSessions((sessions) => Object.fromEntries(
      Object.entries(sessions).map(([id, session]) => [
        id,
        invalidateIntensiveReadingProgress(session, task.version),
      ]),
    ));
  }
  const [activeIntensiveSessionId, setActiveIntensiveSessionId] = useState<string | null>(
    restoredIntensiveSessionId,
  );
  const temporaryTaskSourceKeysRef = useRef(
    new Set(
      (storedTemporaryWorkspace?.tasks ?? []).flatMap((item) =>
        item.sourceKey ? [item.sourceKey] : [],
      ),
    ),
  );
  const [storedWorkspaceNote] = useState(() =>
    loadWorkspaceNote(task.task_id, task.current_content_version_id),
  );
  const [workspaceNoteEntries, setWorkspaceNoteEntries] = useState<WorkspaceNoteEntry[]>(
    storedWorkspaceNote?.entries ?? [],
  );
  const [activeWorkspaceNoteId, setActiveWorkspaceNoteId] = useState<string | null>(
    storedWorkspaceNote?.entries[0]?.noteId ?? null,
  );
  const [marginNoteDraft, setMarginNoteDraft] = useState<{
    draftId: string;
    anchor: WorkspaceNoteAnchor;
    text: string;
  } | null>(null);
  const activeWorkspaceNote =
    workspaceNoteEntries.find((entry) => entry.noteId === activeWorkspaceNoteId) ?? null;
  const workspaceNote = activeWorkspaceNote?.text ?? "";
  const [noteSaveState, setNoteSaveState] = useState<"clean" | "pending" | "local" | "memory">(
    storedWorkspaceNote ? "local" : "clean",
  );
  const cacheSnapshotRef = useRef({
    choice,
    text,
    workspaceNoteEntries,
    saveState,
    noteSaveState,
  });
  const [noteAssetStates, setNoteAssetStates] = useState<Record<string, NoteAssetState>>({});
  const savingOrSavedNotes = useRef(new Set<string>());
  const noteAssetState = activeWorkspaceNote
    ? noteAssetStates[workspaceNoteAssetKey(activeWorkspaceNote)]
    : undefined;
  const [showEarlyEndConfirm, setShowEarlyEndConfirm] = useState(false);
  const [showRevisionEditor, setShowRevisionEditor] = useState(
    Boolean(
      canRestoreLocalDraft && initialLatestAttempt && stored &&
      (stored.choice !== restoredAttempt.choice || stored.text !== restoredAttempt.text),
    ),
  );
  const [isComposing, setIsComposing] = useState(false);
  const [grammarCorrection, setGrammarCorrection] = useState("");
  const [grammarFeedback, setGrammarFeedback] = useState<string | null>(null);
  const [isGrammarPending, setIsGrammarPending] = useState(false);

  const [isPending, startTransition] = useTransition();
  const materialRef = useRef<HTMLElement>(null);
  const responsePaneRef = useRef<HTMLElement>(null);
  const responseRef = useRef<HTMLTextAreaElement>(null);
  const annotationExplanationRef = useRef<HTMLTextAreaElement>(null);

  const temporaryTaskCounterRef = useRef(storedTemporaryWorkspace?.taskCounter ?? 0);
  const activeIntensiveSession = preferences.temporaryTasksEnabled && activeIntensiveSessionId
    ? (intensiveSessions[activeIntensiveSessionId] ?? null)
    : null;

  useEffect(() => {
    if (!annotationMode) return;
    document.body.classList.add("annotation-mode-open");
    return () => document.body.classList.remove("annotation-mode-open");
  }, [annotationMode]);

  useEffect(() => {
    saveTemporaryTaskWorkspace({
      schemaVersion: 1,
      taskId: task.task_id,
      contentVersionId: task.current_content_version_id,
      tasks: temporaryTasks,
      expandedTaskId: expandedTemporaryTaskId,
      intensiveSessions,
      activeIntensiveSessionId,
      taskCounter: temporaryTaskCounterRef.current,
      updatedAt: new Date().toISOString(),
    });
  }, [
    activeIntensiveSessionId,
    expandedTemporaryTaskId,
    intensiveSessions,
    task.current_content_version_id,
    task.task_id,
    temporaryTasks,
  ]);

  useLayoutEffect(() => {
    cacheSnapshotRef.current = {
      choice,
      text,
      workspaceNoteEntries,
      saveState,
      noteSaveState,
    };
  }, [choice, noteSaveState, saveState, text, workspaceNoteEntries]);

  useEffect(
    () => () => {
      const cached = cacheSnapshotRef.current;
      if (cached.saveState === "pending" || cached.saveState === "memory") {
        saveDraft({
          schemaVersion: 1,
          taskId: task.task_id,
          contentVersionId: task.current_content_version_id,
          choice: cached.choice,
          text: cached.text,
          updatedAt: new Date().toISOString(),
        });
      }
      if (cached.noteSaveState === "pending" || cached.noteSaveState === "memory") {
        saveWorkspaceNote({
          schemaVersion: 2,
          taskId: task.task_id,
          contentVersionId: task.current_content_version_id,
          entries: cached.workspaceNoteEntries,
          text: workspaceNoteText(cached.workspaceNoteEntries),
          updatedAt: new Date().toISOString(),
        });
      }
    },
    [task.current_content_version_id, task.task_id],
  );

  useEffect(() => {
    if (saveState !== "pending") return;
    const timer = window.setTimeout(() => {
      const saved = saveDraft({
        schemaVersion: 1,
        taskId: task.task_id,
        contentVersionId: task.current_content_version_id,
        choice,
        text,
        updatedAt: new Date().toISOString(),
      });
      setSaveState(saved ? "local" : "memory");
    }, 450);
    return () => window.clearTimeout(timer);
  }, [choice, saveState, task.current_content_version_id, task.task_id, text]);

  useEffect(() => {
    if (noteSaveState !== "pending") return;
    const timer = window.setTimeout(() => {
      const saved = saveWorkspaceNote({
        schemaVersion: 2,
        taskId: task.task_id,
        contentVersionId: task.current_content_version_id,
        entries: workspaceNoteEntries,
        text: workspaceNoteText(workspaceNoteEntries),
        updatedAt: new Date().toISOString(),
      });
      setNoteSaveState(saved ? "local" : "memory");
    }, 500);
    return () => window.clearTimeout(timer);
  }, [noteSaveState, task.current_content_version_id, task.task_id, workspaceNoteEntries]);

  const persistNow = () => {
    if (saveState === "clean" && (task.attempts.length > 0 || (!choice && !text.trim()))) return;
    const saved = saveDraft({
      schemaVersion: 1,
      taskId: task.task_id,
      contentVersionId: task.current_content_version_id,
      choice,
      text,
      updatedAt: new Date().toISOString(),
    });
    setSaveState(saved ? "local" : "memory");
  };

  const archiveWorkspaceNote = (entry: WorkspaceNoteEntry | null) => {
    if (!entry || !entry.text.trim()) return;
    const key = workspaceNoteAssetKey(entry);
    if (savingOrSavedNotes.current.has(key)) return;
    savingOrSavedNotes.current.add(key);
    setNoteAssetStates((current) => ({ ...current, [key]: "saving" }));
    const quote = entry.anchor.scope === "article" ? null : entry.anchor.textQuote;
    const quotedSource = quote
      ? `## 原文\n\n${quote.split("\n").map((line) => `> ${line}`).join("\n")}\n\n`
      : "";
    const sourceTitle = Array.from(material.title).slice(0, 234).join("");
    void onSaveLearningAsset({
      kind: "reading_skill",
      title: `随时记 · ${sourceTitle}`,
      tags: ["随时记"],
      sourceTitle,
      sourceType: "task",
      sourceTaskId: task.task_id,
      taskNoteId: `${task.current_content_version_id}:${entry.noteId}`,
      note: `${quotedSource}## 随时记\n\n${entry.text.trimEnd()}`,
    }).then(
      () => setNoteAssetStates((current) => ({ ...current, [key]: "saved" })),
      () => {
        savingOrSavedNotes.current.delete(key);
        setNoteAssetStates((current) => ({ ...current, [key]: "failed" }));
      },
    );
  };

  const persistLocalWorkspaceNotes = (entries: WorkspaceNoteEntry[]) => {
    if (entries.length === 0) return;
    const saved = saveWorkspaceNote({
      schemaVersion: 2,
      taskId: task.task_id,
      contentVersionId: task.current_content_version_id,
      entries,
      text: workspaceNoteText(entries),
      updatedAt: new Date().toISOString(),
    });
    setNoteSaveState(saved ? "local" : "memory");
  };

  const saveActiveWorkspaceNote = () => {
    persistLocalWorkspaceNotes(workspaceNoteEntries);
    archiveWorkspaceNote(activeWorkspaceNote);
  };

  const persistWorkspaceNoteNow = () => {
    persistLocalWorkspaceNotes(workspaceNoteEntries);
    workspaceNoteEntries.forEach(archiveWorkspaceNote);
  };

  const updateWorkspaceNote = (value: string | ((current: string) => string)) => {
    const now = new Date().toISOString();
    const currentEntry = workspaceNoteEntries.find(
      (entry) => entry.noteId === activeWorkspaceNoteId,
    );
    const noteId = currentEntry?.noteId ?? `note-${createClientToken()}`;
    const nextText = typeof value === "function" ? value(currentEntry?.text ?? "") : value;
    if (!currentEntry) setActiveWorkspaceNoteId(noteId);
    setWorkspaceNoteEntries((current) => {
      if (currentEntry) {
        return current.map((entry) =>
          entry.noteId === currentEntry.noteId
            ? { ...entry, text: nextText, updatedAt: now }
            : entry,
        );
      }
      return [
        ...current,
        {
          noteId,
          text: nextText,
          anchor: { scope: "article" },
          createdAt: now,
          updatedAt: now,
        },
      ];
    });
    setNoteSaveState("pending");
  };

  const openMarginNoteDraft = (anchor: WorkspaceNoteAnchor) => {
    setMarginNoteDraft({
      draftId: `margin-note-${createClientToken()}`,
      anchor,
      text: "",
    });
  };

  const saveMarginNoteDraft = () => {
    if (!marginNoteDraft?.text.trim()) return;
    const now = new Date().toISOString();
    const entry: WorkspaceNoteEntry = {
      noteId: `note-${createClientToken()}`,
      text: marginNoteDraft.text.trimEnd(),
      anchor: marginNoteDraft.anchor,
      createdAt: now,
      updatedAt: now,
    };
    const entries = [...workspaceNoteEntries, entry];
    setWorkspaceNoteEntries(entries);
    setActiveWorkspaceNoteId(entry.noteId);
    setMarginNoteDraft(null);
    persistLocalWorkspaceNotes(entries);
    archiveWorkspaceNote(entry);
    setProgressMessage("这条随时记已贴在原文旁，也能在“随时记”Tab 中继续编辑。");
  };
  return {
    material,
    task,

    choice,
    setChoice,
    text,
    setText,
    saveState,
    setSaveState,
    selection,
    setSelection,
    originalSelection,
    setOriginalSelection,
    selectionAnchor,
    setSelectionAnchor,
    showSelectionToolbar,
    setShowSelectionToolbar,
    annotationKind,
    setAnnotationKind,
    annotationExplanation,
    setAnnotationExplanation,
    annotationAnalysis,
    setAnnotationAnalysis,
    annotationAnalysisError,
    setAnnotationAnalysisError,
    isAnnotationAnalysisPending,
    setIsAnnotationAnalysisPending,
    isAnnotationPersistPending,
    setIsAnnotationPersistPending,
    savedAnnotationId,
    setSavedAnnotationId,
    activeWorkspaceTab,
    setActiveWorkspaceTab,

    progressMessage,
    setProgressMessage,
    showShortcuts,
    setShowShortcuts,
    showThinkingGuide,
    setShowThinkingGuide,
    showSavedAnnotations,
    setShowSavedAnnotations,
    annotationMode,
    setAnnotationMode,
    inlineAssistanceFocus,
    setInlineAssistanceFocus,
    temporaryTasks,
    setTemporaryTasks,
    expandedTemporaryTaskId,
    setExpandedTemporaryTaskId,
    intensiveSessions,
    setIntensiveSessions,
    activeIntensiveSessionId,
    setActiveIntensiveSessionId,
    temporaryTaskSourceKeysRef,
    workspaceNoteEntries,
    setWorkspaceNoteEntries,
    activeWorkspaceNoteId,
    setActiveWorkspaceNoteId,
    marginNoteDraft,
    setMarginNoteDraft,
    activeWorkspaceNote,
    workspaceNote,
    noteSaveState,
    noteAssetState,
    showEarlyEndConfirm,
    setShowEarlyEndConfirm,
    showRevisionEditor,
    setShowRevisionEditor,
    isComposing,
    setIsComposing,
    grammarCorrection,
    setGrammarCorrection,
    grammarFeedback,
    setGrammarFeedback,
    isGrammarPending,
    setIsGrammarPending,

    isPending,
    startTransition,
    materialRef,
    responsePaneRef,
    responseRef,
    annotationExplanationRef,

    temporaryTaskCounterRef,
    activeIntensiveSession,
    persistNow,
    persistWorkspaceNoteNow,
    saveActiveWorkspaceNote,
    updateWorkspaceNote,
    openMarginNoteDraft,
    saveMarginNoteDraft,
  };
}

export type ActiveWorkspaceStore = ReturnType<typeof useActiveWorkspaceStore>;
