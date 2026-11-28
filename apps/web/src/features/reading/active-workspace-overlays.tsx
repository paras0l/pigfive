import { useEffectEvent, useLayoutEffect, useRef } from "react";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";

export function ActiveWorkspaceOverlays({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    task,

    selection,
    originalSelection,
    selectionAnchor,
    selectionInvokerRef,
    showSelectionToolbar,
    setShowSelectionToolbar,
    clearAnnotationDraft,
    annotationExplanation,
    annotationAnalysis,
    isAnnotationAnalysisPending,
    isAnnotationPersistPending,
    materialRef,
    progressMessage,
    activeWorkspaceTab,
    revisionEditorCollapsed,
    saveLabel,
    showShortcuts,
    setShowShortcuts,
    annotationMode,
    openMarginNoteDraft,
    chooseAnnotationKind,
    keepOriginalSelection,
    startIntensiveReading,
    allowedAnnotations,
    preferences,
  } = model;
  const selectionToolbarRef = useRef<HTMLDivElement>(null);
  const dismissOutsideSelection = useEffectEvent((target: EventTarget | null) => {
    selectionInvokerRef.current = null;
    const inEditor = target instanceof Element && target.closest(".annotation-composer");
    if (inEditor || annotationExplanation || annotationAnalysis || isAnnotationAnalysisPending || isAnnotationPersistPending) {
      setShowSelectionToolbar(false);
      return;
    }
    clearAnnotationDraft();
  });

  useLayoutEffect(() => {
    const toolbar = selectionToolbarRef.current;
    if (!toolbar || !selectionAnchor) return;
    const placeToolbar = () => {
      const { width, height } = toolbar.getBoundingClientRect();
      const edge = 12;
      const maxLeft = document.documentElement.clientWidth - width - edge;
      const maxTop = document.documentElement.clientHeight - height - edge;
      const top = selectionAnchor.top > maxTop && selectionAnchor.above !== undefined
        ? selectionAnchor.above - height
        : selectionAnchor.top;
      toolbar.style.left = `${Math.max(edge, Math.min(selectionAnchor.left, maxLeft))}px`;
      toolbar.style.top = `${Math.max(edge, Math.min(top, maxTop))}px`;
    };
    placeToolbar();
    if (selectionInvokerRef.current) toolbar.querySelector("button")?.focus({ preventScroll: true });
    // A text drag can open or reposition the toolbar on mouseup, before its click arrives.
    let pressedOutside = false;
    const onPointerDown = (event: PointerEvent) => {
      pressedOutside = event.button === 0 && !event.composedPath().includes(toolbar);
    };
    const onClick = (event: MouseEvent) => {
      const dismiss = (pressedOutside || event.detail === 0)
        && !event.composedPath().includes(toolbar);
      pressedOutside = false;
      if (dismiss) dismissOutsideSelection(event.target);
    };
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(placeToolbar);
    observer?.observe(toolbar);
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("click", onClick, true);
    window.addEventListener("resize", placeToolbar);
    return () => {
      observer?.disconnect();
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("resize", placeToolbar);
    };
  }, [selectionAnchor, selectionInvokerRef, showSelectionToolbar]);

  const closeShortcuts = () => {
    setShowShortcuts(false);
    document.getElementById("workspace-shortcut-trigger")?.focus();
  };
  return (
    <>
      {selection && selectionAnchor && showSelectionToolbar ? (
        <div
          ref={selectionToolbarRef}
          className="selection-toolbar"
          role="group"
          aria-label="选区语义工具"
          data-ui-anchor="popover"
          onKeyDown={(event) => {
            if (event.key !== "Escape") return;
            event.preventDefault();
            event.stopPropagation();
            const control = selectionInvokerRef.current;
            const invoker = control?.isConnected ? control : materialRef.current;
            selectionInvokerRef.current = null;
            clearAnnotationDraft();
            invoker?.focus();
          }}
        >
          {originalSelection ? (
            <button
              type="button"
              className="keep-original-selection"
              onClick={keepOriginalSelection}
            >
              保留原选中
            </button>
          ) : null}
          {(
            [
              ["vocabulary", "生词 / 短语"],
              ["grammar", "语法重点"],
              ["reusable_expression", "好表达"],
            ] as const
          ).map(([kind, label]) =>
            allowedAnnotations.includes(kind) ? (
              <button
                key={kind}
                type="button"
                className={`annotation-kind-${kind}`}
                onClick={() => chooseAnnotationKind(kind, true)}
              >
                {label}
              </button>
            ) : null,
          )}
          {preferences.temporaryTasksEnabled || allowedAnnotations.includes("uncertain") ? (
            <button
              type="button"
              className="annotation-kind-uncertain uncertain-action"
              title={
                preferences.temporaryTasksEnabled ? "打开临时任务，填写整句翻译" : undefined
              }
              onClick={startIntensiveReading}
            >
              {preferences.temporaryTasksEnabled ? "整句精读" : "标记为不确定"}
            </button>
          ) : null}
          {annotationMode && selection ? (
            <button
              type="button"
              className="selection-note-action"
              onClick={() => {
                openMarginNoteDraft({
                  scope: "span",
                  paragraphId: selection.paragraphId,
                  start: selection.start,
                  end: selection.end,
                  textQuote: selection.textQuote,
                });
                clearAnnotationDraft();
              }}
            >
              随时记
            </button>
          ) : null}
        </div>
      ) : null}

      <footer className="workspace-footer" data-ui-anchor="status-area">
        <span className="workspace-draft-status" role="status">{saveLabel}</span>
        <span>当前标记：{task.annotation_count} 条</span>
        <span>最高帮助：H{task.highest_hint_level}</span>
        <button
          id="workspace-shortcut-trigger"
          type="button"
          aria-expanded={showShortcuts}
          aria-controls="workspace-shortcut-panel"
          onClick={() => setShowShortcuts((current) => !current)}
        >
          快捷键
        </button>
        <span className="sr-only" aria-live="polite">
          {activeWorkspaceTab !== "task" || revisionEditorCollapsed || task.state === "paused"
            ? progressMessage
            : null}
        </span>
      </footer>

      {showShortcuts ? (
        <aside className="shortcut-panel" id="workspace-shortcut-panel" aria-labelledby="workspace-shortcut-title" data-ui-anchor="popover">
          <div className="shortcut-panel-heading">
            <strong id="workspace-shortcut-title">快捷键</strong>
            <button type="button" onClick={closeShortcuts}>关闭</button>
          </div>
          <span>Ctrl/Cmd + S：保存本地草稿</span>
          <span>Alt/Option + 1：聚焦材料</span>
          <span>Alt/Option + 2：聚焦输出</span>
          <span>Alt/Option + M：标记当前选区</span>
          <span>Alt/Option + U：标记为不确定</span>
          <span>?：展开或收起帮助</span>
          <span>Esc：关闭帮助</span>
        </aside>
      ) : null}
    </>
  );
}
