import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LearningSkillGuide } from "./learning-skill-guide";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LearningSkillGuide", () => {
  it("loads only metadata first and fetches cognitive steps after explicit expansion", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({
          skill_id: "reading.claim_evidence",
          version: "1.0.0",
          name: "观点—证据定位",
          learner_facing_purpose: "先区分观点与最小证据。",
          trigger_reason: "reading_task_start",
          available_tools: ["reading.analyze_selection.v1"],
          evidence_status: "human_effect_unverified",
          detail_path: "/v1/learning-skills/reading.claim_evidence/versions/1.0.0",
        }),
      )
      .mockResolvedValueOnce(
        Response.json({
          skill_id: "reading.claim_evidence",
          version: "1.0.0",
          name: "观点—证据定位",
          learner_facing_purpose: "先区分观点与最小证据。",
          applicable_stages: ["matched_reading"],
          task_kinds: ["matched_reading"],
          trigger_conditions: ["阅读任务开始"],
          prerequisites: ["材料可见"],
          cognitive_steps: ["先写观点。", "再选最小证据。"],
          allowed_tools: ["reading.analyze_selection.v1"],
          prohibited_actions: ["不直接给标准答案"],
          scaffold_ladder: ["提醒检查", "指出段落"],
          required_learner_artifacts: ["观点标注", "证据标注"],
          success_rubric: ["证据不过宽"],
          fade_policy: ["下一次减少提示"],
          transfer_plan: ["换主题验证"],
          source_lineage: ["training spec"],
          evidence_status: "human_effect_unverified",
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    render(<LearningSkillGuide taskId="task_001" />);

    expect(await screen.findByRole("button", { name: /思考方法/ })).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText("先写观点。")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /思考方法/ }));

    expect(await screen.findByRole("dialog", { name: "观点—证据定位" })).toBeVisible();
    expect(await screen.findByText("先写观点。")).toBeVisible();
    expect(screen.getByText("再选最小证据。")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByRole("button", { name: "关闭思考方法" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /思考方法/ })).toHaveFocus();
  });

  it("fails open when the optional recommendation endpoint is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));

    const { container } = render(<LearningSkillGuide taskId="task_002" />);

    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
