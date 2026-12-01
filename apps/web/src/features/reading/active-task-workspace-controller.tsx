"use client";

import { useEffect, useRef, useState } from "react";
import { ActiveTaskWorkspaceView } from "./active-task-workspace-view";
import {
  deriveWorkspaceTaskContext,
  type ActiveTaskWorkspaceProps,
  type WorkspaceTab,
} from "./active-workspace-shared";
import { useActiveWorkspaceStore } from "./active-workspace-store";
import { useAnnotationActions } from "./annotation-actions";
import { useSelectionActions } from "./selection-actions";
import { useTaskProgressActions } from "./task-progress-actions";
import { useTemporaryTaskActions } from "./temporary-task-actions";
import {
  createWorkspaceNavigationActions,
  useWorkspaceInteractionActions,
} from "./workspace-interaction-actions";
import { useWorkspaceViewProjection } from "./workspace-view-projection";

export function ActiveTaskWorkspace(props: ActiveTaskWorkspaceProps) {
  const model = useActiveTaskWorkspaceController(props);
  return <ActiveTaskWorkspaceView model={model} />;
}

export function useActiveTaskWorkspaceController({
  workspace,
  onWorkspaceChange,
  onTaskChange,
  onError,
  preferences,
  onTemporaryTaskComplete,
  onLearningAssetCapture,
  onSaveLearningAsset,
}: ActiveTaskWorkspaceProps) {
  const {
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
  } = useActiveWorkspaceStore({ workspace, preferences, onSaveLearningAsset });
  const annotationRequestRef = useRef<AbortController | null>(null);
  const [annotationOperationError, setAnnotationOperationError] = useState<string | null>(null);
  const [undoneAnnotationParagraph, setUndoneAnnotationParagraph] = useState<string | null>(null);
  useEffect(() => () => annotationRequestRef.current?.abort(), []);

  const resetAnnotationAnalysis = () => {
    annotationRequestRef.current?.abort();
    annotationRequestRef.current = null;
    setAnnotationAnalysis(null);
    setAnnotationAnalysisError(null);
    setIsAnnotationAnalysisPending(false);
  };
  const clearAnnotationDraft = () => {
    resetAnnotationAnalysis();
    setSelection(null);
    setOriginalSelection(null);
    setSelectionAnchor(null);
    setShowSelectionToolbar(false);
    setSavedAnnotationId(null);
    setAnnotationExplanation("");
    setAnnotationOperationError(null);
    setUndoneAnnotationParagraph(null);
    window.getSelection()?.removeAllRanges();
  };

  const {
    stageOrder,
    stageIndex,
    hasAttempt,
    latestAttempt,
    latestIntervention,
    hasUnansweredIntervention,

    linkedRevision,
    needsRevisionLink,

    interventionLabel,
  } = deriveWorkspaceTaskContext({ workspace, task });
  const allowedAnnotations = material.allowed_annotations;
  const { switchWorkspaceTab: navigateWorkspaceTab } = createWorkspaceNavigationActions({
    responsePaneRef,
    setActiveWorkspaceTab,
    setShowEarlyEndConfirm,
  });
  const switchWorkspaceTab = (tab: WorkspaceTab) => {
    if (activeWorkspaceTab === "notes" && tab !== "notes") saveActiveWorkspaceNote();
    navigateWorkspaceTab(tab);
  };
  const markSelectionUncertain = () => {
    setAnnotationKind("uncertain");
    setProgressMessage("选中原文后，点击选区旁的“标记为不确定”。");
    materialRef.current?.focus();
  };

  const {
    addTemporaryTask,
    addExplanationTemporaryTask,
    updateIntensiveSession,
    toggleTemporaryTask,
    startIntensiveReading: enterIntensiveReading,
    analyzeIntensiveReading,
    askIntensiveFollowUp,
    updateTemporaryTaskAnswer,
    completeTemporaryTaskItem,
  } = useTemporaryTaskActions({
    markSelectionUncertain,
    expandedTemporaryTaskId,
    intensiveSessions,

    material,
    onTemporaryTaskComplete,
    preferences,
    selection,
    setActiveIntensiveSessionId,
    setAnnotationMode,
    setExpandedTemporaryTaskId,
    setIntensiveSessions,
    setProgressMessage,
    setSelection,
    setSelectionAnchor,
    setShowSelectionToolbar,
    setTemporaryTasks,
    switchWorkspaceTab,
    task,
    temporaryTaskCounterRef,
    temporaryTaskSourceKeysRef,
    temporaryTasks,
    text,
  });

  const { requestAnnotationAnalysis, persistAnnotation, undoCurrentAnnotation } =
    useAnnotationActions({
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
      onAnnotationUndone: setUndoneAnnotationParagraph,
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
    });

  const { chooseAnnotationKind, keepOriginalSelection, promptUncertainSelection } =
    useWorkspaceInteractionActions({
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
    });

  const startIntensiveReading = () => {
    if (isAnnotationPersistPending) return;
    if (!preferences.temporaryTasksEnabled && selection) {
      chooseAnnotationKind("uncertain", true);
      return;
    }
    enterIntensiveReading();
    clearAnnotationDraft();
  };

  const selectionInvokerRef = useRef<HTMLButtonElement>(null);
  const { selectPassage, selectText } = useSelectionActions({
    activeWorkspaceTab,
    allowedAnnotations,
    annotationMode,
    isAnnotationPersistPending,
    preferences,
    responsePaneRef,
    resetAnnotationAnalysis,
    clearAnnotationFeedback: () => {
      setAnnotationOperationError(null);
      setUndoneAnnotationParagraph(null);
    },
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
    switchWorkspaceTab,
  });
  const changeAnnotationMode = (active: boolean) => {
    if (!active) {
      setShowSelectionToolbar(false);
      selectionInvokerRef.current = null;
    }
    setAnnotationMode(active);
    window.requestAnimationFrame(() => {
      const nextControl = active ? "annotation-mode-trigger" : "enter-annotation-mode";
      document.getElementById(nextControl)?.focus();
    });
  };

  const {
    revealGrammarHint,
    revealGrammarAnswer,
    submitGrammarCorrection,
    submitTask,
    requestMinimalHint,
    requestMoreReadingHelp,

    togglePause,
    confirmEarlyEnd,
    earlyEndError,
    openEarlyEndConfirmation,
    onWorkspaceKeyDown,
  } = useTaskProgressActions({
    addExplanationTemporaryTask,
    annotationMode,

    choice,
    chooseAnnotationKind,
    changeAnnotationMode,

    grammarCorrection,
    hasUnansweredIntervention,
    interventionLabel,
    isComposing,
    isGrammarPending,

    latestAttempt,
    latestIntervention,
    material,
    materialRef,
    needsRevisionLink,
    onError,
    onLearningAssetCapture,
    onTaskChange,
    onWorkspaceChange,
    persistNow,
    persistWorkspaceNoteNow,
    preferences,
    responsePaneRef,
    responseRef,
    showShortcuts,

    selectText,
    setChoice,

    setGrammarCorrection,
    setGrammarFeedback,
    setIsGrammarPending,
    setProgressMessage,
    setSaveState,
    setShowEarlyEndConfirm,
    setShowRevisionEditor,
    setShowShortcuts,
    setText,
    startTransition,
    task,
    text,

    workspace,
  });

  const {
    saveLabel,
    requiredSteps,
    selectedScale,
    selectedScope,
    canAnalyzeAnnotation,
    annotationAnalysisButtonLabel,
    savedAnnotations,
    expandedSavedAnnotationId,
    highlightedSavedAnnotationId,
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
  } = useWorkspaceViewProjection({
    activeWorkspaceTab,
    allowedAnnotations,
    changeAnnotationMode,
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
    reducedMotion: preferences.reducedMotion,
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
    temporaryTasks,
    text,

    workspaceNoteEntries,
  });
  return {
    material,
    task,

    choice,
    setChoice,
    text,
    setSaveState,
    selection,
    setSelection,
    originalSelection,
    selectionAnchor,
    setSelectionAnchor,
    showSelectionToolbar,
    setShowSelectionToolbar,
    annotationKind,
    annotationExplanation,
    setAnnotationExplanation,
    annotationAnalysis,
    annotationAnalysisError,
    clearAnnotationDraft,
    resetAnnotationAnalysis,
    annotationOperationError,
    undoneAnnotationParagraph,
    isAnnotationAnalysisPending,
    isAnnotationPersistPending,
    savedAnnotationId,
    activeWorkspaceTab,

    progressMessage,
    showShortcuts,
    setShowShortcuts,
    showThinkingGuide,
    setShowThinkingGuide,
    showSavedAnnotations,
    setShowSavedAnnotations,
    annotationMode,
    inlineAssistanceFocus,
    setInlineAssistanceFocus,
    temporaryTasks,
    expandedTemporaryTaskId,
    intensiveSessions,
    activeIntensiveSessionId,
    setActiveIntensiveSessionId,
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
    saveActiveWorkspaceNote,
    showEarlyEndConfirm,
    setShowEarlyEndConfirm,
    setShowRevisionEditor,
    grammarCorrection,
    setGrammarCorrection,
    grammarFeedback,
    setGrammarFeedback,
    isGrammarPending,

    isPending,
    materialRef,
    responsePaneRef,
    annotationExplanationRef,

    responseRef,
    activeIntensiveSession,
    updateWorkspaceNote,
    openMarginNoteDraft,
    saveMarginNoteDraft,
    stageOrder,
    stageIndex,
    hasAttempt,
    latestIntervention,
    hasUnansweredIntervention,

    linkedRevision,
    needsRevisionLink,

    selectText,
    selectPassage,
    selectionInvokerRef,
    chooseAnnotationKind,
    keepOriginalSelection,
    promptUncertainSelection,
    switchWorkspaceTab,

    addTemporaryTask,
    addExplanationTemporaryTask,
    updateIntensiveSession,
    toggleTemporaryTask,
    startIntensiveReading,
    analyzeIntensiveReading,
    askIntensiveFollowUp,
    updateTemporaryTaskAnswer,
    completeTemporaryTaskItem,
    requestAnnotationAnalysis,
    persistAnnotation,
    undoCurrentAnnotation,
    revealGrammarHint,
    revealGrammarAnswer,
    submitGrammarCorrection,
    submitTask,
    requestMinimalHint,
    requestMoreReadingHelp,

    togglePause,
    confirmEarlyEnd,
    earlyEndError,
    openEarlyEndConfirmation,
    onWorkspaceKeyDown,
    saveLabel,
    requiredSteps,
    allowedAnnotations,
    selectedScale,
    selectedScope,
    canAnalyzeAnnotation,
    annotationAnalysisButtonLabel,
    savedAnnotations,
    expandedSavedAnnotationId,
    highlightedSavedAnnotationId,
    toggleSavedAnnotation,
    finishSavedAnnotationHighlight,
    readingTraceProjection,
    selectedOption,
    revisionEditorCollapsed,
    showSubmittedAnswer,
    responseEditor,
    reviewAnnotation,

    isWorkspaceTabActive,

    changeAnnotationMode,
    openTraceInTab,
    workspace,
    onError,
    preferences,
  };
}

export type ActiveTaskWorkspaceModel = ReturnType<typeof useActiveTaskWorkspaceController>;
