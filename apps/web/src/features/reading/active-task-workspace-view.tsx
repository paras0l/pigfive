"use client";

import { useLayoutEffect, useRef } from "react";
import { TRAINING_STAGE_LABELS } from "../progress/learning-experience-display";
import { AnnotationModeControls } from "./annotation-mode-controls";
import { ReadingPane } from "./reading-material-pane";
import { ResizableTaskGrid } from "../../shared/ui/resizable-task-grid";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";
import { ActiveWorkspaceAnnotationPanel } from "./active-workspace-annotation-panel";
import {
  ActiveWorkspaceNotesPanel,
  ActiveWorkspaceTemporaryPanel,
} from "./active-workspace-notes-panel";
import { ActiveWorkspaceOverlays } from "./active-workspace-overlays";
import { navigateWorkspaceTabs } from "./active-workspace-shared";
import { ActiveWorkspaceTaskPanel } from "./active-workspace-task-panel";
import { LearningSkillGuide } from "./learning-skill-guide";

export function ActiveTaskWorkspaceView({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    material,
    task,
    selection,
    savedAnnotationId,
    undoneAnnotationParagraph,
    showSelectionToolbar,
    activeWorkspaceTab,
    annotationMode,
    temporaryTasks,
    activeIntensiveSessionId,
    setActiveIntensiveSessionId,
    workspaceNoteEntries,
    marginNoteDraft,
    setMarginNoteDraft,
    isPending,
    materialRef,
    responsePaneRef,
    activeIntensiveSession,
    openMarginNoteDraft,
    saveMarginNoteDraft,
    stageOrder,
    stageIndex,
    selectText,
    selectPassage,
    promptUncertainSelection,
    switchWorkspaceTab,
    addTemporaryTask,
    updateIntensiveSession,
    askIntensiveFollowUp,
    togglePause,
    onWorkspaceKeyDown,
    saveLabel,
    savedAnnotations,
    readingTraceProjection,
    reviewAnnotation,
    changeAnnotationMode,
    openTraceInTab,
    workspace,
    onError,
    preferences,
  } = model;
  const imported = material.content_type === "imported_reading";
  const showAnnotationComposer = annotationMode && selection && !showSelectionToolbar && activeWorkspaceTab === "annotations";
  const isPaused = task.state === "paused";
  const pausedTitleRef = useRef<HTMLHeadingElement>(null);
  const tabListRef = useRef<HTMLDivElement>(null);
  const wasPaused = useRef(false);

  useLayoutEffect(() => {
    const list = tabListRef.current;
    const selected = list?.querySelector<HTMLButtonElement>('[aria-selected="true"]');
    if (!list || !selected) return;

    const revealSelected = () => {
      if (list.scrollWidth <= list.clientWidth) return;
      const start = selected.offsetLeft;
      const end = start + selected.offsetWidth;
      if (start < list.scrollLeft) list.scrollTo({ left: start });
      else if (end > list.scrollLeft + list.clientWidth) list.scrollTo({ left: end - list.clientWidth });
    };
    revealSelected();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(revealSelected);
    observer?.observe(list);
    for (const tab of list.querySelectorAll('[role="tab"]')) observer?.observe(tab);
    selected.addEventListener("click", revealSelected);
    return () => {
      observer?.disconnect();
      selected.removeEventListener("click", revealSelected);
    };
  }, [activeWorkspaceTab, annotationMode, isPaused, preferences.temporaryTasksEnabled]);

  useLayoutEffect(() => {
    if (!isPaused && !wasPaused.current) return;
    wasPaused.current = isPaused;
    const target = isPaused ? pausedTitleRef.current : materialRef.current;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView?.({ block: isPaused ? "center" : "start", inline: "nearest", behavior: "instant" });
  }, [isPaused, materialRef]);
  return (
    <main
      className={`workspace-shell comfort-${preferences.readingComfort}${preferences.reducedMotion ? " reduced-motion" : ""}${annotationMode ? " annotation-mode-active" : ""}${showAnnotationComposer ? " annotation-mode-composer-open" : ""}`}
      onKeyDown={onWorkspaceKeyDown}
      data-ui-anchor="task-workspace"
    >
      {annotationMode ? (
        <AnnotationModeControls onExit={() => changeAnnotationMode(false)} />
      ) : null}
      <header className="workspace-header" data-ui-anchor="workspace-header">
        <div className="stage-heading">
          <p className="eyebrow">{TRAINING_STAGE_LABELS[workspace.run.stage]}</p>
          <h1>{imported ? "阅读导入文章" : "先留下你的判断，再请求帮助"}</h1>
        </div>
        <div className="workspace-status">
          {preferences.temporaryTasksEnabled ? (
            <button
              type="button"
              className="quiet-button temporary-task-trigger"
              onClick={addTemporaryTask}
            >
              + 新增临时任务
            </button>
          ) : null}
          <button type="button" className="quiet-button" onClick={togglePause} disabled={isPending}>
            {task.state === "paused" ? "继续训练" : "休息一下"}
          </button>
        </div>
      </header>

      <div className="stage-progress" role="group" aria-label="阅读进度">
        {stageOrder.map((stage, index) => (
          <span
            key={stage}
            className={index < stageIndex ? "done" : index === stageIndex ? "current" : ""}
            aria-current={index === stageIndex ? "step" : undefined}
          >
            {TRAINING_STAGE_LABELS[stage]}
          </span>
        ))}
      </div>

      {task.state === "paused" ? (
        <section className="paused-panel" aria-labelledby="paused-title" data-ui-anchor="card">
          <p className="step-label">安静暂停</p>
          <h2 id="paused-title" ref={pausedTitleRef} tabIndex={-1}>训练已暂停</h2>
          <p>
            恢复后会回到当前任务。{saveLabel}。
          </p>
          <button
            className="primary-button"
            type="button"
            onClick={togglePause}
            disabled={isPending}
          >
            {isPending ? "正在恢复…" : "准备好后继续"}
          </button>
        </section>
      ) : (
        <ResizableTaskGrid
          className="reading-grid"
          defaultSplit={64}
          storageKey="pigfive:workspace-split:reading:v1"
          separatorLabel="调整阅读材料与任务区宽度"
        >
          <ReadingPane
            taskId={task.task_id}
            taskVersion={task.version}
            material={material}
            materialRef={materialRef}
            annotations={savedAnnotations}
            annotationDraftSelection={savedAnnotationId ? null : selection}
            savedAnnotationId={savedAnnotationId}
            undoneAnnotationParagraph={undoneAnnotationParagraph}
            reducedMotion={preferences.reducedMotion}
            annotationMode={annotationMode}
            traceProjection={readingTraceProjection}
            marginNoteDraft={marginNoteDraft}
            onAnnotationModeChange={changeAnnotationMode}
            onSelectText={selectText}
            onSelectPassage={selectPassage}
            onOpenTraceInTab={openTraceInTab}
            onCreateParagraphNote={(paragraphId, textQuote) =>
              openMarginNoteDraft({
                scope: "paragraph",
                paragraphId,
                start: null,
                end: null,
                textQuote,
              })
            }
            onMarginNoteDraftChange={(text) =>
              setMarginNoteDraft((current) => (current ? { ...current, text } : current))
            }
            onSaveMarginNoteDraft={saveMarginNoteDraft}
            onCancelMarginNoteDraft={() => setMarginNoteDraft(null)}
            onPromptUncertain={promptUncertainSelection}
            onOpenTemporaryTask={preferences.temporaryTasksEnabled ? addTemporaryTask : undefined}
            onReviewAnnotation={reviewAnnotation}
            onError={onError}
            intensiveSession={activeIntensiveSession}
            onExitIntensive={() => {
              const session = activeIntensiveSession;
              setActiveIntensiveSessionId(null);
              if (session) {
                window.requestAnimationFrame(() => {
                  document
                    .getElementById(`reading-paragraph-${session.sentence.paragraphId}`)
                    ?.focus({ preventScroll: true });
                });
              }
            }}
            onIntensiveMarksChange={(marks) => {
              if (!activeIntensiveSessionId) return;
              updateIntensiveSession(activeIntensiveSessionId, (current) => {
                if (current.phase === "analyzing") return current;
                return {
                  ...current,
                  marks,
                  analysis: null,
                  analysisProgress: undefined,
                  analysisTiming: undefined,
                  analysisError: null,
                  followUps: [],
                  phase: "attempt",
                };
              });
            }}
            onIntensiveStylesChange={(styles) => {
              if (!activeIntensiveSessionId) return;
              updateIntensiveSession(activeIntensiveSessionId, (current) => ({
                ...current,
                styles,
              }));
            }}
            onIntensiveFollowUp={(target, question) => {
              if (!activeIntensiveSessionId) return;
              void askIntensiveFollowUp(activeIntensiveSessionId, target, question);
            }}
          />

          <section
            id="reading-task"
            className="response-pane"
            ref={responsePaneRef}
            tabIndex={-1}
            aria-label={annotationMode ? "当前标注" : "任务与学习记录"}
            data-ui-anchor="context-panel"
          >
            {!annotationMode ? (
              <a className="workspace-jump-link" href="#reading-passage">返回阅读材料</a>
            ) : null}
            <div
              ref={tabListRef}
              className="workspace-tabs"
              role="tablist"
              aria-label="任务与学习记录"
              onKeyDown={navigateWorkspaceTabs}
            >
              <button
                id="workspace-tab-task"
                type="button"
                role="tab"
                aria-selected={activeWorkspaceTab === "task"}
                aria-controls="workspace-panel-task"
                tabIndex={activeWorkspaceTab === "task" ? 0 : -1}
                onClick={() => switchWorkspaceTab("task")}
              >
                {imported ? (material.exercises.length ? "习题" : "阅读进度") : "本步任务"}
              </button>
              <button
                id="workspace-tab-annotations"
                type="button"
                role="tab"
                aria-selected={activeWorkspaceTab === "annotations"}
                aria-controls="workspace-panel-annotations"
                tabIndex={activeWorkspaceTab === "annotations" ? 0 : -1}
                onClick={() => switchWorkspaceTab("annotations")}
              >
                标注
                <span>{savedAnnotations.length}</span>
              </button>
              {preferences.temporaryTasksEnabled ? (
                <button
                  id="workspace-tab-temporary"
                  type="button"
                  role="tab"
                  aria-selected={activeWorkspaceTab === "temporary"}
                  aria-controls="workspace-panel-temporary"
                  tabIndex={activeWorkspaceTab === "temporary" ? 0 : -1}
                  onClick={() => switchWorkspaceTab("temporary")}
                >
                  临时任务
                  <span
                    aria-label={`已完成 ${temporaryTasks.filter((item) => item.completed).length} 个，共 ${temporaryTasks.length} 个`}
                  >
                    {temporaryTasks.filter((item) => item.completed).length}/{temporaryTasks.length}
                  </span>
                </button>
              ) : null}
              <button
                id="workspace-tab-notes"
                type="button"
                role="tab"
                aria-selected={activeWorkspaceTab === "notes"}
                aria-controls="workspace-panel-notes"
                tabIndex={activeWorkspaceTab === "notes" ? 0 : -1}
                onClick={() => switchWorkspaceTab("notes")}
              >
                随时记
                {workspaceNoteEntries.some((entry) => entry.text.trim()) ? (
                  <span aria-label={`已有 ${workspaceNoteEntries.length} 条笔记`}>
                    {workspaceNoteEntries.length}
                  </span>
                ) : null}
              </button>
            </div>

            {imported ? null : (
              <div hidden={annotationMode || activeWorkspaceTab !== "task"}>
                <LearningSkillGuide key={task.task_id} taskId={task.task_id} />
              </div>
            )}
            <div className="reading-tab-content">
              <ActiveWorkspaceTaskPanel model={model} />

              <ActiveWorkspaceAnnotationPanel model={model} />

              <ActiveWorkspaceTemporaryPanel model={model} />

              <ActiveWorkspaceNotesPanel model={model} />
            </div>
          </section>
        </ResizableTaskGrid>
      )}

      <ActiveWorkspaceOverlays model={model} />
    </main>
  );
}
