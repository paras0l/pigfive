import { describe, expect, it } from "vitest";

import { attemptDraft, conciseQuestionPrompt, readingOptionLabel } from "./workspace-domain";

describe("workspace domain projection", () => {
  it("restores structured reading choice and explanation from an immutable attempt", () => {
    const attempt = {
      attempt_version_id: "attempt-1",
      version: 1,
      text: "选择 option_b。\nBecause the second paragraph supplies the evidence.",
      content_hash: "a".repeat(64),
      independence: "independent",
      created_at: "2026-08-13T00:00:00Z",
    } as const;

    expect(attemptDraft(attempt)).toEqual({
      choice: "option_b",
      text: "Because the second paragraph supplies the evidence.",
    });
  });

  it("maps internal option ids to learner-facing labels", () => {
    expect(readingOptionLabel("choice_c")).toBe("C");
    expect(readingOptionLabel("custom-answer")).toBe("custom-answer");
  });

  it("removes the duplicated English option instruction from the visible prompt", () => {
    expect(conciseQuestionPrompt("What follows? Choose the best answer.")).toBe("What follows?");
  });
});
