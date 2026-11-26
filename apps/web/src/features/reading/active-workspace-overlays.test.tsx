import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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
    preferences: { temporaryTasksEnabled: true },
    workspace: {},
    ...overrides,
  } as unknown as ActiveTaskWorkspaceModel;
}

describe("annotation-mode selection actions", () => {
  it("shows the existing intensive-reading journey even when uncertain is not an annotation type", () => {
    const startIntensiveReading = vi.fn();
    render(<ActiveWorkspaceOverlays model={overlayModel({ startIntensiveReading })} />);

    const trigger = screen.getByRole("button", { name: "整句精读" });
    expect(trigger).toHaveAccessibleDescription("打开临时任务，填写整句翻译");
    fireEvent.click(trigger);
    expect(startIntensiveReading).toHaveBeenCalledOnce();
  });
});
