import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";
import { GrammarChallengePanel } from "./grammar-challenge-panel";

function relationModel(
  overrides: Partial<ActiveTaskWorkspaceModel> = {},
): ActiveTaskWorkspaceModel {
  return {
    grammarCorrection: "B",
    grammarFeedback: null,
    isGrammarPending: false,
    material: {
      grammar_challenge: {
        challenge_id: "grammar_relation_1",
        construction_id: "clause.adverbial.cause.because.v1",
        construction_title: "because 原因从句",
        selection_reason_codes: ["target_facet_missing_evidence"],
        tested_facet: "meaning",
        status: "pending",
        attempt_count: 0,
        hint_revealed: false,
        error_type: null,
        hint: null,
        answer: null,
        task_kind: "relation_choice",
        prompt: "What relation does 'Because' express?",
        options: [
          { option_id: "A", text: "Concession" },
          { option_id: "B", text: "Cause" },
          { option_id: "C", text: "Time" },
        ],
      },
    },
    revealGrammarAnswer: vi.fn(),
    revealGrammarHint: vi.fn(),
    setGrammarCorrection: vi.fn(),
    setGrammarFeedback: vi.fn(),
    submitGrammarCorrection: vi.fn(),
    ...overrides,
  } as unknown as ActiveTaskWorkspaceModel;
}

describe("multi-type grammar challenge", () => {
  it("renders and submits a relation choice through the existing challenge controller", () => {
    const setGrammarCorrection = vi.fn();
    const submitGrammarCorrection = vi.fn();
    render(
      <GrammarChallengePanel
        model={relationModel({ setGrammarCorrection, submitGrammarCorrection })}
      />,
    );

    expect(screen.getByRole("heading", { name: "关系判断" })).toBeInTheDocument();
    expect(screen.getByText("because 原因从句")).toBeInTheDocument();
    expect(screen.getByText(/意义理解/)).toBeInTheDocument();
    expect(screen.getByText("这个能力面还缺少证据，本轮优先补齐。")).toBeInTheDocument();
    expect(screen.getByText("What relation does 'Because' express?")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "B. Cause" })).toBeChecked();

    fireEvent.click(screen.getByRole("radio", { name: "A. Concession" }));
    expect(setGrammarCorrection).toHaveBeenCalledWith("A");

    expect(screen.getByRole("region", { name: "关系判断" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "提交答案" }));
    expect(submitGrammarCorrection).toHaveBeenCalledOnce();
  });
});
