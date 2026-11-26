import { afterEach, expect, it, vi } from "vitest";

import { DEFAULT_PREFERENCES } from "../account/experience-storage";
import { useSelectionActions } from "./selection-actions";

afterEach(() => {
  window.getSelection()?.removeAllRanges();
  document.body.replaceChildren();
});

it("keeps source offsets when an inline explanation is expanded before the selection", () => {
  const paragraph = document.createElement("p");
  paragraph.dataset.paragraphId = "paragraph-1";
  paragraph.append("Readers ");
  const explanation = document.createElement("span");
  explanation.dataset.annotationUi = "";
  explanation.textContent = "Added explanation";
  paragraph.append(explanation);
  const source = document.createTextNode("check the evidence.");
  paragraph.append(source);
  document.body.append(paragraph);

  const range = document.createRange();
  range.setStart(source, 10);
  range.setEnd(source, 18);
  Object.defineProperty(range, "getBoundingClientRect", {
    value: () => ({ left: 24, bottom: 44 }),
  });
  window.getSelection()?.addRange(range);

  const setSelection = vi.fn();
  const resetAnnotationAnalysis = vi.fn();
  const { selectText } = useSelectionActions({
    activeWorkspaceTab: "annotations",
    annotationMode: true,
    isAnnotationPersistPending: false,
    preferences: DEFAULT_PREFERENCES,
    responsePaneRef: { current: null },
    resetAnnotationAnalysis,
    clearAnnotationFeedback: vi.fn(),
    selection: null,
    selectionInvokerRef: { current: null },
    savedAnnotationId: null,
    setAnnotationExplanation: vi.fn(),
    setAnnotationKind: vi.fn(),
    setInlineAssistanceFocus: vi.fn(),
    setOriginalSelection: vi.fn(),
    setProgressMessage: vi.fn(),
    setSavedAnnotationId: vi.fn(),
    setSelection,
    setSelectionAnchor: vi.fn(),
    setShowSelectionToolbar: vi.fn(),
    allowedAnnotations: ["vocabulary"],
    switchWorkspaceTab: vi.fn(),
  });

  expect(selectText()).toBe(true);
  expect(setSelection).toHaveBeenCalledWith({
    paragraphId: "paragraph-1",
    start: 18,
    end: 26,
    textQuote: "evidence",
  });
  expect(resetAnnotationAnalysis).toHaveBeenCalledOnce();
});
