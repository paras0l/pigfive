"use client";

import {
  classifySelection,
  expandAnnotationSelectionToWordBoundaries,
  normalizeAnnotationSelection,
  recommendedAnnotationKind,
  selectionScope,
} from "./annotation-selection";
import type {
  AnnotationKind,
  TextSelection,
} from "../../shared/api/contracts";
import { type LearnerPreferences } from "../account/experience-storage";

import type { Dispatch, RefObject, SetStateAction } from "react";
import type { SelectionAnchor, WorkspaceTab } from "./active-workspace-shared";

interface SelectionActionsContext {
  activeWorkspaceTab: WorkspaceTab;
  annotationMode: boolean;
  isAnnotationPersistPending: boolean;

  preferences: LearnerPreferences;
  responsePaneRef: RefObject<HTMLElement | null>;
  resetAnnotationAnalysis: () => void;
  clearAnnotationFeedback: () => void;
  selection: TextSelection | null;
  selectionInvokerRef: RefObject<HTMLButtonElement | null>;
  savedAnnotationId: string | null;
  setAnnotationExplanation: Dispatch<SetStateAction<string>>;
  setAnnotationKind: Dispatch<SetStateAction<AnnotationKind>>;
  setInlineAssistanceFocus: Dispatch<
    SetStateAction<"evidence" | "logic" | "meaning" | "structure" | null>
  >;
  setOriginalSelection: Dispatch<SetStateAction<TextSelection | null>>;
  setProgressMessage: Dispatch<SetStateAction<string | null>>;
  setSavedAnnotationId: Dispatch<SetStateAction<string | null>>;
  setSelection: Dispatch<SetStateAction<TextSelection | null>>;
  setSelectionAnchor: Dispatch<SetStateAction<SelectionAnchor | null>>;
  setShowSelectionToolbar: Dispatch<SetStateAction<boolean>>;
  allowedAnnotations: AnnotationKind[];
  switchWorkspaceTab: (tab: WorkspaceTab) => void;
}

export function useSelectionActions(context: SelectionActionsContext) {
  const {
    activeWorkspaceTab,
    annotationMode,
    isAnnotationPersistPending,

    preferences,
    responsePaneRef,
    resetAnnotationAnalysis,
    clearAnnotationFeedback,
    selection,
    selectionInvokerRef,
    savedAnnotationId,
    setAnnotationExplanation,
    setAnnotationKind,
    setInlineAssistanceFocus,
    setOriginalSelection,
    setProgressMessage,
    setSavedAnnotationId,
    setSelection,
    setSelectionAnchor,
    setShowSelectionToolbar,
    allowedAnnotations,
    switchWorkspaceTab,
  } = context;
  const stageSelection = (
    nextSelection: TextSelection,
    anchor: { left: number; top: number; bottom: number },
    paragraphText: string,
    originalSelection: TextSelection | null = null,
  ) => {
    if (isAnnotationPersistPending) return false;
    const sameDraft = !savedAnnotationId && selection?.paragraphId === nextSelection.paragraphId &&
      selection.start === nextSelection.start && selection.end === nextSelection.end;
    const scale = classifySelection(nextSelection.textQuote, paragraphText);
    const recommendedKind = recommendedAnnotationKind(scale);
    setSelection(nextSelection);
    setOriginalSelection(originalSelection);
    if (!sameDraft) {
      setSavedAnnotationId(null);
      setAnnotationExplanation("");
      resetAnnotationAnalysis();
      clearAnnotationFeedback();
      if (allowedAnnotations.includes(recommendedKind)) setAnnotationKind(recommendedKind);
      const proactiveFocus = selectionScope(scale) === "word_or_phrase" ? "meaning" : "structure";
      setInlineAssistanceFocus(preferences.assistanceMode === "proactive" ? proactiveFocus : null);
    }
    setSelectionAnchor({
      left: anchor.left,
      top: anchor.bottom + 10,
      above: anchor.top - 10,
    });
    setShowSelectionToolbar(true);
    setProgressMessage(
      selectionScope(scale) === "word_or_phrase"
        ? "识别为单词或短语：已优先推荐生词解释与语境义。"
        : "识别为句子或段落：已优先推荐整句翻译与语法结构。",
    );
    if (activeWorkspaceTab !== "annotations") {
      switchWorkspaceTab("annotations");
    } else if (!annotationMode && !sameDraft) {
      window.requestAnimationFrame(() => responsePaneRef.current?.scrollTo({ top: 0 }));
    }
    return true;
  };
  const selectText = () => {
    const browserSelection = window.getSelection();
    if (!browserSelection || browserSelection.rangeCount === 0 || browserSelection.isCollapsed) {
      return false;
    }
    const range = browserSelection.getRangeAt(0);
    const startElement =
      range.startContainer.nodeType === Node.ELEMENT_NODE
        ? (range.startContainer as Element)
        : range.startContainer.parentElement;
    const endElement =
      range.endContainer.nodeType === Node.ELEMENT_NODE
        ? (range.endContainer as Element)
        : range.endContainer.parentElement;
    const startParagraph = startElement?.closest<HTMLElement>("[data-paragraph-id]");
    const endParagraph = endElement?.closest<HTMLElement>("[data-paragraph-id]");
    if (!startParagraph || startParagraph !== endParagraph) {
      setProgressMessage("首版标记需要限制在同一段落内，请缩小选区。");
      return false;
    }
    if (startElement?.closest("[data-annotation-ui]") || endElement?.closest("[data-annotation-ui]")) return false;
    const prefix = range.cloneRange();
    prefix.selectNodeContents(startParagraph);
    prefix.setEnd(range.startContainer, range.startOffset);
    const normalizedSelection = normalizeAnnotationSelection(
      rangeSourceText(range),
      rangeSourceText(prefix).length,
    );
    if (!normalizedSelection.textQuote || normalizedSelection.textQuote.length > 1000) return false;
    const wholeParagraph = document.createRange();
    wholeParagraph.selectNodeContents(startParagraph);
    const paragraphText = rangeSourceText(wholeParagraph);
    const adjustedSelection = expandAnnotationSelectionToWordBoundaries(
      paragraphText,
      normalizedSelection,
    );
    const paragraphId = startParagraph.dataset.paragraphId ?? "";
    const selectionRect = range.getBoundingClientRect();
    const nextOriginalSelection =
      adjustedSelection.start === normalizedSelection.start &&
      adjustedSelection.end === normalizedSelection.end
        ? null
        : { paragraphId, ...normalizedSelection };
    const staged = stageSelection(
      { paragraphId, ...adjustedSelection },
      selectionRect,
      paragraphText,
      nextOriginalSelection,
    );
    if (staged && nextOriginalSelection) {
      setProgressMessage(
        `已自动补全为完整单词“${adjustedSelection.textQuote}”；需要时可保留原选中。`,
      );
    }
    if (staged) selectionInvokerRef.current = null;
    return staged;
  };
  const selectPassage = (
    nextSelection: TextSelection,
    paragraphText: string,
    invoker: HTMLButtonElement,
  ) => {
    if (!nextSelection.textQuote || nextSelection.textQuote.length > 1000) return;
    window.getSelection()?.removeAllRanges();
    if (stageSelection(nextSelection, invoker.getBoundingClientRect(), paragraphText)) {
      selectionInvokerRef.current = invoker;
    }
  };
  return { selectPassage, selectText };
}

function rangeSourceText(range: Range) {
  const contents = range.cloneContents();
  contents.querySelectorAll("[data-annotation-ui]").forEach((node) => node.remove());
  return contents.textContent ?? "";
}
