"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { classifySelection, selectionScope } from "./annotation-selection";
import type {
  AnnotationKind,
  AttemptView,
  InterventionView,
  LearnerTaskView,
  ReadingMaterialView,
  RevisionView,
  TextSelection,
} from "../../shared/api/contracts";
import { type WorkspaceNoteAnchor, type WorkspaceNoteEntry } from "./draft-storage";
import {
  buildMarginTraceProjection,
  type MarginTraceItem,
  type MarginTraceProjection,
} from "./reading-traces";
import { type TemporaryTaskItem } from "./temporary-task-panel";

import type { Dispatch, RefObject, SetStateAction } from "react";
import {
  ANALYZABLE_ANNOTATION_KINDS,
  GRAMMAR_STEP_LABELS,
  type WorkspaceTab,
} from "./active-workspace-shared";

interface WorkspaceViewProjectionContext {
  allowedAnnotations: AnnotationKind[];
  changeAnnotationMode: (active: boolean) => void;

  activeWorkspaceTab: WorkspaceTab;
  annotationExplanation: string;
  annotationKind: AnnotationKind;
  choice: string;

  hasAttempt: boolean;
  hasUnansweredIntervention: boolean;
  interventionLabel: string;
  isPending: boolean;

  latestAttempt: AttemptView | undefined;
  latestIntervention: InterventionView | undefined;

  linkedRevision: RevisionView | undefined;
  marginNoteDraft: {
    draftId: string;
    anchor: WorkspaceNoteAnchor;
    text: string;
  } | null;
  material: ReadingMaterialView;
  reducedMotion: boolean;
  responseRef: RefObject<HTMLTextAreaElement | null>;

  saveState: "clean" | "pending" | "local" | "memory";
  selection: TextSelection | null;
  setActiveWorkspaceNoteId: Dispatch<SetStateAction<string | null>>;
  setIsComposing: Dispatch<SetStateAction<boolean>>;
  setSaveState: Dispatch<SetStateAction<"clean" | "pending" | "local" | "memory">>;
  setShowSavedAnnotations: Dispatch<SetStateAction<boolean>>;
  setText: Dispatch<SetStateAction<string>>;
  showRevisionEditor: boolean;
  switchWorkspaceTab: (tab: WorkspaceTab) => void;
  task: LearnerTaskView;
  temporaryTasks: TemporaryTaskItem[];
  text: string;

  workspaceNoteEntries: WorkspaceNoteEntry[];
}

export function useWorkspaceViewProjection(context: WorkspaceViewProjectionContext) {
  const {
    changeAnnotationMode,

    activeWorkspaceTab,
    annotationExplanation,
    annotationKind,
    choice,

    hasAttempt,
    hasUnansweredIntervention,
    interventionLabel,
    isPending,

    latestAttempt,
    latestIntervention,

    linkedRevision,
    marginNoteDraft,
    material,
    reducedMotion,
    responseRef,

    saveState,
    selection,
    setActiveWorkspaceNoteId,
    setIsComposing,
    setSaveState,
    setShowSavedAnnotations,
    setText,
    showRevisionEditor,
    switchWorkspaceTab,
    task,
    text,

    workspaceNoteEntries,
  } = context;
  const [savedAnnotation, setSavedAnnotation] = useState<{
    id: string;
    fromReader: boolean;
  } | null>(null);
  const revealedAnnotation = useRef<typeof savedAnnotation>(null);

  useEffect(() => {
    if (activeWorkspaceTab !== "annotations" || !savedAnnotation?.fromReader) return;
    if (revealedAnnotation.current === savedAnnotation) return;
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(`saved-annotation-trigger-${savedAnnotation.id}`);
      if (!target) return;
      const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView?.({
        block: "center",
        inline: "nearest",
        behavior: reducedMotion || prefersReducedMotion ? "instant" : "smooth",
      });
      target.focus({ preventScroll: true });
      revealedAnnotation.current = savedAnnotation;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [activeWorkspaceTab, reducedMotion, savedAnnotation]);

  const saveLabel = {
    clean: hasAttempt ? "作答已保存" : "尚未产生本地草稿",
    pending: "正在保存草稿…",
    local: "草稿已保存在此电脑",
    memory: "草稿暂存在当前页面，离开后可能丢失",
  }[saveState];

  const requiredSteps = material.content_type === "imported_reading" ? [] : [
    {
      label: GRAMMAR_STEP_LABELS[material.grammar_challenge.task_kind],
      complete: material.grammar_challenge.status === "resolved",
    },
    { label: "选择一个判断", complete: Boolean(choice) || hasAttempt },
    {
      label: "用自己的话解释证据关系",
      complete: Boolean(text.trim()) || hasAttempt,
    },
    ...(task.task_type === "matched_reading"
      ? [
          {
            label: "保存至少 1 条带解释的原文标记",
            complete: task.annotation_count > 0,
          },
        ]
      : []),
    { label: "保存第一次判断 V1", complete: hasAttempt },
    ...(latestIntervention
      ? [
          {
            label: `根据 ${interventionLabel} 提交修改版`,
            complete: Boolean(
              latestAttempt &&
              latestAttempt.attempt_version_id !== latestIntervention.input_attempt_version_id,
            ),
          },
          {
            label: "保留反馈与修改记录",
            complete: Boolean(linkedRevision),
          },
        ]
      : []),
  ];

  const selectedParagraphText = selection
    ? (material.paragraphs.find((paragraph) => paragraph.paragraph_id === selection.paragraphId)
        ?.text ?? "")
    : "";
  const selectedScale = selection
    ? classifySelection(selection.textQuote, selectedParagraphText)
    : null;
  const selectedScope = selectedScale ? selectionScope(selectedScale) : null;
  const canAnalyzeAnnotation = ANALYZABLE_ANNOTATION_KINDS.has(annotationKind);
  const annotationAnalysisButtonLabel =
    selectedScope === "word_or_phrase" ? "查语境义与搭配" : "整句翻译 + 语法结构";
  const savedAnnotations = useMemo(() => task.annotations ?? [], [task.annotations]);
  const readingTraceProjection = useMemo<MarginTraceProjection | null>(() => {
    const readingMaterial = material;
    return buildMarginTraceProjection({
      paragraphs: readingMaterial.paragraphs.map((paragraph) => ({
        paragraphId: paragraph.paragraph_id,
        text: paragraph.text,
      })),
      annotations: savedAnnotations,
      notes: workspaceNoteEntries,
      draft: marginNoteDraft
        ? {
            draftId: marginNoteDraft.draftId,
            anchor: marginNoteDraft.anchor,
            content: marginNoteDraft.text || "写下与这段原文相关的想法…",
          }
        : selection
          ? {
              draftId: "current-selection",
              anchor: {
                scope: "span",
                paragraphId: selection.paragraphId,
                start: selection.start,
                end: selection.end,
                textQuote: selection.textQuote,
              },
              content: annotationExplanation || "正在选择标注类型",
              annotationKind,
            }
          : null,
    });
  }, [
    annotationExplanation,
    annotationKind,

    marginNoteDraft,
    material,
    savedAnnotations,
    selection,
    workspaceNoteEntries,
  ]);
  const selectedOption = material.content_type === "imported_reading"
    ? undefined
    : material.question.options.find((option) => option.option_id === choice);
  const revisionEditorCollapsed = hasUnansweredIntervention && !showRevisionEditor;
  const showSubmittedAnswer = hasAttempt && (!hasUnansweredIntervention || revisionEditorCollapsed);
  const responseEditor = material.content_type === "imported_reading" ? null : (
    <div
      className={`response-editor${showSubmittedAnswer ? " saved-response" : ""}`}
      data-ui-anchor="composer"
    >
      <label className="pigfive-floating-field">
        <span className="floating-label">
          我的解释 · V{showSubmittedAnswer ? task.attempts.length : task.attempts.length + 1}
        </span>
        <textarea
          id="response-editor-text"
          ref={responseRef}
          value={text}
          readOnly={showSubmittedAnswer}
          disabled={isPending}
          placeholder={"不要抄整句。用自己的话说明：这段原文为什么支持你的选择？"}
          onCompositionStart={() => setIsComposing(true)}
          onCompositionEnd={() => setIsComposing(false)}
          onChange={(event) => {
            setText(event.target.value);
            setSaveState("pending");
          }}
        />
      </label>
    </div>
  );

  const reviewAnnotation = (annotationId: string) => {
    changeAnnotationMode(false);
    setSavedAnnotation({ id: annotationId, fromReader: true });
    setShowSavedAnnotations(true);
    switchWorkspaceTab("annotations");
  };
  const toggleSavedAnnotation = (annotationId: string) => {
    setSavedAnnotation((current) =>
      current?.id === annotationId ? null : { id: annotationId, fromReader: false },
    );
  };
  const finishSavedAnnotationHighlight = (annotationId: string) => {
    setSavedAnnotation((current) =>
      current?.id === annotationId && current.fromReader
        ? { id: annotationId, fromReader: false }
        : current,
    );
  };

  const isWorkspaceTabActive = (tab: WorkspaceTab) => activeWorkspaceTab === tab;
  const openTraceInTab = (item: MarginTraceItem) => {
    if (!item.lookup) return;
    if (item.lookup.tab === "annotations") {
      reviewAnnotation(item.lookup.recordId);
      return;
    }
    changeAnnotationMode(false);
    setActiveWorkspaceNoteId(item.lookup.recordId);
    switchWorkspaceTab("notes");
    window.requestAnimationFrame(() => {
      document.getElementById(`workspace-note-${item.lookup?.recordId}`)?.focus();
    });
  };
  return {
    saveLabel,
    requiredSteps,
    selectedParagraphText,
    selectedScale,
    selectedScope,
    canAnalyzeAnnotation,
    annotationAnalysisButtonLabel,
    savedAnnotations,
    expandedSavedAnnotationId: savedAnnotation?.id ?? null,
    highlightedSavedAnnotationId: savedAnnotation?.fromReader ? savedAnnotation.id : null,
    toggleSavedAnnotation,
    finishSavedAnnotationHighlight,
    readingTraceProjection,
    selectedOption,
    revisionEditorCollapsed,
    showSubmittedAnswer,
    responseEditor,
    reviewAnnotation,

    isWorkspaceTabActive,

    openTraceInTab,
  };
}
