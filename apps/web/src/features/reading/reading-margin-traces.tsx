import { memo, type ReactNode, useMemo } from "react";

import type { TextSelection } from "../../shared/api/contracts";
import { normalizeAnnotationSelection } from "./annotation-selection";
import { sentenceRanges } from "./intensive-reading";
import type {
  MarginTraceItem,
  ReadingTraceSide,
  ReadingTraceSummary as ReadingTraceSummaryValue,
} from "./reading-traces";

const ANNOTATION_KIND_LABELS: Record<string, string> = {
  vocabulary: "生词",
  grammar: "语法",
  claim: "观点",
  evidence: "证据",
  logic: "逻辑",
  uncertain: "待确认",
  reusable_expression: "好表达",
};

export interface MarginTraceRailProps {
  side: ReadingTraceSide;
  items: MarginTraceItem[];
  activeTraceId?: string | null;
  onActivateTrace?: (item: MarginTraceItem) => void;
  onOpenInTab?: (item: MarginTraceItem) => void;
  renderActions?: (item: MarginTraceItem) => ReactNode;
}

export interface ReadingMarginTraceCanvasProps {
  items: MarginTraceItem[];
  summary: ReadingTraceSummaryValue;
  activeTraceId?: string | null;
  onActivateTrace?: (item: MarginTraceItem) => void;
  onOpenInTab?: (item: MarginTraceItem) => void;
  renderActions?: (item: MarginTraceItem) => ReactNode;
}

export function ParagraphTraceActions({
  paragraphId,
  text,
  onCreateNote,
  onSelectPassage,
}: {
  paragraphId: string;
  text: string;
  onCreateNote: (paragraphId: string, text: string) => void;
  onSelectPassage: (selection: TextSelection, paragraphText: string, invoker: HTMLButtonElement) => void;
}) {
  const paragraph = normalizeAnnotationSelection(text, 0);
  const sentences = sentenceRanges(text).filter(({ start, end }) => end - start <= 1000);
  return (
    <div className="paragraph-trace-actions">
      <button
        type="button"
        className="paragraph-note-trigger"
        onClick={() => onCreateNote(paragraphId, text)}
      >
        在这段旁记一句
      </button>
      {paragraph.textQuote.length <= 1000 ? (
        <button
          type="button"
          className="paragraph-note-trigger"
          onClick={(event) => onSelectPassage({ paragraphId, ...paragraph }, text, event.currentTarget)}
        >
          将整段设为语义标记
        </button>
      ) : null}
      {sentences.length > 1 || (sentences.length === 1 && paragraph.textQuote.length > 1000) ? (
        <details className="paragraph-sentence-picker">
          <summary className="paragraph-note-trigger">选择一句原文</summary>
          <ul aria-label="本段可标记的原文句子">
            {sentences.map(({ start, end }) => {
              const textQuote = text.slice(start, end);
              return (
                <li key={start}>
                  <button
                    type="button"
                    lang="en"
                    onClick={(event) =>
                      onSelectPassage({ paragraphId, start, end, textQuote }, text, event.currentTarget)
                    }
                  >
                    {textQuote}
                  </button>
                </li>
              );
            })}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

function traceTypeLabel(item: MarginTraceItem) {
  if (item.kind === "note") return "随时记";
  if (item.kind === "draft") return "当前选区";
  return item.annotationKind ? (ANNOTATION_KIND_LABELS[item.annotationKind] ?? "标注") : "标注";
}

function traceLocationLabel(item: MarginTraceItem) {
  if (item.anchorAvailability === "article") return "本篇随想";
  if (item.paragraphOrder !== null) return `第 ${item.paragraphOrder + 1} 段`;
  return "原文位置待确认";
}

function traceLookupLabel(item: MarginTraceItem) {
  if (!item.lookup) return null;
  return item.lookup.tab === "annotations" ? "在标注中查看" : "在随时记中查看";
}

export const ReadingTraceSummary = memo(function ReadingTraceSummary({
  summary,
}: {
  summary: ReadingTraceSummaryValue;
}) {
  return (
    <p className="reading-trace-summary" aria-live="polite">
      本篇留下 <strong>{summary.annotationCount}</strong> 处标注
      <span aria-hidden="true"> · </span>
      <strong>{summary.noteCount}</strong> 条随记
      <span aria-hidden="true"> · </span>
      <strong>{summary.familiarSenseCount}</strong> 个熟词生义
    </p>
  );
});

const MarginTraceCard = memo(function MarginTraceCard({
  item,
  active,
  onActivate,
  onOpenInTab,
  actions,
}: {
  item: MarginTraceItem;
  active: boolean;
  onActivate?: (item: MarginTraceItem) => void;
  onOpenInTab?: (item: MarginTraceItem) => void;
  actions?: ReactNode;
}) {
  const quoteId = `reading-trace-quote-${item.id}`;
  const lookupLabel = traceLookupLabel(item);

  return (
    <article
      className={`margin-trace-card margin-trace-${item.kind}${active ? " is-active" : ""}`}
      data-trace-id={item.id}
      data-paragraph-id={item.anchor.scope === "article" ? undefined : item.anchor.paragraphId}
      aria-describedby={item.quote ? quoteId : undefined}
      tabIndex={0}
      onClick={() => onActivate?.(item)}
      onFocus={() => onActivate?.(item)}
    >
      <header>
        <span className="margin-trace-kind">{traceTypeLabel(item)}</span>
        <span className="margin-trace-location">{traceLocationLabel(item)}</span>
      </header>
      {item.quote ? (
        <blockquote id={quoteId} className="margin-trace-quote">
          {item.quote}
        </blockquote>
      ) : null}
      <p className="margin-trace-content">{item.content || "还没有写下说明"}</p>
      {lookupLabel || actions ? (
        <footer>
          {lookupLabel ? (
            <button
              type="button"
              className="margin-trace-lookup"
              onClick={(event) => {
                event.stopPropagation();
                onOpenInTab?.(item);
              }}
            >
              {lookupLabel}
            </button>
          ) : null}
          {actions}
        </footer>
      ) : null}
    </article>
  );
});

export const MarginTraceRail = memo(function MarginTraceRail({
  side,
  items,
  activeTraceId = null,
  onActivateTrace,
  onOpenInTab,
  renderActions,
}: MarginTraceRailProps) {
  return (
    <aside
      className={`margin-trace-rail margin-trace-rail-${side}`}
      aria-label={`${side === "left" ? "左侧" : "右侧"}阅读痕迹`}
      data-trace-side={side}
    >
      <ol className="margin-trace-list">
        {items.map((item) => (
          <li key={item.id} data-trace-anchor={item.anchorAvailability}>
            <MarginTraceCard
              item={item}
              active={activeTraceId === item.id}
              onActivate={onActivateTrace}
              onOpenInTab={onOpenInTab}
              actions={renderActions?.(item)}
            />
          </li>
        ))}
      </ol>
    </aside>
  );
});

export const ReadingMarginTraceCanvas = memo(function ReadingMarginTraceCanvas({
  items,
  summary,
  activeTraceId = null,
  onActivateTrace,
  onOpenInTab,
  renderActions,
}: ReadingMarginTraceCanvasProps) {
  const [leftItems, rightItems] = useMemo(() => {
    const left: MarginTraceItem[] = [];
    const right: MarginTraceItem[] = [];
    for (const item of items) {
      (item.side === "left" ? left : right).push(item);
    }
    return [left, right];
  }, [items]);
  const hasTraces = items.length > 0;

  return (
    <section className="reading-margin-canvas" aria-label="正文阅读痕迹">
      <ReadingTraceSummary summary={summary} />
      {!hasTraces ? (
        <p className="reading-margin-empty" role="status">
          选中一句话，或在段落旁记下你的想法，痕迹会留在原文旁。
        </p>
      ) : null}
      <MarginTraceRail
        side="left"
        items={leftItems}
        activeTraceId={activeTraceId}
        onActivateTrace={onActivateTrace}
        onOpenInTab={onOpenInTab}
        renderActions={renderActions}
      />
      <MarginTraceRail
        side="right"
        items={rightItems}
        activeTraceId={activeTraceId}
        onActivateTrace={onActivateTrace}
        onOpenInTab={onOpenInTab}
        renderActions={renderActions}
      />
    </section>
  );
});
