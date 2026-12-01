"use client";

import { useRef, useState, useTransition } from "react";
import {
  ArrowLineUp,
  MagnifyingGlass,
  PlusSquare,
  Target,
  TextT,
  ThumbsDown,
  ThumbsUp,
} from "@phosphor-icons/react";

import { submitMaterialFeedback } from "../../shared/api/api";
import { HintButton } from "../../shared/ui/control-hint";
import type { AnnotationView, ReadingMaterialView, TextSelection } from "../../shared/api/contracts";
import { openIntensiveDetail } from "../../shared/api/task-api";
import type { WorkspaceNoteAnchor } from "./draft-storage";
import { locateContextMatches, type ContextMatch } from "./context-locator";
import type {
  ComponentStyleMap,
  IntensiveFollowUpTarget,
  IntensiveReadingSession,
  SentenceComponentMark,
} from "./intensive-reading";
import type { MarginTraceItem, MarginTraceProjection } from "./reading-traces";
import { IntensiveReadingPane } from "./intensive-reading-pane";
import {
  MarginTraceRail,
  ParagraphTraceActions,
  ReadingMarginTraceCanvas,
  ReadingTraceSummary,
} from "./reading-margin-traces";
import { PremeasuredAnnotatedParagraph } from "./annotated-reading-text";
import { messageFor } from "./active-workspace-shared";

export interface ReadingPaneProps {
  taskId: string;
  taskVersion: number;
  material: ReadingMaterialView;
  materialRef: React.RefObject<HTMLElement | null>;
  annotations: AnnotationView[];
  annotationDraftSelection: TextSelection | null;
  savedAnnotationId: string | null;
  undoneAnnotationParagraph: string | null;
  reducedMotion: boolean;
  annotationMode: boolean;
  traceProjection: MarginTraceProjection | null;
  marginNoteDraft: {
    draftId: string;
    anchor: WorkspaceNoteAnchor;
    text: string;
  } | null;
  onAnnotationModeChange: (active: boolean) => void;
  onSelectText: () => void;
  onSelectPassage: (selection: TextSelection, paragraphText: string, invoker: HTMLButtonElement) => void;
  onOpenTraceInTab: (item: MarginTraceItem) => void;
  onCreateParagraphNote: (paragraphId: string, textQuote: string) => void;
  onMarginNoteDraftChange: (text: string) => void;
  onSaveMarginNoteDraft: () => void;
  onCancelMarginNoteDraft: () => void;
  onPromptUncertain: () => void;
  onOpenTemporaryTask?: () => void;
  onReviewAnnotation: (annotationId: string) => void;
  onError: (message: string | null) => void;
  intensiveSession: IntensiveReadingSession | null;
  onExitIntensive: () => void;
  onIntensiveMarksChange: (marks: SentenceComponentMark[]) => void;
  onIntensiveStylesChange: (styles: ComponentStyleMap) => void;
  onIntensiveFollowUp: (target: IntensiveFollowUpTarget, question: string) => void;
}

export function ReadingPane({
  taskId,
  taskVersion,
  material,
  materialRef,
  annotations,
  annotationDraftSelection,
  savedAnnotationId,
  undoneAnnotationParagraph,
  reducedMotion,
  annotationMode,
  traceProjection,
  marginNoteDraft,
  onAnnotationModeChange,
  onSelectText,
  onSelectPassage,
  onOpenTraceInTab,
  onCreateParagraphNote,
  onMarginNoteDraftChange,
  onSaveMarginNoteDraft,
  onCancelMarginNoteDraft,
  onPromptUncertain,
  onOpenTemporaryTask,
  onReviewAnnotation,
  onError,
  intensiveSession,
  onExitIntensive,
  onIntensiveMarksChange,
  onIntensiveStylesChange,
  onIntensiveFollowUp,
}: ReadingPaneProps) {
  const [readingProgress, setReadingProgress] = useState(0);
  const [focusMode, setFocusMode] = useState(false);
  const [textScale, setTextScale] = useState<"compact" | "default" | "large">("default");
  const [locatorQuery, setLocatorQuery] = useState("");
  const [locatorMatches, setLocatorMatches] = useState<ContextMatch[]>([]);
  const [locatorSearched, setLocatorSearched] = useState(false);
  const [expandedAnnotationId, setExpandedAnnotationId] = useState<string | null>(null);
  const [materialFeedback, setMaterialFeedback] = useState<"good" | "bad" | null>(
    material.material_feedback ?? null,
  );
  const [isFeedbackPending, startFeedbackTransition] = useTransition();
  const justSaved = savedAnnotationId ? annotations.find(
    (annotation) => annotation.annotation_id === savedAnnotationId,
  ) ?? null : null;
  const locatorInputRef = useRef<HTMLInputElement>(null);
  const textScaleLabel = textScale === "compact" ? "较小" : textScale === "large" ? "较大" : "标准";

  const focusLocatedParagraph = (paragraphId: string) => {
    const paragraph = document.getElementById(`reading-paragraph-${paragraphId}`);
    paragraph?.scrollIntoView?.({
      block: "center",
      behavior: reducedMotion ? "auto" : "smooth",
    });
    paragraph?.focus({ preventScroll: true });
  };

  const locateContext = () => {
    setLocatorMatches(locateContextMatches(locatorQuery, material, annotations));
    setLocatorSearched(true);
  };

  const clearLocatedContext = () => {
    setLocatorQuery("");
    setLocatorMatches([]);
    setLocatorSearched(false);
    locatorInputRef.current?.focus();
  };

  const renderParagraph = (paragraphId: string, text: string) => (
    <PremeasuredAnnotatedParagraph
      paragraphId={paragraphId}
      text={text}
      annotations={annotations}
      draftSelection={annotationDraftSelection?.paragraphId === paragraphId ? annotationDraftSelection : null}
      justSaved={justSaved?.span.paragraph_id === paragraphId ? justSaved : null}
      justUndone={undoneAnnotationParagraph === paragraphId}
      onReviewAnnotation={onReviewAnnotation}
      expandedAnnotationId={expandedAnnotationId}
      onToggleInlineAnnotation={(annotationId) =>
        setExpandedAnnotationId((current) => current === annotationId ? null : annotationId)
      }
    />
  );

  const renderMarginDraftActions = (item: MarginTraceItem) =>
    item.kind === "draft" && item.sourceId === marginNoteDraft?.draftId ? (
      <div className="margin-note-composer" onClick={(event) => event.stopPropagation()}>
        <label className="pigfive-floating-field">
          <span className="floating-label">与原文相关的随时记</span>
          <textarea
            autoFocus
            value={marginNoteDraft.text}
            onChange={(event) => onMarginNoteDraftChange(event.target.value)}
            placeholder="写下疑问、联系或刚发现的规律…"
          />
        </label>
        <div>
          <button type="button" onClick={onCancelMarginNoteDraft}>
            取消
          </button>
          <button
            type="button"
            disabled={!marginNoteDraft.text.trim()}
            onClick={onSaveMarginNoteDraft}
          >
            留在原文旁
          </button>
        </div>
      </div>
    ) : null;

  if (intensiveSession) {
    return (
      <IntensiveReadingPane
        key={intensiveSession.id}
        taskId={taskId}
        session={intensiveSession}
        materialRef={materialRef}
        reducedMotion={reducedMotion}
        onExit={onExitIntensive}
        onMarksChange={onIntensiveMarksChange}
        onStylesChange={onIntensiveStylesChange}
        onFollowUp={onIntensiveFollowUp}
        onOpenDetail={(analysisId, kind, signal) =>
          openIntensiveDetail(taskId, taskVersion, intensiveSession.sentence, analysisId, kind, signal)
        }
      />
    );
  }

  return (
    <article
      id="reading-passage"
      className={`material-pane${focusMode ? " focus-reading" : ""}${annotationMode ? " annotation-reading" : ""}`}
      ref={materialRef}
      tabIndex={-1}
      aria-labelledby="material-title"
      onMouseUp={onSelectText}
      onKeyUp={onSelectText}
      onScroll={(event) => {
        const element = event.currentTarget;
        const available = element.scrollHeight - element.clientHeight;
        const rawProgress = available > 0 ? (element.scrollTop / available) * 100 : 100;
        setReadingProgress(Math.round(rawProgress / 5) * 5);
      }}
    >
      {!annotationMode ? (
        <a className="workspace-jump-link" href="#reading-task">前往本步任务</a>
      ) : null}
      <h1 className="sr-only">语境实验室</h1>
      <div
        className="reading-position"
        role="progressbar"
        aria-label="当前阅读位置"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={readingProgress}
      >
        <span>阅读位置</span>
        <i aria-hidden="true">
          <b style={{ transform: `scaleX(${readingProgress / 100})` }} />
        </i>
        <small>{readingProgress}%</small>
      </div>
      <div className="material-heading">
        <h2 id="material-title" lang={/\p{Script=Han}/u.test(material.title) ? undefined : "en"}>
          {material.title}
        </h2>
        <div className="reading-instruction">
          <HintButton
            id="reading-mark-difficulty"
            type="button"
            onClick={onPromptUncertain}
            hint="看不懂时，选中原文并标出卡点。"
            hintPlacement="right"
          >
            标出卡点
          </HintButton>
        </div>
      </div>
      {!annotationMode ? (
        <div className="reading-command-dock" role="group" aria-label="阅读快捷操作">
          <button
            type="button"
            aria-pressed={focusMode}
            onClick={() => setFocusMode((current) => !current)}
          >
            <Target size={17} aria-hidden="true" />
            {focusMode ? "退出专注" : "专注阅读"}
          </button>
          <HintButton id="enter-annotation-mode" type="button" aria-label="进入标注模式"
            hint="选中原文，选择标注类型，再写下你的说明。" onClick={() => onAnnotationModeChange(true)}>
            <TextT size={17} aria-hidden="true" /> 标注模式
          </HintButton>
          <button
            type="button"
            aria-label={`切换正文字号，当前${textScaleLabel}`}
            onClick={() =>
              setTextScale((current) =>
                current === "compact" ? "default" : current === "default" ? "large" : "compact",
              )
            }
          >
            字号 · {textScaleLabel}
          </button>
          {onOpenTemporaryTask ? (
            <button type="button" onClick={onOpenTemporaryTask}>
              <PlusSquare size={17} aria-hidden="true" /> 新建临时任务
            </button>
          ) : null}
        </div>
      ) : null}
      <form
        className="context-locator"
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          locateContext();
        }}
      >
        <label className="pigfive-floating-field" htmlFor="context-locator-query">
          <MagnifyingGlass size={17} aria-hidden="true" />
          <span className="floating-label">查找原文</span>
          <input
            id="context-locator-query"
            ref={locatorInputRef}
            type="search"
            value={locatorQuery}
            onChange={(event) => {
              setLocatorQuery(event.target.value);
              setLocatorMatches([]);
              setLocatorSearched(false);
            }}
            placeholder="如英文关键词、转折、定语从句"
          />
        </label>
        <button type="submit" disabled={!locatorQuery.trim()}>
          查找
        </button>
        <span className="sr-only" role="status">
          {locatorSearched
            ? (locatorMatches.length > 0 ? `找到 ${locatorMatches.length} 段原文` : "暂未找到匹配的段落")
            : null}
        </span>
        {locatorSearched ? (
          <div className="context-locator-results">
            <div className="context-locator-results-heading">
              <strong>
                {locatorMatches.length > 0 ? `定位到 ${locatorMatches.length} 处` : "暂未定位到"}
              </strong>
              <button type="button" onClick={clearLocatedContext}>清除查找</button>
            </div>
            {locatorMatches.length > 0 ? (
              <div className="context-locator-result-list">
                {locatorMatches.map((match, index) => (
                  <button
                    key={match.paragraphId}
                    type="button"
                    onClick={() => focusLocatedParagraph(match.paragraphId)}
                  >
                    <span>
                      第{" "}
                      {material.paragraphs.findIndex(
                        (item) => item.paragraph_id === match.paragraphId,
                      ) + 1}{" "}
                      段
                    </span>
                    <small>{match.reason || `匹配结果 ${index + 1}`}</small>
                  </button>
                ))}
              </div>
            ) : (
              <small>试试原文关键词，或“定语从句、转折、因果、观点”等概念。</small>
            )}
          </div>
        ) : null}
      </form>
      {annotationMode && traceProjection ? (
        <>
          <ReadingTraceSummary summary={traceProjection.summary} />
          <ReadingMarginTraceCanvas
            items={traceProjection.items}
            summary={traceProjection.summary}
            onOpenInTab={onOpenTraceInTab}
            renderActions={renderMarginDraftActions}
          />
          {traceProjection.items.length === 0 ? (
            <p className="reading-margin-empty" role="status">
              选中一句话，或在段落旁记下你的想法，痕迹会留在原文旁。
            </p>
          ) : null}
          <div className={`annotation-reading-flow reading-scale-${textScale}`}>
            {material.paragraphs.map((paragraph, index) => {
              const paragraphItems = traceProjection.items.filter(
                (item) =>
                  item.paragraphOrder === index || (index === 0 && item.paragraphOrder === null),
              );
              const glosses = traceProjection.microGlosses.filter(
                (gloss) => gloss.paragraphId === paragraph.paragraph_id,
              );
              return (
                <section className="annotation-reading-row" key={paragraph.paragraph_id}>
                  <MarginTraceRail
                    side="left"
                    items={paragraphItems.filter((item) => item.side === "left")}
                    onOpenInTab={onOpenTraceInTab}
                    renderActions={renderMarginDraftActions}
                  />
                  <div
                    className={`reading-paragraph-group${locatorMatches.some((match) => match.paragraphId === paragraph.paragraph_id) ? " context-located" : ""}`}
                    id={`reading-paragraph-${paragraph.paragraph_id}`}
                    tabIndex={-1}
                  >
                    {renderParagraph(paragraph.paragraph_id, paragraph.text)}
                    {glosses.length > 0 ? (
                      <div className="reading-micro-glosses" aria-label="本段语境义">
                        {glosses.map((gloss) => (
                          <button
                            type="button"
                            key={gloss.id}
                            onClick={() => {
                              const item = traceProjection.items.find(
                                (candidate) => candidate.sourceId === gloss.annotationId,
                              );
                              if (item) onOpenTraceInTab(item);
                            }}
                          >
                            <strong>{gloss.label}</strong>
                            <span>{gloss.textQuote}</span>
                            <small>{gloss.meanings.join("；")}</small>
                          </button>
                        ))}
                      </div>
                    ) : null}
                    <ParagraphTraceActions
                      paragraphId={paragraph.paragraph_id}
                      text={paragraph.text}
                      onCreateNote={onCreateParagraphNote}
                      onSelectPassage={onSelectPassage}
                    />
                  </div>
                  <MarginTraceRail
                    side="right"
                    items={paragraphItems.filter((item) => item.side === "right")}
                    onOpenInTab={onOpenTraceInTab}
                    renderActions={renderMarginDraftActions}
                  />
                </section>
              );
            })}
          </div>
        </>
      ) : (
        <div className={`reading-copy reading-scale-${textScale}`}>
          {material.paragraphs.map((paragraph, index) => (
            <div
              className={`reading-paragraph-group${locatorMatches.some((match) => match.paragraphId === paragraph.paragraph_id) ? " context-located" : ""}`}
              id={`reading-paragraph-${paragraph.paragraph_id}`}
              key={paragraph.paragraph_id}
              tabIndex={-1}
            >
              {renderParagraph(paragraph.paragraph_id, paragraph.text)}
              {index === 1 && material.paragraphs.length > 2 ? (
                <div className="reading-breathing-marker" role="note">
                  <span aria-hidden="true" />
                  <small>阅读呼吸点 · 抬眼看远处两秒，再继续</small>
                  <span aria-hidden="true" />
                </div>
              ) : null}
            </div>
          ))}
        </div>
      )}
      <aside className="material-feedback-card" aria-label="评价这篇文章">
        <span className="material-feedback-status" role="status">
          {isFeedbackPending ? "正在保存评价…" : materialFeedback
            ? `已记录：${materialFeedback === "good" ? "有帮助" : "没帮助"}` : null}
        </span>
        <div className="material-feedback-actions">
          {(["good", "bad"] as const).map((sentiment) => {
            const label = sentiment === "good" ? "有帮助" : "没帮助";
            const Icon = sentiment === "good" ? ThumbsUp : ThumbsDown;
            return (
              <HintButton
                key={sentiment}
                type="button"
                className={materialFeedback === sentiment ? "selected" : ""}
                aria-label={`这篇文章${label}`}
                aria-pressed={materialFeedback === sentiment}
                hint="每篇文章可评价一次，用于改进后续选材。"
                disabled={materialFeedback !== null || isFeedbackPending}
                onClick={() => {
                  onError(null);
                  startFeedbackTransition(async () => {
                    try {
                      const result = await submitMaterialFeedback(taskId, sentiment);
                      setMaterialFeedback(result.sentiment);
                    } catch (error) {
                      onError(messageFor(error));
                    }
                  });
                }}
              >
                <Icon size={18} aria-hidden="true" /> {label}
              </HintButton>
            );
          })}
        </div>
      </aside>
      {!annotationMode ? (
        <button
          className="quiet-button reading-back-top"
          type="button"
          onClick={() => {
            const behavior = reducedMotion ? "auto" : "smooth";
            materialRef.current?.scrollTo({ top: 0, behavior });
            materialRef.current?.scrollIntoView({ block: "start", behavior });
            materialRef.current?.focus({ preventScroll: true });
          }}
        >
          <ArrowLineUp size={17} aria-hidden="true" /> 回到顶部
        </button>
      ) : null}
    </article>
  );
}
