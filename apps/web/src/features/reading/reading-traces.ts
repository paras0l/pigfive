import type { AnnotationKind, AnnotationView } from "../../shared/api/contracts";
import type { WorkspaceNoteAnchor, WorkspaceNoteEntry } from "./draft-storage";

export type ReadingTraceSide = "left" | "right";
export type ReadingTraceAnchor = WorkspaceNoteAnchor;
export type ReadingTraceAnchorAvailability = "exact" | "paragraph" | "article" | "unavailable";

export interface ReadingTraceParagraph {
  paragraphId: string;
  text: string;
}

export interface MarginTraceDraft {
  draftId: string;
  anchor: ReadingTraceAnchor;
  content: string;
  annotationKind?: AnnotationKind;
  createdAt?: string;
}

export interface MarginTraceItem {
  id: string;
  kind: "annotation" | "note" | "draft";
  sourceId: string;
  anchor: ReadingTraceAnchor;
  anchorAvailability: ReadingTraceAnchorAvailability;
  side: ReadingTraceSide;
  paragraphOrder: number | null;
  quote: string | null;
  content: string;
  createdAt: string;
  updatedAt: string;
  lookup: { tab: "annotations" | "notes"; recordId: string } | null;
  annotationKind?: AnnotationKind;
}

export interface ReadingMicroGloss {
  id: string;
  annotationId: string;
  paragraphId: string;
  start: number;
  end: number;
  textQuote: string;
  label: "熟词生义" | "语境义";
  meanings: string[];
}

export interface ReadingTraceSummary {
  annotationCount: number;
  noteCount: number;
  familiarSenseCount: number;
}

export interface MarginTraceProjection {
  items: MarginTraceItem[];
  microGlosses: ReadingMicroGloss[];
  summary: ReadingTraceSummary;
}

export interface BuildMarginTraceProjectionInput {
  paragraphs: ReadingTraceParagraph[];
  annotations: AnnotationView[];
  notes: WorkspaceNoteEntry[];
  draft?: MarginTraceDraft | null;
}

interface PendingTrace extends Omit<MarginTraceItem, "side"> {
  preferredSide: ReadingTraceSide | null;
}

function anchorQuote(anchor: ReadingTraceAnchor): string | null {
  return anchor.scope === "article" ? null : anchor.textQuote || null;
}

function paragraphIndex(
  anchor: ReadingTraceAnchor,
  paragraphOrder: ReadonlyMap<string, number>,
): number | null {
  if (anchor.scope === "article") return null;
  return paragraphOrder.get(anchor.paragraphId) ?? null;
}

function inspectAnchor(
  anchor: ReadingTraceAnchor,
  paragraphs: ReadonlyMap<string, string>,
): {
  availability: ReadingTraceAnchorAvailability;
  preferredSide: ReadingTraceSide | null;
} {
  if (anchor.scope === "article") return { availability: "article", preferredSide: null };
  const paragraph = paragraphs.get(anchor.paragraphId);
  if (paragraph === undefined) return { availability: "unavailable", preferredSide: null };
  if (anchor.scope === "paragraph") return { availability: "paragraph", preferredSide: null };
  if (
    anchor.start === null ||
    anchor.end === null ||
    anchor.start < 0 ||
    anchor.end <= anchor.start ||
    paragraph.slice(anchor.start, anchor.end) !== anchor.textQuote
  ) {
    return { availability: "unavailable", preferredSide: null };
  }
  return {
    availability: "exact",
    preferredSide: (anchor.start + anchor.end) / 2 < paragraph.length / 2 ? "left" : "right",
  };
}

function comparePending(a: PendingTrace, b: PendingTrace): number {
  const paragraphDifference =
    (a.paragraphOrder ?? Number.MAX_SAFE_INTEGER) - (b.paragraphOrder ?? Number.MAX_SAFE_INTEGER);
  if (paragraphDifference) return paragraphDifference;
  const aStart = a.anchor.scope === "article" ? Number.MAX_SAFE_INTEGER : (a.anchor.start ?? -1);
  const bStart = b.anchor.scope === "article" ? Number.MAX_SAFE_INTEGER : (b.anchor.start ?? -1);
  if (aStart !== bStart) return aStart - bStart;
  const createdDifference = a.createdAt.localeCompare(b.createdAt);
  return createdDifference || a.id.localeCompare(b.id);
}

function assignSides(items: PendingTrace[]): MarginTraceItem[] {
  let leftCount = items.filter((item) => item.preferredSide === "left").length;
  let rightCount = items.filter((item) => item.preferredSide === "right").length;
  return items.sort(comparePending).map(({ preferredSide, ...item }) => {
    const side = preferredSide ?? (leftCount <= rightCount ? "left" : "right");
    if (!preferredSide) {
      if (side === "left") leftCount += 1;
      else rightCount += 1;
    }
    return { ...item, side };
  });
}

function annotationAnchor(annotation: AnnotationView): ReadingTraceAnchor {
  return {
    scope: "span",
    paragraphId: annotation.span.paragraph_id,
    start: annotation.span.start,
    end: annotation.span.end,
    textQuote: annotation.span.text_quote,
  };
}

function isGenericDictionaryOnly(annotation: AnnotationView): boolean {
  const reason = annotation.analysis?.reason_code.toLowerCase() ?? "";
  return reason.includes("dictionary_only") || reason.includes("general_dictionary");
}

function conciseVocabularyMeanings(note: string): string[] {
  const normalized = note.replace(/\s+/gu, " ").trim();
  if (!normalized) return [];
  if (normalized.length <= 96) return [normalized];
  const focused = normalized.split(/核心义与(?:考研)?用法：/u)[1] ?? normalized;
  const beforeExtraSections = focused.split(/常用搭配：|语境例句：|词族\/形态：/u)[0] ?? focused;
  const firstSentence = beforeExtraSections.split("。")[0]?.trim() ?? beforeExtraSections.trim();
  const parts = firstSentence
    .split(/[；;]/u)
    .map((part) => part.trim())
    .filter(Boolean)
    .slice(0, 2);
  if (parts.length > 0)
    return parts.map((part) => (part.length > 72 ? `${part.slice(0, 69)}…` : part));
  return [`${normalized.slice(0, 93)}…`];
}

function extractMicroGlosses(
  annotations: AnnotationView[],
  paragraphs: ReadonlyMap<string, string>,
  paragraphOrder: ReadonlyMap<string, number>,
): ReadingMicroGloss[] {
  const candidates: Array<ReadingMicroGloss & { priority: number; createdAt: string }> = [];

  for (const annotation of annotations) {
    const analysis = annotation.analysis;
    const anchor = annotationAnchor(annotation);
    const inspected = inspectAnchor(anchor, paragraphs);
    if (
      annotation.kind !== "vocabulary" ||
      inspected.availability !== "exact" ||
      !analysis ||
      analysis.analysis_status !== "resolved" ||
      isGenericDictionaryOnly(annotation)
    ) {
      continue;
    }

    const familiarByQuote = new Map<string, string[]>();
    for (const sense of analysis.familiar_word_senses) {
      const quote = sense.text_quote.trim();
      const explanation = sense.explanation.trim();
      if (!quote || !explanation || !annotation.span.text_quote.includes(quote)) continue;
      if (
        annotation.span.text_quote.indexOf(quote) !== annotation.span.text_quote.lastIndexOf(quote)
      ) {
        continue;
      }
      const meanings = familiarByQuote.get(quote) ?? [];
      if (!meanings.includes(explanation) && meanings.length < 2) meanings.push(explanation);
      familiarByQuote.set(quote, meanings);
    }

    for (const [quote, meanings] of familiarByQuote) {
      const relativeStart = annotation.span.text_quote.indexOf(quote);
      const start = annotation.span.start + relativeStart;
      candidates.push({
        id: `micro-gloss:${annotation.annotation_id}:familiar:${start}`,
        annotationId: annotation.annotation_id,
        paragraphId: annotation.span.paragraph_id,
        start,
        end: start + quote.length,
        textQuote: quote,
        label: "熟词生义",
        meanings,
        priority: 0,
        createdAt: annotation.created_at,
      });
    }

    if (familiarByQuote.size === 0 && analysis.vocabulary_note?.trim()) {
      const meanings = conciseVocabularyMeanings(analysis.vocabulary_note);
      if (meanings.length === 0) continue;
      candidates.push({
        id: `micro-gloss:${annotation.annotation_id}:context`,
        annotationId: annotation.annotation_id,
        paragraphId: annotation.span.paragraph_id,
        start: annotation.span.start,
        end: annotation.span.end,
        textQuote: annotation.span.text_quote,
        label: "语境义",
        meanings,
        priority: 1,
        createdAt: annotation.created_at,
      });
    }
  }

  candidates.sort((a, b) => {
    const paragraphDifference =
      (paragraphOrder.get(a.paragraphId) ?? Number.MAX_SAFE_INTEGER) -
      (paragraphOrder.get(b.paragraphId) ?? Number.MAX_SAFE_INTEGER);
    return (
      paragraphDifference ||
      a.priority - b.priority ||
      a.start - b.start ||
      a.createdAt.localeCompare(b.createdAt) ||
      a.id.localeCompare(b.id)
    );
  });

  const paragraphCounts = new Map<string, number>();
  return candidates.flatMap((candidate) => {
    const count = paragraphCounts.get(candidate.paragraphId) ?? 0;
    if (count >= 2) return [];
    paragraphCounts.set(candidate.paragraphId, count + 1);
    return [
      {
        id: candidate.id,
        annotationId: candidate.annotationId,
        paragraphId: candidate.paragraphId,
        start: candidate.start,
        end: candidate.end,
        textQuote: candidate.textQuote,
        label: candidate.label,
        meanings: candidate.meanings.slice(0, 2),
      },
    ];
  });
}

export function buildMarginTraceProjection({
  paragraphs,
  annotations,
  notes,
  draft = null,
}: BuildMarginTraceProjectionInput): MarginTraceProjection {
  const paragraphTexts = new Map(
    paragraphs.map((paragraph) => [paragraph.paragraphId, paragraph.text]),
  );
  const paragraphOrder = new Map(
    paragraphs.map((paragraph, index) => [paragraph.paragraphId, index]),
  );
  const pending: PendingTrace[] = [];

  for (const annotation of annotations) {
    const anchor = annotationAnchor(annotation);
    const inspected = inspectAnchor(anchor, paragraphTexts);
    pending.push({
      id: `annotation:${annotation.annotation_id}`,
      kind: "annotation",
      sourceId: annotation.annotation_id,
      anchor,
      anchorAvailability: inspected.availability,
      preferredSide: inspected.preferredSide,
      paragraphOrder: paragraphIndex(anchor, paragraphOrder),
      quote: anchorQuote(anchor),
      content: annotation.user_explanation,
      createdAt: annotation.created_at,
      updatedAt: annotation.created_at,
      lookup: { tab: "annotations", recordId: annotation.annotation_id },
      annotationKind: annotation.kind,
    });
  }

  for (const note of notes) {
    if (!note.text.trim()) continue;
    const inspected = inspectAnchor(note.anchor, paragraphTexts);
    pending.push({
      id: `note:${note.noteId}`,
      kind: "note",
      sourceId: note.noteId,
      anchor: note.anchor,
      anchorAvailability: inspected.availability,
      preferredSide: inspected.preferredSide,
      paragraphOrder: paragraphIndex(note.anchor, paragraphOrder),
      quote: anchorQuote(note.anchor),
      content: note.text,
      createdAt: note.createdAt,
      updatedAt: note.updatedAt,
      lookup: { tab: "notes", recordId: note.noteId },
    });
  }

  if (draft?.content.trim()) {
    const inspected = inspectAnchor(draft.anchor, paragraphTexts);
    const timestamp = draft.createdAt ?? "";
    pending.push({
      id: `draft:${draft.draftId}`,
      kind: "draft",
      sourceId: draft.draftId,
      anchor: draft.anchor,
      anchorAvailability: inspected.availability,
      preferredSide: inspected.preferredSide,
      paragraphOrder: paragraphIndex(draft.anchor, paragraphOrder),
      quote: anchorQuote(draft.anchor),
      content: draft.content,
      createdAt: timestamp,
      updatedAt: timestamp,
      lookup: null,
      annotationKind: draft.annotationKind,
    });
  }

  const items = assignSides(pending);
  const microGlosses = extractMicroGlosses(annotations, paragraphTexts, paragraphOrder);
  return {
    items,
    microGlosses,
    summary: {
      annotationCount: items.filter((item) => item.kind === "annotation").length,
      noteCount: items.filter((item) => item.kind === "note").length,
      familiarSenseCount: microGlosses.filter((gloss) => gloss.label === "熟词生义").length,
    },
  };
}
