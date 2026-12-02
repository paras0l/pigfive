import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LearnerHomePage from "../../../app/page";
import { learnerAssessmentStatusCopy } from "../../shared/shell/learning-experience";
import type { CurrentLevel } from "../../shared/api/api";

const currentLevel = {
  status: "ready",
  overall_level: "developing",
  dimensions: {
    reading_comprehension: "developing",
    vocabulary: "foundation",
    grammar: "developing",
    written_expression: "foundation",
  },
  confidence_band: "medium",
  evidence_count: 4,
  reason_codes: ["projection_updated"],
  assessment_id: "assessment-profile-1",
  latest_assessment_id: "assessment-profile-2",
  assessment_status: "needs_more_evidence",
  assessment_policy_version: "anchored-heuristic-v2",
  record_version: 7,
  latest_record_version: 2,
  updated_at: "2026-08-09T10:00:00Z",
  evidence_snapshot_hash: "a".repeat(64),
  evidence_watermark: [],
  evidence_replayable: true,
  evidence_ref_count: 2,
  missing_dimensions: ["vocabulary", "written_expression"],
  next_evidence_constraint: {
    target_dimensions: ["vocabulary"],
    allowed_difficulty_tiers: ["developing"],
    allowed_question_types: ["meaning_in_context"],
    independence_requirement: "independent",
    minimum_delay_hours: 24,
    require_unseen_material: true,
    reason_codes: ["more_evidence_required"],
  },
  reason_summary: ["画像已根据新证据更新。"],
  change_summary: {
    overall_before: "foundation",
    overall_after: "developing",
    dimension_changes: [
      {
        dimension: "reading_comprehension",
        before: "foundation",
        after: "developing",
      },
    ],
  },
};

const history = {
  items: [
    {
      assessment_id: "assessment-profile-2",
      assessment_status: "awaiting_review",
      outcome_code: null,
      overall_level: null,
      dimensions: {},
      confidence_band: null,
      evidence_count: 0,
      evidence_ref_count: 0,
      evidence_snapshot_hash: null,
      evidence_watermark: [],
      evidence_replayable: false,
      assessment_policy_version: "anchored-heuristic-v2",
      record_version: 2,
      missing_dimensions: ["vocabulary"],
      next_evidence_constraint: null,
      reason_summary: ["你的纠正已记录。正在复核。"],
      change_summary: null,
      created_at: "2026-08-09T11:00:00Z",
      updated_at: "2026-08-09T11:05:00Z",
      completed_at: null,
    },
  ],
  page: 1,
  page_size: 6,
  total_items: 1,
  total_pages: 1,
};

const evidence = {
  assessment_id: "assessment-profile-1",
  assessment_status: "completed",
  assessment_policy_version: "anchored-heuristic-v2",
  record_version: 7,
  evidence_snapshot_hash: "a".repeat(64),
  evidence_watermark: [],
  evidence_replayable: true,
  evidence_refs: [
    {
      evidence_type: "reading_response",
      reference_id: "reading-evidence-1",
      observed_at: "2026-08-08T10:00:00Z",
      source_version: "answer-v1",
      contract_level: "structured_v1",
      availability: "available",
      content_version: "content-v2",
      scorer_version: "exact-v1",
      difficulty_tier: "developing",
      independence: "independent",
      seen_before: false,
    },
    {
      evidence_type: "grammar_response",
      reference_id: "grammar-evidence-1",
      observed_at: "2026-08-08T10:05:00Z",
      source_version: "answer-v1",
      contract_level: "structured_v1",
      availability: "available",
      content_version: "content-v2",
      scorer_version: "exact-v1",
      difficulty_tier: "developing",
      independence: "supported",
      seen_before: false,
    },
  ],
};

const unscoredReading = Array.from({ length: 3 }, (_, index) => ({
  ...evidence.evidence_refs[0]!,
  reference_id: `reading-unscored-${index + 1}`,
  availability: "unavailable",
  independence: "supported",
}));

function profileFetch(
  options: {
    correctionStatus?: 201 | 404 | 409;
    failCurrentOnce?: boolean;
    failHistoryOnce?: boolean;
    paginatedHistory?: boolean;
    earlyFinish?: boolean;
    evidenceRefs?: typeof evidence.evidence_refs;
    levelPatch?: Partial<CurrentLevel>;
  } = {},
) {
  let currentRequests = 0;
  let historyRequests = 0;
  let secondPageRequests = 0;
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    void init;
    const url = String(input);
    if (url.endsWith("/session")) {
      return Response.json({
        learner_id: "learner_synthetic_local",
        nickname: "本地学习者",
        email: "local@binnagent.invalid",
        invite_code: "BINN-LOCAL",
        account_type: "registered",
      });
    }
    if (url.endsWith("/v1/preferences")) {
      return Response.json({
        preferences: {
          assistance_mode: "ask_first",
          feedback_detail: "balanced",
          correction_tone: "gentle",
          show_decision_trace: true,
          temporary_tasks_enabled: true,
          reading_comfort: "comfortable",
          reduced_motion: false,
          skin: "paper",
          navigation_collapsed: false,
          collector_mode: "day",
        },
        version: 1,
        persisted: true,
        updated_at: "2026-08-09T09:00:00Z",
      });
    }
    if (url.includes("/training-history")) {
      return Response.json({
        items: [],
        page: 1,
        page_size: 5,
        total_items: 0,
        total_pages: 0,
        summary: options.earlyFinish ? {
          completed_sessions: 1,
          independent_sessions: 0,
          completed_tasks: 0,
          supported_tasks: 0,
          completed_last_7_days: 1,
        } : {
          completed_sessions: 3,
          independent_sessions: 2,
          completed_tasks: 6,
          supported_tasks: 1,
          completed_last_7_days: 2,
        },
      });
    }
    if (url.includes("/current-level/history")) {
      historyRequests += 1;
      if (options.failHistoryOnce && historyRequests === 1) {
        return Response.json({ detail: "temporarily_unavailable" }, { status: 503 });
      }
      if (!options.paginatedHistory) return Response.json(history);
      const page = Number(new URL(url, "http://local.test").searchParams.get("page"));
      if (page === 2 && ++secondPageRequests === 1) {
        return Response.json({ detail: "temporarily_unavailable" }, { status: 503 });
      }
      return Response.json({
        ...history,
        page,
        total_items: 7,
        total_pages: 2,
        items: page === 2 ? [{ ...history.items[0], assessment_status: "failed" }] : history.items,
      });
    }
    if (url.includes("/current-level/assessment-profile-1/evidence")) {
      return Response.json({ ...evidence, evidence_refs: options.evidenceRefs ?? evidence.evidence_refs });
    }
    if (url.endsWith("/current-level/corrections")) {
      if (options.correctionStatus === 409) {
        return Response.json({ detail: "assessment_expected_version_conflict" }, { status: 409 });
      }
      if (options.correctionStatus === 404) {
        return Response.json({ detail: "resource_not_found" }, { status: 404 });
      }
      return Response.json(
        {
          correction_id: "correction-1",
          assessment_id: "assessment-profile-1",
          queued_assessment_id: "assessment-profile-3",
          status: "recorded",
          created_at: "2026-08-09T12:00:00Z",
        },
        { status: 201 },
      );
    }
    if (url.endsWith("/v1/learner-assessment")) {
      return Response.json({ enabled: false, coverage: 0, total: 4, points: [], next_reading: null, pending: false });
    }
    if (url.endsWith("/current-level")) {
      currentRequests += 1;
      if (options.failCurrentOnce && currentRequests === 1) {
        return Response.json({ detail: "temporarily_unavailable" }, { status: 503 });
      }
      return Response.json({ ...currentLevel, ...options.levelPatch });
    }
    if (url.endsWith("/v1/usage")) {
      return Response.json({
        learner_id: "learner_synthetic_local",
        token_limit: 1000,
        input_tokens: 10,
        output_tokens: 10,
        used_tokens: 20,
        remaining_tokens: 980,
        remaining_percent: 98,
        cost_cny: "0.01",
        reset_at: null,
      });
    }
    if (url.endsWith("/v1/assets") || url.endsWith("/v1/training-materials")) {
      return Response.json([]);
    }
    if (url.endsWith("/vault-status")) {
      return Response.json({
        adapter: "disabled",
        connected: false,
        detail: "disabled",
      });
    }
    if (url.endsWith("/obsidian-plugin-status")) {
      return Response.json({
        paired: false,
        synced_context_count: 0,
        last_synced_at: null,
      });
    }
    return Response.json({ detail: "not_found" }, { status: 404 });
  });
}

describe("learner level assessment profile", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows learner-safe status, evidence, gaps, suggestions, changes and history in the existing profile", async () => {
    const fetchMock = profileFetch();
    vi.stubGlobal("fetch", fetchMock);
    render(<LearnerHomePage />);

    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    expect(await screen.findByText("还需要更多表现来确认")).toBeVisible();
    const overview = within(screen.getByRole("region", { name: "当前适配水平" }));
    expect(overview.getByText("词汇水平").nextElementSibling).toHaveTextContent("基础建立");
    expect(overview.getByText("语法掌握度").nextElementSibling).toHaveTextContent("发展中");
    expect(screen.queryByText(/当前阶段/)).not.toBeInTheDocument();
    expect(screen.getAllByText("发展中")[0]).toBeVisible();
    expect(screen.getByText(/中等置信度 · 4 条可评分证据/)).toBeVisible();
    expect(await screen.findByText("本次画像参考了 2 条可用证据")).toBeVisible();
    expect(screen.getByText("优先补充词汇表现")).toBeVisible();
    expect(screen.getByText(/至少间隔 24 小时/)).toBeVisible();
    expect(screen.getByText("这次变化正在人工核对")).toBeVisible();
    expect(screen.getByText("画像已根据新证据更新。")).toBeVisible();
    const readingStats = within(screen.getByRole("region", { name: "阅读统计" }));
    expect(readingStats.getByText("累计独立作答").nextElementSibling).toHaveTextContent("83%");
    expect(readingStats.getByText("5 / 6 项未使用提示")).toBeVisible();
    expect(screen.queryByText(/checkpoint|Prompt|chain_of_thought|审计/)).not.toBeInTheDocument();

    expect(screen.getByLabelText("请说明哪里不符合实际")).not.toBeVisible();
    fireEvent.click(screen.getByText("提交画像纠正"));
    expect(screen.getByLabelText("请说明哪里不符合实际")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "要核对的内容" }));
    fireEvent.click(screen.getByRole("option", { name: "词汇维度" }));
    fireEvent.change(screen.getByLabelText("请说明哪里不符合实际"), {
      target: { value: "这次词汇题是在老师提示后完成的。" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交说明并重新核对" }));

    const notice = await screen.findByText(/已记录你的说明/);
    await waitFor(() => expect(notice).toHaveFocus());
    const correctionCall = fetchMock.mock.calls.find(([url]) =>
      String(url).endsWith("/current-level/corrections"),
    );
    expect(correctionCall?.[1]?.method).toBe("POST");
    expect(JSON.parse(String(correctionCall?.[1]?.body))).toMatchObject({
      assessment_id: "assessment-profile-1",
      expected_version: 7,
      dimension: "vocabulary",
      evidence_ref: null,
      correction_kind: "dimension_disputed",
      rationale: "这次词汇题是在老师提示后完成的。",
      idempotency_key: expect.stringMatching(/^profile-correction:/),
    });
  });

  it("keeps the current assessment visible and retries a separate history failure", async () => {
    vi.stubGlobal("fetch", profileFetch({ failHistoryOnce: true }));
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    expect(await screen.findByText("本次画像参考了 2 条可用证据")).toBeVisible();
    expect(screen.queryByText("学习画像暂时无法读取")).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "重新读取画像历史" }));
    expect(await screen.findByText("这次变化正在人工核对")).toBeVisible();
  });

  it("preserves the visible assessment page while its next page fails and retries the requested page", async () => {
    const fetchMock = profileFetch({ paginatedHistory: true });
    vi.stubGlobal("fetch", fetchMock);
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));
    const next = await screen.findByRole("button", { name: "下一页" });
    next.focus();
    fireEvent.click(next);
    expect(await screen.findByText("暂时无法读取第 2 页，下方仍显示第 1 页。")).toBeVisible();
    expect(screen.getByText("这次变化正在人工核对")).toBeVisible();
    expect(next).toHaveFocus();

    const retry = screen.getByRole("button", { name: "重新读取画像历史" });
    retry.focus();
    fireEvent.click(retry);
    expect(await screen.findByText("第 2 / 2 页")).toBeVisible();
    expect(screen.getByText("这次更新暂未完成")).toBeVisible();
    expect(retry).toHaveFocus();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("/current-level/history?page=2"))).toHaveLength(2);
  });

  it("counts recently closed reading sessions separately from completed tasks", async () => {
    vi.stubGlobal("fetch", profileFetch({ earlyFinish: true }));
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    const readingStats = within(screen.getByRole("region", { name: "阅读统计" }));
    expect(await readingStats.findByText("完成 0 项任务")).toBeVisible();
    expect(readingStats.getByText("近 7 天已收尾的阅读").nextElementSibling).toHaveTextContent(/^1 轮$/);
    expect(readingStats.getByText("累计收尾的阅读").nextElementSibling).toHaveTextContent("1 轮");
    expect(readingStats.getByText("暂无已完成的作答")).toBeVisible();
  });

  it("groups unscored reading records without assigning them answers or support, and keeps them selectable for correction", async () => {
    vi.stubGlobal("fetch", profileFetch({
      earlyFinish: true,
      evidenceRefs: unscoredReading,
      levelPatch: { status: "insufficient_evidence", evidence_count: 0, overall_level: null },
    }));
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    expect(await screen.findByRole("heading", { name: "暂无可用证据" })).toBeVisible();
    expect(screen.getByText("证据不足")).toBeVisible();
    expect(screen.getByText("3 条阅读记录暂无可评分作答。")).toBeVisible();
    expect(screen.queryByText("阅读作答")).not.toBeInTheDocument();
    expect(screen.queryByText("使用过帮助")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("提交画像纠正"));
    fireEvent.click(screen.getByRole("button", { name: "要核对的内容" }));
    expect(screen.getAllByRole("option", { name: /阅读记录 · 暂无可评分作答/ })).toHaveLength(3);
  });

  it("counts only usable evidence and keeps accurate support labels in a mixed assessment", async () => {
    const availableReading = { ...evidence.evidence_refs[0]!, independence: "supported" };
    const deletedReading = { ...unscoredReading[0]!, reference_id: "reading-deleted", availability: "deleted" };
    vi.stubGlobal("fetch", profileFetch({ evidenceRefs: [availableReading, ...unscoredReading, deletedReading] }));
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    expect(await screen.findByRole("heading", { name: "本次画像参考了 1 条可用证据" })).toBeVisible();
    expect(screen.getByText("3 条阅读记录暂无可评分作答。")).toBeVisible();
    expect(screen.getByText("1 条证据当前不可用。")).toBeVisible();
    expect(screen.getByText("使用过帮助")).not.toBeVisible();
    fireEvent.click(screen.getByText(/^查看作答记录/));
    expect(screen.getByText("使用过帮助")).toBeVisible();
  });

  it.each([
    [409, "画像刚刚有了新版本"],
    [404, "这项评估或证据已不可用"],
  ] as const)(
    "keeps the correction draft and refreshes after a %s response",
    async (status, message) => {
      vi.stubGlobal("fetch", profileFetch({ correctionStatus: status }));
      render(<LearnerHomePage />);
      fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));
      await screen.findByText("还需要更多表现来确认");
      fireEvent.click(screen.getByText("提交画像纠正"));
      const rationale = screen.getByLabelText("请说明哪里不符合实际");
      await waitFor(() => expect(rationale).toBeEnabled());
      fireEvent.change(rationale, {
        target: { value: "这条判断需要重新核对。" },
      });
      fireEvent.click(screen.getByRole("button", { name: "提交说明并重新核对" }));

      expect(await screen.findByText(new RegExp(message))).toBeVisible();
      expect(rationale).toHaveValue("这条判断需要重新核对。");
    },
  );

  it("announces a load error and lets the learner retry without leaving the profile", async () => {
    vi.stubGlobal("fetch", profileFetch({ failCurrentOnce: true }));
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("学习画像暂时无法读取");
    fireEvent.click(screen.getByRole("button", { name: "重新读取画像" }));
    expect(await screen.findByText("还需要更多表现来确认")).toBeVisible();
  });

  it.each([
    ["not_started", "等待第一批可评分表现"],
    ["queued", "新证据已收到"],
    ["running", "正在根据新证据更新"],
    ["awaiting_review", "这次变化正在人工核对"],
    ["needs_more_evidence", "还需要更多表现来确认"],
    ["completed", "画像已核对完成"],
    ["failed", "这次更新暂未完成"],
    ["cancelled", "这次更新已停止"],
    ["superseded", "已由更新的证据接续处理"],
  ] as const)("translates %s into learner language", (status, title) => {
    expect(learnerAssessmentStatusCopy(status, true).title).toBe(title);
  });
});
