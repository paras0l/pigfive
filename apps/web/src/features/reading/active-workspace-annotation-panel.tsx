"use client";

import { ANNOTATION_LABELS } from "./annotation-kind-guide";
import { SavedAnnotations } from "./task-evidence-panels";
import { InlineAssistancePanel } from "./task-support-panels";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { AiSkeleton } from "../../shared/ui/ai-skeleton";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";
import {
  ANALYSIS_FOCUS_LABELS,
  UNCERTAINTY_REASONS,
} from "./active-workspace-shared";

export function ActiveWorkspaceAnnotationPanel({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    material,

    selection,
    clearAnnotationDraft,
    annotationKind,
    annotationExplanation,
    setAnnotationExplanation,
    annotationAnalysis,
    resetAnnotationAnalysis,
    annotationAnalysisError,
    annotationOperationError,
    isAnnotationAnalysisPending,
    isAnnotationPersistPending,
    savedAnnotationId,
    showSavedAnnotations,
    setShowSavedAnnotations,
    annotationMode,
    inlineAssistanceFocus,
    setInlineAssistanceFocus,
    isPending,
    annotationExplanationRef,
    materialRef,
    chooseAnnotationKind,
    requestAnnotationAnalysis,
    persistAnnotation,
    undoCurrentAnnotation,
    allowedAnnotations,
    canAnalyzeAnnotation,
    annotationAnalysisButtonLabel,
    savedAnnotations,
    expandedSavedAnnotationId,
    highlightedSavedAnnotationId,
    toggleSavedAnnotation,
    finishSavedAnnotationHighlight,
    isWorkspaceTabActive,
    preferences,
  } = model;
  if (!isWorkspaceTabActive("annotations")) return null;
  const draftLocked = isAnnotationPersistPending || Boolean(savedAnnotationId);
  const analysisDisabled = draftLocked || isAnnotationAnalysisPending || isPending;
  const cancelAnnotation = () => {
    materialRef.current?.focus({ preventScroll: true });
    clearAnnotationDraft();
  };

  return (
    <div
      id="workspace-panel-annotations"
      className="workspace-tab-panel"
      role="tabpanel"
      aria-labelledby="workspace-tab-annotations"
    >
      {selection ? (
        <section
          className="annotation-composer"
          aria-labelledby="annotation-title"
          data-ui-anchor="composer"
        >
          <div className="annotation-composer-heading">
            <div key={`${selection.paragraphId}:${selection.start}:${selection.end}`} data-feedback-highlight={!savedAnnotationId || undefined}>
              <p className="step-label">{savedAnnotationId ? "原文标注已保存" : "标注选中的原文"}</p>
              <h3 id="annotation-title" className="annotation-current-quote" lang="en" tabIndex={-1}>“{selection.textQuote}”</h3>
            </div>
            <button
              type="button"
              className="icon-button"
              aria-label={savedAnnotationId ? "关闭标注编辑" : "取消本次标记"}
              disabled={isAnnotationPersistPending}
              onClick={cancelAnnotation}
            >
              ×
            </button>
          </div>
          <div className="annotation-types" role="group" aria-label="标记类型">
            {allowedAnnotations.map((kind) => (
              <button
                key={kind}
                type="button"
                className={`annotation-kind-${kind}${annotationKind === kind ? " selected" : ""}`}
                aria-pressed={annotationKind === kind}
                disabled={draftLocked}
                onClick={() => {
                  if (annotationKind !== kind) chooseAnnotationKind(kind);
                }}
              >
                {ANNOTATION_LABELS[kind]}
              </button>
            ))}
          </div>
          {annotationKind === "uncertain" && !draftLocked ? (
            <div className="uncertainty-reasons" role="group" aria-label="看不懂的原因">
              <span>卡在哪里？</span>
              {UNCERTAINTY_REASONS.map(([label, explanation]) => (
                <button
                  key={label}
                  type="button"
                  onClick={() => {
                    if (!annotationExplanation.trim()) {
                      setAnnotationExplanation(explanation);
                      resetAnnotationAnalysis();
                    }
                    window.requestAnimationFrame(() => annotationExplanationRef.current?.focus());
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : null}
          <label className="pigfive-floating-field">
            <span className="floating-label">{canAnalyzeAnnotation ? "你想重点解决什么？" : "为什么这样标？"}</span>
            <textarea
              ref={annotationExplanationRef}
              value={annotationExplanation}
              readOnly={draftLocked}
              onChange={(event) => {
                setAnnotationExplanation(event.target.value);
                resetAnnotationAnalysis();
              }}
              placeholder={
                annotationKind === "vocabulary"
                  ? "先写下你猜的语境义；需要时再点击下方查词。"
                  : annotationKind === "grammar"
                    ? "写下你观察到的主干、从句或修饰关系。"
                    : annotationKind === "uncertain"
                      ? "选一个卡点作为开头，再补充具体词、结构或关系。"
                      : "写下你的判断。标记数量不算进步，解释才让思考可见。"
              }
            />
          </label>
          {!draftLocked ? (
            <p className="annotation-draft-notice">
              换一处原文前请先保存。新选区会清除这条未保存的说明和分析。
            </p>
          ) : null}
          {preferences.assistanceMode !== "quiet" && !savedAnnotationId ? (
            <details className="annotation-assistance" key={`${selection.paragraphId}:${selection.start}:${selection.end}`}>
              <summary>选区辅助</summary>
              <InlineAssistancePanel
                selection={selection}
                material={material}
                focus={inlineAssistanceFocus}
                onFocus={setInlineAssistanceFocus}
              />
            </details>
          ) : null}
          {canAnalyzeAnnotation ? (
            <div className="annotation-analysis-flow">
              <div className="annotation-analysis-action">
                <button
                  className="analysis-button"
                  type="button"
                  onClick={() => {
                    if (!analysisDisabled) void requestAnnotationAnalysis();
                  }}
                  aria-disabled={analysisDisabled}
                >
                  {annotationAnalysisButtonLabel}
                </button>
              </div>
              <div className="annotation-result-slot">
                <div className="action-feedback-status" role="status">
                  {isAnnotationAnalysisPending ? "正在分析当前选区…" : annotationAnalysis ? "当前选区分析已就绪" : null}
                </div>
                {annotationAnalysisError ? (
                  <p className="annotation-analysis-error" role="alert">
                    {annotationAnalysisError} 你的文字仍保留，可稍后重试。
                  </p>
                ) : null}
                {annotationAnalysis ? (
                  <article
                    key={annotationAnalysis.analysis_id}
                    className="annotation-analysis-result"
                  >
                    <header data-feedback-highlight>
                      <span>{ANALYSIS_FOCUS_LABELS[annotationAnalysis.focus]}</span>
                      {typeof annotationAnalysis.learning_count === "number" ? (
                        <span
                          className="vocabulary-learning-count"
                          aria-label={`这个词是第${annotationAnalysis.learning_count}次学习`}
                        >
                          第{annotationAnalysis.learning_count}次学习
                        </span>
                      ) : null}
                      <small>
                        {annotationAnalysis.analysis_status === "resolved"
                          ? "已验证分析"
                          : annotationAnalysis.analysis_status === "review_required"
                            ? "待验证建议"
                            : "分析指引（已拒答）"}
                      </small>
                      <AiElapsed milliseconds={annotationAnalysis.elapsed_ms} />
                    </header>
                    {annotationAnalysis.vocabulary_note ? (
                      <div className="annotation-primary-help vocabulary-help">
                        <strong>语境义、词性与搭配</strong>
                        <p>{annotationAnalysis.vocabulary_note}</p>
                      </div>
                    ) : null}
                    {annotationAnalysis.translation ? (
                      <div className="annotation-primary-help translation-help">
                        <strong>当前选区完整翻译</strong>
                        <p>{annotationAnalysis.translation}</p>
                      </div>
                    ) : null}
                    {annotationAnalysis.grammar_structure.length > 0 ? (
                      <div className="annotation-grammar-structure">
                        <strong>
                          {annotationAnalysis.analysis_status === "resolved"
                            ? "语法结构"
                            : "候选结构 / 自查步骤"}
                        </strong>
                        <ol>
                          {annotationAnalysis.grammar_structure.map((item) => (
                            <li key={item}>{item}</li>
                          ))}
                        </ol>
                      </div>
                    ) : null}
                    <p>{annotationAnalysis.diagnosis}</p>
                    <ol>
                      {annotationAnalysis.breakdown.map((step) => (
                        <li key={step}>{step}</li>
                      ))}
                    </ol>
                    <div className="annotation-next-check">
                      <strong>下一步自查</strong>
                      <p>{annotationAnalysis.next_check}</p>
                    </div>
                    <small className="annotation-analysis-boundary">
                      {annotationAnalysis.boundary_note}
                    </small>
                  </article>
                ) : isAnnotationAnalysisPending ? (
                  <div className="annotation-analysis-result">
                    <AiSkeleton />
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
          <div className="annotation-save-row">
            <span className="action-feedback-status" role="status">
              {isAnnotationPersistPending
                ? savedAnnotationId ? "正在撤销标注…" : "正在保存标注与解释…"
                : savedAnnotationId
                  ? "标注与解释已保存"
                  : "写下自己的解释后再保存"}
            </span>
            <button
              className="primary-button"
              type="button"
              onClick={() =>
                persistAnnotation({
                  analysisOverride: annotationAnalysis,
                  explanationOverride: annotationExplanation,
                  kindOverride: annotationKind,
                })
              }
              disabled={
                !annotationExplanation.trim() ||
                Boolean(savedAnnotationId) ||
                isPending ||
                isAnnotationAnalysisPending ||
                isAnnotationPersistPending
              }
            >
              {annotationAnalysis ? "保存标注与分析" : "保存语义标注"}
            </button>
            <button
              className="secondary-button annotation-undo-button"
              data-annotation-action={savedAnnotationId ? "undo" : "cancel"}
              type="button"
              onClick={savedAnnotationId ? undoCurrentAnnotation : cancelAnnotation}
              disabled={isPending || isAnnotationAnalysisPending || isAnnotationPersistPending}
            >
              {savedAnnotationId ? "撤销标注" : "取消本次标注"}
            </button>
          </div>
          {annotationOperationError ? (
            <p className="annotation-analysis-error" role="alert">{annotationOperationError}</p>
          ) : null}
        </section>
      ) : null}

      {!annotationMode ? (
        <SavedAnnotations
          annotations={savedAnnotations}
          paragraphIds={material.paragraphs.map((paragraph) => paragraph.paragraph_id)}
          expanded={showSavedAnnotations}
          expandedAnnotationId={expandedSavedAnnotationId}
          highlightedAnnotationId={highlightedSavedAnnotationId}
          onToggle={() => setShowSavedAnnotations((current) => !current)}
          onToggleAnnotation={toggleSavedAnnotation}
          onAnnotationHighlightEnd={finishSavedAnnotationHighlight}
        />
      ) : null}
    </div>
  );
}
