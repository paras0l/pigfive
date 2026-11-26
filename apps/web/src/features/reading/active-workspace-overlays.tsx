import { useLayoutEffect, useRef } from "react";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";

export function ActiveWorkspaceOverlays({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    task,

    selection,
    originalSelection,
    selectionAnchor,
    selectionInvokerRef,
    showSelectionToolbar,
    clearAnnotationDraft,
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
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(placeToolbar);
    observer?.observe(toolbar);
    window.addEventListener("resize", placeToolbar);
    return () => {
      observer?.disconnect();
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
              {annotationMode && preferences.temporaryTasksEnabled ? "整句精读" : "仍没看懂"}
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
