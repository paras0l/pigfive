import { describe, expect, it } from "vitest";

import type { AnnotationAnalysisView, AnnotationView } from "../../shared/api/contracts";
import type { WorkspaceNoteEntry } from "./draft-storage";
import { buildMarginTraceProjection } from "./reading-traces";

function analysis(overrides: Partial<AnnotationAnalysisView> = {}): AnnotationAnalysisView {
  return {
    analysis_id: "analysis-1",
    analysis_status: "resolved",
    confidence: 0.94,
    provider_ref: "fixture",
    focus: "vocabulary",
    selection_scope: "word_or_phrase",
    translation: null,
    vocabulary_note: null,
    learning_count: null,
    grammar_structure: [],
    sentence_components: [],
    grammar_points: [],
    collocations: [],
    familiar_word_senses: [],
    diagnosis: "",
    breakdown: [],
    next_check: "",
    source: "model",
    reason_code: "annotation_analysis_model_validated",
    boundary_note: "",
    ...overrides,
  };
}

function annotation(
  id: string,
  paragraphId: string,
  paragraphText: string,
  quote: string,
  overrides: Partial<AnnotationView> = {},
): AnnotationView {
  const start = paragraphText.indexOf(quote);
  return {
    annotation_id: id,
    kind: "vocabulary",
    span: {
      paragraph_id: paragraphId,
      start,
      end: start + quote.length,
      text_quote: quote,
    },
    user_explanation: `我留意到 ${quote} 的用法。`,
    analysis: null,
    created_at: "2026-08-09T01:00:00Z",
    ...overrides,
  };
}

const paragraphs = [
  {
    paragraphId: "opening",
    text: "A plain opening gradually turns into a demanding test.",
  },
  {
    paragraphId: "turn",
    text: "The proposal gained traction only after the costs became visible.",
  },
];

describe("reading trace projection", () => {
  it("projects annotations, anchored notes and a transient draft with stable sides and lookups", () => {
    const annotations = [
      annotation("a-left", "opening", paragraphs[0]!.text, "plain"),
      annotation("a-right", "opening", paragraphs[0]!.text, "demanding test"),
    ];
    const notes: WorkspaceNoteEntry[] = [
      {
        noteId: "paragraph-note",
        text: "这里从普通描述转入评价。",
        anchor: {
          scope: "paragraph",
          paragraphId: "turn",
          start: null,
          end: null,
          textQuote: "",
        },
        createdAt: "2026-08-09T01:01:00Z",
        updatedAt: "2026-08-09T01:02:00Z",
      },
      {
        noteId: "article-note",
        text: "全文的论证是条件逐步收紧。",
        anchor: { scope: "article" },
        createdAt: "2026-08-09T01:03:00Z",
        updatedAt: "2026-08-09T01:03:00Z",
      },
    ];
    const input = {
      paragraphs,
      annotations,
      notes,
      draft: {
        draftId: "current",
        anchor: {
          scope: "span" as const,
          paragraphId: "turn",
          start: 4,
          end: 12,
          textQuote: "proposal",
        },
        content: "还没有保存的判断",
      },
    };

    const first = buildMarginTraceProjection(input);
    const second = buildMarginTraceProjection(input);

    expect(second).toEqual(first);
    expect(first.items.map((item) => item.id)).toEqual([
      "annotation:a-left",
      "annotation:a-right",
      "note:paragraph-note",
      "draft:current",
      "note:article-note",
    ]);
    expect(first.items.find((item) => item.id === "annotation:a-left")?.side).toBe("left");
    expect(first.items.find((item) => item.id === "annotation:a-right")?.side).toBe("right");
    expect(first.items.filter((item) => item.kind !== "draft").every((item) => item.lookup)).toBe(
      true,
    );
    expect(first.items.find((item) => item.kind === "draft")?.lookup).toBeNull();
    expect(first.summary).toEqual({
      annotationCount: 2,
      noteCount: 2,
      familiarSenseCount: 0,
    });
  });

  it("marks stale or mismatched anchors unavailable instead of inventing a position", () => {
    const staleNote: WorkspaceNoteEntry = {
      noteId: "stale-note",
      text: "这条来自旧内容版本的段落位置。",
      anchor: {
        scope: "span",
        paragraphId: "opening",
        start: 0,
        end: 5,
        textQuote: "wrong",
      },
      createdAt: "2026-08-09T01:00:00Z",
      updatedAt: "2026-08-09T01:00:00Z",
    };
    const missingAnnotation = annotation("missing", "removed-paragraph", "removed text", "removed");

    const projection = buildMarginTraceProjection({
      paragraphs,
      annotations: [missingAnnotation],
      notes: [staleNote],
    });

    expect(projection.items.map((item) => item.anchorAvailability)).toEqual([
      "unavailable",
      "unavailable",
    ]);
    expect(projection.microGlosses).toEqual([]);
  });

  it("prioritizes verified familiar-word senses, caps meanings and groups, and rejects unsafe glosses", () => {
    const first = annotation("familiar-1", "turn", paragraphs[1]!.text, "traction", {
      analysis: analysis({
        familiar_word_senses: [
          { text_quote: "traction", explanation: "在此表示支持度或势头。" },
          { text_quote: "traction", explanation: "指一个想法逐渐获得接受。" },
          { text_quote: "traction", explanation: "第三条不应展开。" },
        ],
        vocabulary_note: "熟词生义存在时不重复普通语境义。",
      }),
    });
    const second = annotation("familiar-2", "turn", paragraphs[1]!.text, "visible", {
      analysis: analysis({
        familiar_word_senses: [{ text_quote: "visible", explanation: "在此表示影响变得明显。" }],
      }),
    });
    const capped = annotation("context-capped", "turn", paragraphs[1]!.text, "proposal", {
      analysis: analysis({ vocabulary_note: "这里指待审议的方案。" }),
      created_at: "2026-08-09T00:00:00Z",
    });
    const reviewRequired = annotation("review", "opening", paragraphs[0]!.text, "plain", {
      analysis: analysis({
        analysis_status: "review_required",
        familiar_word_senses: [{ text_quote: "plain", explanation: "需要复核。" }],
      }),
    });
    const dictionaryOnly = annotation("dictionary", "opening", paragraphs[0]!.text, "opening", {
      analysis: analysis({
        vocabulary_note: "普通词典释义。",
        reason_code: "general_dictionary_only",
      }),
    });

    const projection = buildMarginTraceProjection({
      paragraphs,
      annotations: [capped, reviewRequired, dictionaryOnly, second, first],
      notes: [],
    });

    expect(projection.microGlosses).toHaveLength(2);
    expect(projection.microGlosses.map((gloss) => gloss.label)).toEqual(["熟词生义", "熟词生义"]);
    expect(projection.microGlosses[0]).toMatchObject({
      textQuote: "traction",
      meanings: ["在此表示支持度或势头。", "指一个想法逐渐获得接受。"],
    });
    expect(projection.microGlosses.some((gloss) => gloss.annotationId === "context-capped")).toBe(
      false,
    );
    expect(projection.summary.familiarSenseCount).toBe(2);
  });

  it("falls back to a verified contextual meaning when no familiar sense is present", () => {
    const context = annotation("context", "opening", paragraphs[0]!.text, "demanding", {
      analysis: analysis({
        vocabulary_note: "在此不是‘要求’，而是‘费力、难度高’。",
      }),
    });

    const projection = buildMarginTraceProjection({
      paragraphs,
      annotations: [context],
      notes: [],
    });

    expect(projection.microGlosses).toEqual([
      expect.objectContaining({
        annotationId: "context",
        label: "语境义",
        meanings: ["在此不是‘要求’，而是‘费力、难度高’。"],
      }),
    ]);
    expect(projection.summary.familiarSenseCount).toBe(0);
  });

  it.each(["核心义与用法", "核心义与考研用法"])(
    "compresses a verified dictionary note with the %s heading into two contextual meanings",
    (heading) => {
      const context = annotation("dictionary-context", "turn", paragraphs[1]!.text, "proposal", {
        analysis: analysis({
          vocabulary_note: `发音：英 /prəˈpəʊzl/；美 /prəˈpoʊzl/ ${heading}：n. 提议；建议；求婚。常用搭配：make a proposal。语境例句：The proposal needs evidence.`,
        }),
      });

      const projection = buildMarginTraceProjection({
        paragraphs,
        annotations: [context],
        notes: [],
      });

      expect(projection.microGlosses[0]?.meanings).toEqual(["n. 提议", "建议"]);
    },
  );
});
