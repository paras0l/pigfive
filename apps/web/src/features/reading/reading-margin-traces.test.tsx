import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MarginTraceItem } from "./reading-traces";
import { ParagraphTraceActions, ReadingMarginTraceCanvas } from "./reading-margin-traces";

const traces: MarginTraceItem[] = [
  {
    id: "annotation:annotation_1",
    kind: "annotation",
    sourceId: "annotation_1",
    anchor: {
      scope: "span",
      paragraphId: "paragraph_1",
      start: 0,
      end: 7,
      textQuote: "reserve",
    },
    anchorAvailability: "exact",
    side: "left",
    paragraphOrder: 0,
    quote: "reserve",
    content: "这里不是预订，而是保留余地。",
    createdAt: "2026-08-09T09:00:00Z",
    updatedAt: "2026-08-09T09:00:00Z",
    lookup: { tab: "annotations", recordId: "annotation_1" },
    annotationKind: "vocabulary",
  },
  {
    id: "note:note_1",
    kind: "note",
    sourceId: "note_1",
    anchor: { scope: "article" },
    anchorAvailability: "article",
    side: "right",
    paragraphOrder: null,
    quote: null,
    content: "作者一直在讨论注意力的分配。",
    createdAt: "2026-08-09T09:01:00Z",
    updatedAt: "2026-08-09T09:01:00Z",
    lookup: { tab: "notes", recordId: "note_1" },
  },
];

afterEach(cleanup);

describe("ReadingMarginTraceCanvas", () => {
  it("uses identical rails while preserving the trace reading order", () => {
    render(
      <ReadingMarginTraceCanvas
        items={traces}
        summary={{ annotationCount: 1, noteCount: 1, familiarSenseCount: 1 }}
      />,
    );

    const leftRail = screen.getByLabelText("左侧阅读痕迹");
    const rightRail = screen.getByLabelText("右侧阅读痕迹");
    expect(within(leftRail).getByText("这里不是预订，而是保留余地。")).toBeVisible();
    expect(within(rightRail).getByText("作者一直在讨论注意力的分配。")).toBeVisible();
    expect(screen.getByText(/本篇留下/)).toHaveTextContent(
      "本篇留下 1 处标注 · 1 条随记 · 1 个熟词生义",
    );
  });

  it("opens a trace through its existing lookup destination", () => {
    const onOpenInTab = vi.fn();
    render(
      <ReadingMarginTraceCanvas
        items={traces}
        summary={{ annotationCount: 1, noteCount: 1, familiarSenseCount: 0 }}
        onOpenInTab={onOpenInTab}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "在随时记中查看" }));
    expect(onOpenInTab).toHaveBeenCalledWith(traces[1]);
  });

  it("shows one quiet empty prompt instead of two empty side panels", () => {
    render(
      <ReadingMarginTraceCanvas
        items={[]}
        summary={{ annotationCount: 0, noteCount: 0, familiarSenseCount: 0 }}
      />,
    );

    expect(screen.getAllByRole("status")).toHaveLength(1);
    expect(screen.getByText(/痕迹会留在原文旁/)).toBeVisible();
  });
});

describe("ParagraphTraceActions", () => {
  it("routes note and whole-paragraph marking into the existing reading actions", () => {
    const onCreateNote = vi.fn();
    const onSelectPassage = vi.fn();
    const text = "Useful effort reveals a precise learning gap. Learners can choose a sentence.";
    render(
      <ParagraphTraceActions
        paragraphId="matched_01_p2"
        text={text}
        onCreateNote={onCreateNote}
        onSelectPassage={onSelectPassage}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "在这段旁记一句" }));
    const wholeParagraph = screen.getByRole("button", { name: "将整段设为语义标记" });
    fireEvent.click(wholeParagraph);

    expect(onCreateNote).toHaveBeenCalledWith("matched_01_p2", text);
    expect(onSelectPassage).toHaveBeenCalledWith(
      { paragraphId: "matched_01_p2", start: 0, end: text.length, textQuote: text },
      text,
      wholeParagraph,
    );

    fireEvent.click(screen.getByText("选择一句原文"));
    const sentenceText = "Learners can choose a sentence.";
    const sentence = screen.getByRole("button", { name: sentenceText });
    fireEvent.click(sentence);
    expect(onSelectPassage).toHaveBeenLastCalledWith(
      {
        paragraphId: "matched_01_p2",
        start: text.indexOf(sentenceText),
        end: text.length,
        textQuote: sentenceText,
      },
      text,
      sentence,
    );
  });
});
