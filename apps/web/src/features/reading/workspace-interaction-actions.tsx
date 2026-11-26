"use client";

import { classifySelection, recommendedAnnotationKind } from "./annotation-selection";
import type {
  AnnotationKind,
  ReadingMaterialView,
  TextSelection,
} from "../../shared/api/contracts";
import type { Dispatch, RefObject, SetStateAction } from "react";
import type { WorkspaceTab } from "./active-workspace-shared";

interface WorkspaceInteractionActionsContext {
  allowedAnnotations: AnnotationKind[];
  isAnnotationPersistPending: boolean;

  material: ReadingMaterialView;
  materialRef: RefObject<HTMLElement | null>;
  originalSelection: TextSelection | null;
  responsePaneRef: RefObject<HTMLElement | null>;
  annotationExplanationRef: RefObject<HTMLTextAreaElement | null>;

  resetAnnotationAnalysis: () => void;
  setAnnotationKind: Dispatch<SetStateAction<AnnotationKind>>;

  setOriginalSelection: Dispatch<SetStateAction<TextSelection | null>>;
  setProgressMessage: Dispatch<SetStateAction<string | null>>;
  setSelection: Dispatch<SetStateAction<TextSelection | null>>;
  setShowSelectionToolbar: Dispatch<SetStateAction<boolean>>;
}

export function useWorkspaceInteractionActions(context: WorkspaceInteractionActionsContext) {
  const {
    allowedAnnotations,
    isAnnotationPersistPending,

    material,
    materialRef,
    originalSelection,
    responsePaneRef,
    annotationExplanationRef,

    resetAnnotationAnalysis,
    setAnnotationKind,

    setOriginalSelection,
    setProgressMessage,
    setSelection,
    setShowSelectionToolbar,
  } = context;

  const chooseAnnotationKind = (kind: AnnotationKind, fromSelectionToolbar = false) => {
    if (isAnnotationPersistPending) return;
    setAnnotationKind(kind);
    resetAnnotationAnalysis();
    setShowSelectionToolbar(false);
    if (fromSelectionToolbar) {
      window.requestAnimationFrame(() => {
        responsePaneRef.current?.scrollTo({ top: 0 });
        annotationExplanationRef.current?.focus();
      });
    }
  };

  const keepOriginalSelection = () => {
    if (!originalSelection || isAnnotationPersistPending) return;
    const paragraphText = material.paragraphs.find(
      (paragraph) => paragraph.paragraph_id === originalSelection.paragraphId,
    )?.text;
    const scale = classifySelection(originalSelection.textQuote, paragraphText ?? "");
    setSelection(originalSelection);
    setOriginalSelection(null);
    resetAnnotationAnalysis();
    const recommendedKind = recommendedAnnotationKind(scale);
    if (allowedAnnotations.includes(recommendedKind)) setAnnotationKind(recommendedKind);
    setProgressMessage(`已保留你的原选区“${originalSelection.textQuote}”。`);
  };

  const promptUncertainSelection = () => {
    setAnnotationKind("uncertain");
    setProgressMessage("先在左侧选中看不懂的原文，再点选区旁的“仍没看懂”。");
    materialRef.current?.focus();
  };

  return {
    chooseAnnotationKind,
    keepOriginalSelection,
    promptUncertainSelection,
  };
}

interface WorkspaceNavigationActionsContext {
  responsePaneRef: RefObject<HTMLElement | null>;
  setActiveWorkspaceTab: Dispatch<SetStateAction<WorkspaceTab>>;
  setShowEarlyEndConfirm: Dispatch<SetStateAction<boolean>>;
}

export function createWorkspaceNavigationActions({
  responsePaneRef,
  setActiveWorkspaceTab,
  setShowEarlyEndConfirm,
}: WorkspaceNavigationActionsContext) {
  const switchWorkspaceTab = (tab: WorkspaceTab) => {
    if (tab !== "task") setShowEarlyEndConfirm(false);
    setActiveWorkspaceTab(tab);
    window.requestAnimationFrame(() => responsePaneRef.current?.scrollTo({ top: 0 }));
  };

  return { switchWorkspaceTab };
}
