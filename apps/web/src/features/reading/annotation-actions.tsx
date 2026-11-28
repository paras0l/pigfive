"use client";

import { ANNOTATION_LABELS } from "./annotation-kind-guide";
import { classifySelection, defaultAnalysisQuestion } from "./annotation-selection";
import { runAnnotationAnalysis, saveAnnotation, undoAnnotation } from "../../shared/api/api";
import type {
  AnnotationAnalysisView,
  AnnotationKind,
  LearnerTaskView,
  ReadingMaterialView,
  TextSelection,
} from "../../shared/api/contracts";
import { resolveIntensiveSentence } from "./intensive-reading";
import type { LearningAssetInput, LearningAssetKind } from "../materials/learning-assets-storage";
import {
  annotationTaskAnswerHint,
  shortTemporaryTaskTarget,
  type ExplanationTemporaryTask,
} from "./temporary-task-panel";

import type { Dispatch, RefObject, SetStateAction, TransitionStartFunction } from "react";
import {
  ANALYSIS_FOCUS_LABELS,
  ANALYZABLE_ANNOTATION_KINDS,
  messageFor,
} from "./active-workspace-shared";

interface AnnotationActionsContext {
  addExplanationTemporaryTask: (explanationTask: ExplanationTemporaryTask) => void;
  annotationAnalysis: AnnotationAnalysisView | null;
  annotationRequestRef: RefObject<AbortController | null>;
  annotationExplanation: string;
  annotationKind: AnnotationKind;
  isAnnotationPersistPending: boolean;

  material: ReadingMaterialView;
  onError: (message: string | null) => void;
  onLearningAssetCapture: (input: LearningAssetInput) => void;
  onTaskChange: (task: LearnerTaskView) => void;
  clearAnnotationDraft: () => void;
  setAnnotationOperationError: (message: string | null) => void;
  onAnnotationUndone: (paragraphId: string) => void;
  savedAnnotationId: string | null;
  selection: TextSelection | null;
  setAnnotationAnalysis: Dispatch<SetStateAction<AnnotationAnalysisView | null>>;
  setAnnotationAnalysisError: Dispatch<SetStateAction<string | null>>;
  setIsAnnotationAnalysisPending: Dispatch<SetStateAction<boolean>>;
  setIsAnnotationPersistPending: Dispatch<SetStateAction<boolean>>;
  setProgressMessage: Dispatch<SetStateAction<string | null>>;
  setSavedAnnotationId: Dispatch<SetStateAction<string | null>>;
  setShowSelectionToolbar: Dispatch<SetStateAction<boolean>>;
  startTransition: TransitionStartFunction;
  task: LearnerTaskView;
}

export function useAnnotationActions(context: AnnotationActionsContext) {
  const {
    addExplanationTemporaryTask,
    annotationAnalysis,
    annotationRequestRef,
    annotationExplanation,
    annotationKind,
    isAnnotationPersistPending,

    material,
    onError,
    onLearningAssetCapture,
    onTaskChange,
    clearAnnotationDraft,
    setAnnotationOperationError,
    onAnnotationUndone,
    savedAnnotationId,
    selection,
    setAnnotationAnalysis,
    setAnnotationAnalysisError,
    setIsAnnotationAnalysisPending,
    setIsAnnotationPersistPending,
    setProgressMessage,
    setSavedAnnotationId,
    setShowSelectionToolbar,
    startTransition,
    task,
  } = context;
  const requestAnnotationAnalysis = async () => {
    if (!selection || annotationRequestRef.current || !ANALYZABLE_ANNOTATION_KINDS.has(annotationKind)) return;
    const paragraphText =
      material.paragraphs.find((paragraph) => paragraph.paragraph_id === selection.paragraphId)
        ?.text ?? "";
    const scale = classifySelection(selection.textQuote, paragraphText);
    const learnerQuestion = annotationExplanation.trim() || defaultAnalysisQuestion(scale);
    const request = new AbortController();
    const startedAt = performance.now();
    annotationRequestRef.current = request;
    setAnnotationAnalysisError(null);
    setIsAnnotationAnalysisPending(true);
    try {
      const { result } = await runAnnotationAnalysis(task, selection, learnerQuestion, undefined, request.signal);
      if (request.signal.aborted) return;
      setAnnotationAnalysis(
        result.source === "model" && !result.replayed
          ? { ...result, elapsed_ms: Math.round(performance.now() - startedAt) }
          : result,
      );
      const sentence = resolveIntensiveSentence(
        selection.paragraphId,
        paragraphText,
        selection.start,
        selection.end,
      );
      const targetText = selection.textQuote.trim().split(/\s+/u).join(" ");
      addExplanationTemporaryTask({
        sourceKey: `annotation-analysis:${task.task_id}:${selection.paragraphId}:${selection.start}:${selection.end}:${learnerQuestion}`,
        taskType: "annotation_review",
        title: `“${shortTemporaryTaskTarget(targetText)}”${ANALYSIS_FOCUS_LABELS[result.focus]}自查`,
        prompt: result.next_check,
        selfCheck: "回答是否引用了当前选区，并用刚才的拆解方法完成了独立验证？",
        targetText,
        sourceText: sentence.textQuote,
        answerHint: annotationTaskAnswerHint(result.focus, targetText),
      });
    } catch (error) {
      if (request.signal.aborted) return;
      setAnnotationAnalysis(null);
      setAnnotationAnalysisError(messageFor(error));
    } finally {
      if (annotationRequestRef.current === request) {
        annotationRequestRef.current = null;
        setIsAnnotationAnalysisPending(false);
      }
    }
  };

  const persistAnnotation = ({
    analysisOverride = annotationAnalysis,
    explanationOverride,
    kindOverride = annotationKind,
  }: {
    analysisOverride?: AnnotationAnalysisView | null;
    explanationOverride?: string;
    kindOverride?: AnnotationKind;
  } = {}) => {
    if (!selection || isAnnotationPersistPending) return;
    const paragraphText =
      material.paragraphs.find((paragraph) => paragraph.paragraph_id === selection.paragraphId)
        ?.text ?? "";
    const scale = classifySelection(selection.textQuote, paragraphText);
    const explanation =
      explanationOverride?.trim() || annotationExplanation.trim() || defaultAnalysisQuestion(scale);
    const resolvedAnalysis = analysisOverride;
    onError(null);
    setAnnotationOperationError(null);
    setIsAnnotationPersistPending(true);
    startTransition(async () => {
      try {
        const currentTask = savedAnnotationId
          ? await undoAnnotation(task, savedAnnotationId)
          : task;
        const updated = await saveAnnotation(
          currentTask,
          kindOverride,
          selection,
          explanation,
          resolvedAnalysis,
        );
        onTaskChange(updated);
        const savedAnnotation = updated.annotations.at(-1);
        setSavedAnnotationId(savedAnnotation?.annotation_id ?? null);
        const assetKind: LearningAssetKind =
          kindOverride === "vocabulary"
            ? "vocabulary"
            : kindOverride === "grammar"
              ? "grammar"
              : kindOverride === "reusable_expression"
                ? "writing_expression"
                : kindOverride === "uncertain"
                  ? /词|词组|搭配/u.test(annotationExplanation)
                    ? "vocabulary"
                    : "grammar"
                  : "reading_skill";
        onLearningAssetCapture({
          kind: assetKind,
          title:
            kindOverride === "uncertain"
              ? `待巩固：${selection.textQuote.slice(0, 42)}`
              : `${ANNOTATION_LABELS[kindOverride]}：${selection.textQuote.slice(0, 42)}`,
          content: selection.textQuote,
          note: resolvedAnalysis
            ? [
                explanation,
                resolvedAnalysis.vocabulary_note
                  ? `语境义与用法：${resolvedAnalysis.vocabulary_note}`
                  : null,
                resolvedAnalysis.translation ? `选区翻译：${resolvedAnalysis.translation}` : null,
                resolvedAnalysis.grammar_structure.length > 0
                  ? `语法结构：${resolvedAnalysis.grammar_structure.join("；")}`
                  : null,
                `卡点诊断：${resolvedAnalysis.diagnosis}`,
                `拆解：${resolvedAnalysis.breakdown.join("；")}`,
                `下一步自查：${resolvedAnalysis.next_check}`,
              ]
                .filter((item): item is string => Boolean(item))
                .join("\n")
            : explanation,
          sourceTitle: material.title,
          sourceType: "annotation",
          sourceTaskId: task.task_id,
          sourceAnnotationId: savedAnnotation?.annotation_id,
          capture: {
            schemaVersion: "learning-asset-capture/v1",
            segments: [
              {
                segmentId: "source-quote",
                role: "source_quote",
                content: selection.textQuote,
                origin: "source",
              },
              {
                segmentId: "learner-interpretation",
                role: "learner_interpretation",
                content: explanation,
                origin: "learner",
              },
              ...(resolvedAnalysis
                ? [
                    {
                      segmentId: "diagnosis",
                      role: "diagnosis" as const,
                      content: resolvedAnalysis.diagnosis,
                      origin: "agent" as const,
                    },
                    {
                      segmentId: "analysis-support",
                      role: "agent_hint" as const,
                      content: [
                        resolvedAnalysis.vocabulary_note
                          ? `语境义与用法：${resolvedAnalysis.vocabulary_note}`
                          : null,
                        resolvedAnalysis.translation
                          ? `选区翻译：${resolvedAnalysis.translation}`
                          : null,
                        resolvedAnalysis.grammar_structure.length > 0
                          ? `语法结构：${resolvedAnalysis.grammar_structure.join("；")}`
                          : null,
                        `拆解：${resolvedAnalysis.breakdown.join("；")}`,
                      ]
                        .filter((item): item is string => Boolean(item))
                        .join("\n"),
                      origin: "agent" as const,
                    },
                    {
                      segmentId: "next-check",
                      role: "next_check" as const,
                      content: resolvedAnalysis.next_check,
                      origin: "agent" as const,
                    },
                  ]
                : []),
            ],
          },
        });
        setShowSelectionToolbar(false);
        setAnnotationAnalysisError(null);
        window.getSelection()?.removeAllRanges();
      } catch (error) {
        setAnnotationOperationError(`标注保存失败。${messageFor(error)}`);
      } finally {
        setIsAnnotationPersistPending(false);
      }
    });
  };

  const undoCurrentAnnotation = () => {
    if (isAnnotationPersistPending) return;
    if (!savedAnnotationId) {
      clearAnnotationDraft();
      return;
    }
    setAnnotationOperationError(null);
    setIsAnnotationPersistPending(true);
    startTransition(async () => {
      try {
        const updated = await undoAnnotation(task, savedAnnotationId);
        onTaskChange(updated);
        clearAnnotationDraft();
        if (selection) onAnnotationUndone(selection.paragraphId);
        setProgressMessage("这条标注已撤销，原文恢复为未标注状态。");
      } catch (error) {
        setAnnotationOperationError(`标注撤销失败。${messageFor(error)}`);
      } finally {
        setIsAnnotationPersistPending(false);
      }
    });
  };
  return {
    requestAnnotationAnalysis,
    persistAnnotation,
    undoCurrentAnnotation,
  };
}
