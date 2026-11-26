"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { prepareWithSegments as preparePretext } from "@chenglou/pretext";

import type { AnnotationView, TextSelection } from "../../shared/api/contracts";
import { splitAnnotationDisplayText } from "./annotation-selection";
import { ANNOTATION_LABELS } from "./annotation-kind-guide";
import { layoutKnuthPlassParagraph, type KnuthPlassLine } from "./knuth-plass-layout";

interface ParagraphSegment {
  start: number;
  end: number;
  annotations: AnnotationView[];
}

function paragraphSegments(
  paragraphId: string,
  text: string,
  annotations: AnnotationView[],
): ParagraphSegment[] {
  const paragraphAnnotations = annotations.filter(
    (annotation) =>
      annotation.span.paragraph_id === paragraphId &&
      annotation.span.start >= 0 &&
      annotation.span.end <= text.length &&
      annotation.span.start < annotation.span.end,
  );
  if (paragraphAnnotations.length === 0) {
    return [{ start: 0, end: text.length, annotations: [] }];
  }

  const boundaries = Array.from(
    new Set([
      0,
      text.length,
      ...paragraphAnnotations.flatMap((annotation) => [annotation.span.start, annotation.span.end]),
    ]),
  ).sort((left, right) => left - right);

  return boundaries.slice(0, -1).map((start, index) => {
    const end = boundaries[index + 1] ?? text.length;
    return {
      start,
      end,
      annotations: paragraphAnnotations.filter(
        (annotation) => annotation.span.start <= start && annotation.span.end >= end,
      ),
    };
  });
}

interface AnnotatedParagraphProps {
  paragraphId: string;
  text: string;
  annotations: AnnotationView[];
  onReviewAnnotation: (annotationId: string) => void;
  expandedAnnotationId: string | null;
  onToggleInlineAnnotation: (annotationId: string) => void;
}

const DRAFT_HIGHLIGHT = "pigfive-annotation-draft";

function highlightDraftRange(paragraph: HTMLElement, start: number, end: number) {
  const highlights = globalThis.CSS?.highlights;
  if (!highlights || typeof Highlight === "undefined") return;
  const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) =>
      node.parentElement?.closest("[data-annotation-ui]")
        ? NodeFilter.FILTER_REJECT
        : NodeFilter.FILTER_ACCEPT,
  });
  const ranges: Range[] = [];
  let offset = 0;
  for (let node = walker.nextNode(); node && offset < end; node = walker.nextNode()) {
    const nextOffset = offset + (node.textContent?.length ?? 0);
    if (offset < end && nextOffset > start) {
      const range = document.createRange();
      range.setStart(node, Math.max(0, start - offset));
      range.setEnd(node, Math.min(nextOffset, end) - offset);
      ranges.push(range);
    }
    offset = nextOffset;
  }
  const highlight = new Highlight(...ranges);
  highlights.set(DRAFT_HIGHLIGHT, highlight);
  return () => {
    if (highlights.get(DRAFT_HIGHLIGHT) === highlight) highlights.delete(DRAFT_HIGHLIGHT);
  };
}

interface MeasuredParagraphLayout {
  sourceText: string;
  measurementKey: string;
  height: number;
  lines: KnuthPlassLine[];
}

export function PremeasuredAnnotatedParagraph({
  draftSelection,
  justSaved,
  justUndone,
  ...props
}: AnnotatedParagraphProps & {
  draftSelection: TextSelection | null;
  justSaved: AnnotationView | null;
  justUndone: boolean;
}) {
  const paragraphRef = useRef<HTMLParagraphElement>(null);
  const [predictedLayout, setPredictedLayout] = useState<MeasuredParagraphLayout | null>(null);
  const preparedRef = useRef<{
    key: string;
    value: ReturnType<typeof preparePretext>;
  } | null>(null);

  useEffect(() => {
    const paragraph = paragraphRef.current;
    if (!paragraph) return;
    let disposed = false;

    const predict = () => {
      const styles = window.getComputedStyle(paragraph);
      const horizontalPadding =
        Number.parseFloat(styles.paddingLeft) + Number.parseFloat(styles.paddingRight);
      const width = Math.max(1, paragraph.clientWidth - horizontalPadding);
      const lineHeight = Number.parseFloat(styles.lineHeight);
      const letterSpacing = Number.parseFloat(styles.letterSpacing);
      const font = `${styles.fontStyle} ${styles.fontWeight} ${styles.fontSize} ${styles.fontFamily}`;
      if (!Number.isFinite(lineHeight) || !font.trim()) return;
      const key = `${props.text}\u0000${font}\u0000${Number.isFinite(letterSpacing) ? letterSpacing : 0}`;
      try {
        if (preparedRef.current?.key !== key) {
          preparedRef.current = {
            key,
            value: preparePretext(props.text, font, {
              letterSpacing: Number.isFinite(letterSpacing) ? letterSpacing : 0,
            }),
          };
        }
        const lines = layoutKnuthPlassParagraph(props.text, preparedRef.current.value, width);
        if (!lines) {
          if (!disposed) setPredictedLayout(null);
          return;
        }
        const measurementKey = `${key}\u0000${width.toFixed(3)}\u0000${lineHeight.toFixed(3)}`;
        const height = lines.length * lineHeight;
        if (!disposed) {
          setPredictedLayout((current) =>
            current?.measurementKey === measurementKey
              ? current
              : {
                  sourceText: props.text,
                  measurementKey,
                  height,
                  lines,
                },
          );
        }
      } catch {
        // Native browser layout remains the safe fallback when a font cannot be measured.
        if (!disposed) setPredictedLayout(null);
      }
    };

    predict();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(predict);
    observer?.observe(paragraph);
    void document.fonts?.ready.then(predict);
    return () => {
      disposed = true;
      observer?.disconnect();
    };
  }, [props.text]);

  const activeLayout = predictedLayout?.sourceText === props.text ? predictedLayout : null;

  useLayoutEffect(() => {
    const paragraph = paragraphRef.current;
    if (paragraph && draftSelection) {
      return highlightDraftRange(paragraph, draftSelection.start, draftSelection.end);
    }
  }, [draftSelection, activeLayout, props.annotations, props.expandedAnnotationId]);

  return (
    <>
      <p
        ref={paragraphRef}
        lang="en"
        data-paragraph-id={props.paragraphId}
        data-line-breaker={activeLayout ? "pretext-knuth-plass" : "native"}
        data-pretext-lines={activeLayout?.lines.length}
        data-annotation-draft={draftSelection ? "" : undefined}
        style={activeLayout ? { minHeight: `${Math.ceil(activeLayout.height)}px` } : undefined}
      >
        {activeLayout ? (
          <KnuthPlassAnnotatedParagraph {...props} lines={activeLayout.lines} />
        ) : (
          <AnnotatedParagraph {...props} />
        )}
      </p>
      {justSaved || justUndone ? (
        <span
          key={justSaved?.annotation_id ?? "undone"}
          className="action-feedback-status annotation-source-receipt"
          data-feedback-highlight
        >
          {justSaved ? `已标注 · ${ANNOTATION_LABELS[justSaved.kind]}` : "标注已撤销"}
        </span>
      ) : null}
    </>
  );
}

interface AnnotatedParagraphRangeProps extends AnnotatedParagraphProps {
  segments: ParagraphSegment[];
  start: number;
  end: number;
}

function AnnotatedParagraphRange({
  text,
  segments,
  start,
  end,
  onReviewAnnotation,
  expandedAnnotationId,
  onToggleInlineAnnotation,
}: AnnotatedParagraphRangeProps) {
  return segments
    .filter((segment) => segment.start < end && segment.end > start)
    .map((segment) => {
      const valueStart = Math.max(start, segment.start);
      const valueEnd = Math.min(end, segment.end);
      const value = text.slice(valueStart, valueEnd);
      const [primary] = segment.annotations;
      if (!primary) {
        return <span key={`${valueStart}-${valueEnd}`}>{value}</span>;
      }
      const { leadingWhitespace, annotatedText, trailingWhitespace } =
        splitAnnotationDisplayText(value);
      if (!annotatedText) {
        return <span key={`${valueStart}-${valueEnd}`}>{value}</span>;
      }
      const labels = segment.annotations.map((annotation) => ANNOTATION_LABELS[annotation.kind]);
      const expandsInline = primary.kind === "vocabulary";
      const expanded = expandedAnnotationId === primary.annotation_id;
      const showExpandedNote = expandsInline && expanded && valueEnd === segment.end;
      return (
        <span className="inline-annotation-wrap" key={`${valueStart}-${valueEnd}`}>
          {leadingWhitespace}
          <button
            type="button"
            className={`inline-annotation annotation-kind-${primary.kind}`}
            aria-label={`${labels.join("、")}标记：${annotatedText}`}
            aria-expanded={expandsInline ? expanded : undefined}
            title={`${labels.join("、")} · 点击查看你的解释`}
            onClick={() =>
              expandsInline
                ? onToggleInlineAnnotation(primary.annotation_id)
                : onReviewAnnotation(primary.annotation_id)
            }
          >
            {annotatedText}
          </button>
          {trailingWhitespace}
          {showExpandedNote ? (
            <span className="inline-anchor-note" lang="zh-CN" role="note" data-annotation-ui>
              <strong>语境锚点</strong>
              <span>{primary.user_explanation}</span>
              <button type="button" onClick={() => onReviewAnnotation(primary.annotation_id)}>
                查看完整记录
              </button>
            </span>
          ) : null}
        </span>
      );
    });
}

function AnnotatedParagraph({
  paragraphId,
  text,
  annotations,
  ...rangeProps
}: AnnotatedParagraphProps) {
  return (
    <AnnotatedParagraphRange
      {...rangeProps}
      paragraphId={paragraphId}
      text={text}
      annotations={annotations}
      segments={paragraphSegments(paragraphId, text, annotations)}
      start={0}
      end={text.length}
    />
  );
}

function KnuthPlassAnnotatedParagraph({
  lines,
  paragraphId,
  text,
  annotations,
  ...rangeProps
}: AnnotatedParagraphProps & { lines: KnuthPlassLine[] }) {
  const segments = paragraphSegments(paragraphId, text, annotations);
  return lines.map((line) => (
    <span
      className="pretext-optimal-line"
      data-adjustment-ratio={line.adjustmentRatio.toFixed(3)}
      key={`${line.start}-${line.end}`}
      style={line.isLast ? undefined : { wordSpacing: `${line.wordSpacing.toFixed(3)}px` }}
    >
      <AnnotatedParagraphRange
        {...rangeProps}
        paragraphId={paragraphId}
        text={text}
        annotations={annotations}
        segments={segments}
        start={line.start}
        end={line.end}
      />
    </span>
  ));
}
