import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DEFAULT_PREFERENCES } from "../account/experience-storage";
import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";
import { ActiveWorkspaceOverlays } from "./active-workspace-overlays";

function overlayModel(overrides: Partial<ActiveTaskWorkspaceModel> = {}): ActiveTaskWorkspaceModel {
  return {
    task: { annotation_count: 0, highest_hint_level: 0 },
    isReading: true,
    selection: {
      paragraphId: "p1",
      start: 0,
      end: 32,
      textQuote: "Readers examine evidence carefully.",
    },
    originalSelection: null,
    selectionAnchor: { left: 20, top: 30 },
    selectionInvokerRef: { current: null },
    materialRef: { current: null },
    clearAnnotationDraft: vi.fn(),
    showSelectionToolbar: true,
    setShowSelectionToolbar: vi.fn(),
    progressMessage: null,
    showShortcuts: false,
    setShowShortcuts: vi.fn(),
    annotationMode: true,
    openMarginNoteDraft: vi.fn(),
    chooseAnnotationKind: vi.fn(),
    keepOriginalSelection: vi.fn(),
    startIntensiveReading: vi.fn(),
    allowedAnnotations: ["vocabulary", "logic"],
    preferences: DEFAULT_PREFERENCES,
    workspace: {},
    ...overrides,
  } as unknown as ActiveTaskWorkspaceModel;
}

describe("reading selection actions", () => {
  afterEach(cleanup);

  it.each([false, true])(
    "opens 整句精读 with annotation mode %s even without an uncertain annotation type",
    (annotationMode) => {
      const startIntensiveReading = vi.fn();
      const model = overlayModel({ annotationMode, startIntensiveReading });
      render(<ActiveWorkspaceOverlays model={model} />);

      const trigger = screen.getByRole("button", { name: "整句精读" });
      expect(trigger).toHaveAccessibleDescription("打开临时任务，填写整句翻译");
      fireEvent.click(trigger);
      expect(startIntensiveReading).toHaveBeenCalledOnce();
    },
  );

  it("labels the annotation action when temporary tasks are disabled", () => {
    const model = overlayModel({
      preferences: { ...DEFAULT_PREFERENCES, temporaryTasksEnabled: false },
      allowedAnnotations: ["uncertain"],
    });
    render(<ActiveWorkspaceOverlays model={model} />);
    expect(screen.getByRole("button", { name: "标记为不确定" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "整句精读" })).not.toBeInTheDocument();
  });

  it("ignores the click that finishes a new selection and dismisses on the next outside click", () => {
    const model = overlayModel();
    const { rerender } = render(<ActiveWorkspaceOverlays model={model} />);
    fireEvent.pointerDown(document.body, { button: 0 });
    rerender(<ActiveWorkspaceOverlays model={{ ...model, selectionAnchor: { left: 50, top: 60 } }} />);
    fireEvent.click(document.body, { detail: 1 });
    expect(model.clearAnnotationDraft).not.toHaveBeenCalled();

    fireEvent.pointerDown(document.body, { button: 0 });
    fireEvent.click(document.body, { detail: 1 });
    expect(model.clearAnnotationDraft).toHaveBeenCalledOnce();
  });

  it("dismisses just the toolbar when there is an annotation in progress", () => {
    const model = overlayModel({ annotationExplanation: "This word refers to the earlier claim." });
    render(<ActiveWorkspaceOverlays model={model} />);
    fireEvent.pointerDown(document.body, { button: 0 });
    fireEvent.click(document.body, { detail: 1 });
    expect(model.setShowSelectionToolbar).toHaveBeenCalledWith(false);
    expect(model.clearAnnotationDraft).not.toHaveBeenCalled();
  });
});
