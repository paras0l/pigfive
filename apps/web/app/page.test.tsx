import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import obsidianPlugin from "../../../integrations/obsidian/manifest.json";
import LearnerHomePage from "./page";
import { completedStageProgress } from "../src/shared/shell/learning-experience";
import { CompletionPanel, LearnerUsageDrawer } from "../src/shared/shell/learning-experience-overlays";
import type { LearnerWorkspaceView } from "../src/shared/api/contracts";
import {
  loadDraft,
  loadResumeRunId,
  loadWorkspaceNote,
  saveResumeRunId,
} from "../src/features/reading/draft-storage";
import type { LearnerIdentity } from "../src/features/account/auth-api";

const resumableWorkspace = {
  run: {
    workflow_run_id: "workflow_run_resume_0001",
    run_kind: "practice",
    predecessor_run_id: null,
    lifecycle: "active",
    stage: "matched_reading",
    version: 3,
    current_task_id: "task_resume_0001",
    task_refs: [],
    match_decisions: [],
    difficulty_feedback_status: "pending",
    difficulty_rating: null,
    next_task_placeholder_id: null,
    completion_gaps: [],
    created_at: "2026-07-18T08:00:00Z",
    updated_at: "2026-07-18T08:10:00Z",
    replayed: false,
  },
  task: {
    task_id: "task_resume_0001",
    workflow_run_id: "workflow_run_resume_0001",
    task_type: "matched_reading",
    state: "active",
    version: 1,
    highest_hint_level: 0,
    current_content_version_id: "reading_resume_v1",
    annotation_count: 0,
    annotations: [],
    attempts: [],
    interventions: [],
    revisions: [],
    intervention_count: 0,
    revision_count: 0,
    completion_gaps: [],
    replayed: false,
  },
  material: {
    content_type: "matched_reading",
    content_version_id: "reading_resume_v1",
    title: "Cached Passage",
    paragraphs: [
      {
        paragraph_id: "paragraph_1",
        text: "A cached learning task remains intact.",
      },
    ],
    allowed_annotations: ["vocabulary", "logic"],
    question: {
      question_id: "question_resume_0001",
      prompt: "What is preserved?",
      options: [
        { option_id: "A", text: "The task position" },
        { option_id: "B", text: "Nothing" },
      ],
    },
    grammar_challenge: {
      challenge_id: "grammar_resume_0001",
      construction_id: "sentence.core.subject_verb_agreement.v1",
      construction_title: "主谓一致",
      selection_reason_codes: [],
      tested_facet: "form",
      status: "pending",
      attempt_count: 0,
      hint_revealed: false,
      error_type: null,
      hint: null,
      answer: null,
      task_kind: "correct_form",
      prompt: "Find and correct the error.",
      options: [],
    },
  },
} satisfies LearnerWorkspaceView;

describe("learner home", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    localStorage.clear();
    let serverPreferences = {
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
    };
    let preferencesPersisted = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).endsWith("/v1/learner-assessment")) {
          return Response.json({ enabled: false, coverage: 0, total: 4, points: [], next_reading: null, pending: false });
        }
        if (String(input).endsWith("/v1/profile/current-level")) {
          return Response.json({ status: "insufficient_evidence", assessment_id: null, assessment_status: "not_started" });
        }
        if (String(input).endsWith("/v1/usage")) {
          return new Response(
            JSON.stringify({
              learner_id: "learner_synthetic_local",
              token_limit: 1_000_000,
              input_tokens: 7_500,
              output_tokens: 2_500,
              used_tokens: 10_000,
              remaining_tokens: 990_000,
              remaining_percent: 99,
              cost_cny: "0.135856",
              reset_at: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (String(input).endsWith("/v1/preferences")) {
          if (init?.method === "PUT") {
            serverPreferences = JSON.parse(String(init.body)) as typeof serverPreferences;
            preferencesPersisted = true;
          }
          return new Response(
            JSON.stringify({
              preferences: serverPreferences,
              version: preferencesPersisted ? 1 : 0,
              persisted: preferencesPersisted,
              updated_at: preferencesPersisted ? "2026-07-23T12:00:00Z" : null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            learner_id: "learner_synthetic_local",
            nickname: "本地学习者",
            email: "local@binnagent.invalid",
            invite_code: "BINN-LOCAL",
            account_type: "registered",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );
  });

  it("opens knowledge review for a learner with no connected notes", async () => {
    const fallbackFetch = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith("/v1/learner-assessment")) return fallbackFetch(input, init);
      const untested = { phase: "untested", next_review_at: null, review_due: false };
      return Response.json({
        enabled: true, coverage: 1, total: 4, pending: false, next_reading: null,
        points: [{
          id: "concession", title: "让步关系", can_do: "识别 although 表达的让步",
          reading: { ...untested, phase: "check" }, quiz: untested,
          short_offer: "check", can_review: true, recent_evidence: [],
        }],
      });
    });
    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习进度" }));
    fireEvent.click(await screen.findByRole("button", { name: "做复习短测" }));
    const review = within(await screen.findByRole("region", { name: "知识点短测" }));
    expect(await review.findByRole("checkbox", { name: "让步关系 · 换题核实" })).toBeVisible();
  });

  it("keeps the experience focused on reading", async () => {
    render(<LearnerHomePage />);

    expect(await screen.findByRole("heading", { name: "语境实验室" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "从一篇英文文章开始" })).toBeVisible();
    expect(screen.queryByText(/考试方向|目标分数|校准/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始阅读" })).toBeEnabled();
    const usageTrigger = await screen.findByRole("button", { name: "词元用量" });
    expect(usageTrigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region", { name: "AI 用量详情" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "词元用量" })).toBe(usageTrigger);
    fireEvent.click(usageTrigger);
    expect(usageTrigger).toHaveAttribute("aria-expanded", "true");
    const usagePanel = screen.getByRole("region", { name: "AI 用量详情" });
    expect(usagePanel).toHaveAttribute("data-usage-status", "healthy");
    expect(within(usagePanel).getByText("剩余使用额度")).toBeVisible();
    expect(within(usagePanel).getByText("99.0%")).toBeVisible();
    expect(within(usagePanel).getByText(/已用 1万 · ¥0\.1359/)).toBeVisible();
    fireEvent.mouseLeave(usageTrigger.closest(".learner-usage-drawer")!);
    expect(usageTrigger).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(usageTrigger, { key: "Escape" });
    expect(usageTrigger).toHaveAttribute("aria-expanded", "false");
    expect(usageTrigger).toHaveFocus();
    expect(screen.getByRole("button", { name: "开始阅读" })).toBeEnabled();
    expect(screen.queryByText(/聊天/)).not.toBeInTheDocument();
  });

  it("keeps the water level and drawer details in sync as quota is spent and replenished", () => {
    function drawerAt(remaining: number) {
      const used = 1000 - remaining;
      return (
        <LearnerUsageDrawer
          placement="edge"
          usage={{
            learner_id: "learner_synthetic_local",
            token_limit: 1000,
            input_tokens: used,
            output_tokens: 0,
            used_tokens: used,
            remaining_tokens: remaining,
            remaining_percent: remaining / 10,
            cost_cny: "0",
            reset_at: null,
          }}
        />
      );
    }

    const { rerender } = render(drawerAt(1000));
    const trigger = screen.getByRole("button", { name: "词元用量" });
    fireEvent.click(trigger);
    const meter = screen.getByRole("progressbar", { name: "剩余使用额度百分比" });
    for (const tokens of [1000, 375, 0, 1000]) {
      rerender(drawerAt(tokens));
      const percent = tokens / 10;
      expect(trigger).toHaveTextContent(/^词元用量$/);
      expect(trigger.style.getPropertyValue("--usage-remaining")).toBe(`${percent}%`);
      expect(trigger).toHaveAccessibleDescription(`剩余使用额度 ${percent.toFixed(1)}%`);
      expect(meter).toHaveProperty("value", percent);
    }
  });

  it("keeps a first-time learner's saved skin aligned after reload", async () => {
    const firstRender = render(<LearnerHomePage />);
    fireEvent.click(
      within(await screen.findByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    expect(await screen.findByRole("radio", { name: /布偶猫陪伴/ })).toBeEnabled();
    expect(document.querySelector('[data-ui-anchor="settings-form"]')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-ui-anchor="settings-section"]')).toHaveLength(3);
    expect(screen.getByRole("checkbox", { name: /展示判断依据/ }).parentElement).toHaveAttribute(
      "data-ui-anchor",
      "toggle-control",
    );
    fireEvent.click(screen.getByRole("radio", { name: /布偶猫陪伴/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存偏好" }));
    expect(await screen.findByText("偏好已保存到当前账号。")).toBeVisible();
    expect(document.documentElement).toHaveAttribute("data-theme", "ragdoll");

    firstRender.unmount();
    render(<LearnerHomePage />);
    expect(await screen.findByRole("button", { name: "开始阅读" })).toBeEnabled();
    expect(document.documentElement).toHaveAttribute("data-theme", "ragdoll");

    fireEvent.click(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    expect(await screen.findByRole("radio", { name: /布偶猫陪伴/ })).toBeChecked();
  });

  it("shows reading statistics on the progress page and keeps practice counts from an older browser profile", async () => {
    localStorage.setItem("pigfive:learner-experience:v1:learner_synthetic_local", JSON.stringify({
      schemaVersion: 1,
      profile: { exam_track: "english_2", target_score: 75 },
      temporaryTasksCompleted: 3,
    }));

    render(<LearnerHomePage />);

    expect(await screen.findByRole("heading", { name: "语境实验室" })).toBeVisible();
    expect(screen.queryByText("英语二")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /^(近 7 天阅读|阅读记录|辅助练习)$/ })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "偏好设置" })[0]).toBeEnabled();
    expect(screen.getByRole("button", { name: "开始阅读" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "查看学习进度" }));
    const stats = within(await screen.findByRole("region", { name: "阅读统计" }));
    expect(stats.getByText("近 7 天已收尾的阅读")).toBeVisible();
    expect(stats.getByText("累计收尾的阅读")).toBeVisible();
    expect(stats.getByText("临时迁移任务").parentElement).toHaveTextContent("3 项");
  });

  it("pages account-scoped training history from the server", async () => {
    const historyItems = Array.from({ length: 6 }, (_, index) => ({
      workflow_run_id: `workflow_run_history_${index + 1}`,
      run_version: 10 + index,
      completed_at: new Date(2026, 6, index === 1 ? 22 : 22 - index, 9, index === 1 ? 33 : 42).toISOString(),
      material_title: index === 5 ? undefined : `Reading passage ${index + 1}`,
      difficulty_rating: index === 0 ? null : "matched",
      completed_task_count: index === 0 ? 0 : 2,
      supported_task_count: index === 1 ? 1 : 0,
      matched_content_version_id: `reading_${index + 1}`,
    }));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
        if (url.includes("/training-history")) {
          const page = Number(new URL(url, "http://test").searchParams.get("page") ?? "1");
          return Response.json({
            items: page === 1 ? historyItems.slice(0, 5) : historyItems.slice(5),
            page,
            page_size: 5,
            total_items: 6,
            total_pages: 2,
            summary: {
              completed_sessions: 6,
              independent_sessions: 4,
              completed_tasks: 10,
              supported_tasks: 1,
              completed_last_7_days: 6,
            },
          });
        }
        if (url.endsWith("/assets") || url.endsWith("/training-materials")) {
          return Response.json([]);
        }
        return Response.json({});
      }),
    );

    render(<LearnerHomePage />);

    expect(await screen.findByText("第 1 / 2 页")).toBeVisible();
    const history = within(screen.getByRole("region", { name: "最近阅读" }));
    const first = history.getByRole("heading", { name: "Reading passage 1" }).closest("li")!;
    const second = history.getByRole("heading", { name: "Reading passage 2" }).closest("li")!;
    expect(first.parentElement).toBe(second.parentElement);
    expect(first).toHaveTextContent("无完整作答");
    expect(first).not.toHaveTextContent(/0 个任务|未评价难度/);
    expect(second).toHaveTextContent("完成 2 项，其中 1 项用过提示");
    expect(second).toHaveTextContent("难度刚刚好");
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("第 2 / 2 页")).toBeVisible();
    expect(history.getByRole("heading", { name: /^\d\d:\d\d$/ })).toBeVisible();
    expect(history.getByText(/独立完成 2 项/)).toBeVisible();
  });

  it("keeps a resumable task on the home page and caches an immediate draft when leaving", async () => {
    saveResumeRunId("learner_synthetic_local", resumableWorkspace.run.workflow_run_id);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
        if (url.endsWith("/resume-workspace")) {
          return Response.json({
            available: true,
            workspace: resumableWorkspace,
          });
        }
        if (url.endsWith("/material-feedback")) {
          return Response.json({
            sentiment: "good",
            created_at: "2026-07-23T12:00:00Z",
          });
        }
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);

    expect(await screen.findByRole("button", { name: "继续阅读" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "继续阅读" })).toHaveAccessibleDescription(/已提交的进度会随账号恢复/);

    fireEvent.click(screen.getByRole("button", { name: "继续阅读" }));
    expect(screen.getByRole("heading", { name: "Cached Passage" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "进入标注模式" }));
    expect(document.querySelector(".reading-trace-summary")).toHaveTextContent(
      "本篇留下 0 处标注 · 0 条随记 · 0 个熟词生义",
    );
    expect(screen.getAllByRole("complementary", { name: "左侧阅读痕迹" })).toHaveLength(2);
    expect(screen.getAllByRole("complementary", { name: "右侧阅读痕迹" })).toHaveLength(2);
    expect(screen.getAllByText(/痕迹会留在原文旁/)).toHaveLength(2);
    expect(document.querySelector(".workspace-shell")).toHaveClass("annotation-mode-active");
    fireEvent.click(screen.getByRole("button", { name: "标注模式" }));
    fireEvent.click(screen.getByRole("button", { name: "退出标注模式" }));
    expect(document.querySelector(".reading-trace-summary")).not.toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "左侧阅读痕迹" })).not.toBeInTheDocument();
    expect(document.querySelector(".workspace-shell")).not.toHaveClass("annotation-mode-active");
    const positiveFeedback = screen.getByRole("button", { name: "这篇文章有帮助" });
    const negativeFeedback = screen.getByRole("button", { name: "这篇文章没帮助" });
    const feedbackExplanation = "每篇文章可评价一次，用于改进后续选材。";
    expect(positiveFeedback).toHaveAccessibleDescription(feedbackExplanation);
    expect(negativeFeedback).toHaveAccessibleDescription(feedbackExplanation);
    fireEvent.click(positiveFeedback);
    expect(await screen.findByText("已记录：有帮助")).toBeVisible();
    expect(negativeFeedback).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: /我的解释 · V1/ }), {
      target: { value: "My cached explanation." },
    });

    fireEvent.click(screen.getByRole("button", { name: "阅读首页" }));
    expect(screen.getByRole("button", { name: "继续阅读" })).toBeEnabled();
    expect(loadDraft(resumableWorkspace)?.text).toBe("My cached explanation.");
  });

  it("archives a nonblank anytime note when leaving its editor and retries the same note", async () => {
    const { task, material, run } = resumableWorkspace;
    saveResumeRunId("learner_synthetic_local", run.workflow_run_id);
    const timestamp = "2026-11-30T12:00:00Z";
    const savedAsset = {
      asset_id: "asset_anytime_note",
      kind: "reading_skill",
      title: `随时记 · ${material.title}`,
      tags: ["随时记"],
      source_type: "task",
      source_title: material.title,
      source_task_id: task.task_id,
      evidence_status: "pending_validation",
      evidence_count: 0,
      starred: false,
      sync_status: "pending_export",
      created_at: timestamp,
      updated_at: timestamp,
      version: 1,
    };
    const saveNote = vi.fn()
      .mockImplementationOnce(() => Response.json({}, { status: 503 }))
      .mockImplementationOnce(() => Response.json(savedAsset, { status: 201 }));
    const fetchMock = vi.mocked(fetch);
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, options) => {
      const url = String(input);
      if (url.endsWith("/resume-workspace")) return Response.json({
        available: true,
        workspace: resumableWorkspace,
      });
      if (url.endsWith("/v1/assets")) {
        return options?.method === "POST"
          ? saveNote(JSON.parse(String(options.body)))
          : Response.json([]);
      }
      return defaultFetch(input, options);
    });

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "继续阅读" }));
    Object.assign(document.getElementById("reading-task")!, { scrollTo: vi.fn() });
    fireEvent.click(screen.getByRole("tab", { name: /随时记/ }));
    const editor = screen.getByRole("textbox", { name: "我的本篇随想" });
    fireEvent.change(editor, { target: { value: " \n " } });
    fireEvent.blur(editor);
    expect(saveNote).not.toHaveBeenCalled();

    const note = "这一句的主干\n\n- 主句\n  - 插入语";
    fireEvent.change(editor, { target: { value: note } });
    fireEvent.blur(editor);
    const retry = await screen.findByRole("button", { name: "重试加入学习资产" });
    expect(loadWorkspaceNote(task.task_id, task.current_content_version_id)?.text).toBe(note);
    expect(saveNote).toHaveBeenCalledWith(expect.objectContaining({
      source_task_id: task.task_id,
      task_note_id: expect.stringContaining(task.current_content_version_id),
      initial_content: `## 随时记\n\n${note}`,
    }));

    fireEvent.click(retry);
    expect(await screen.findByText("已加入学习资产，可同步到 Obsidian")).toBeVisible();
    expect(saveNote.mock.calls[1]).toEqual(saveNote.mock.calls[0]);
    fireEvent.blur(editor);
    fireEvent.click(screen.getByRole("tab", { name: "本步任务" }));
    expect(saveNote).toHaveBeenCalledTimes(2);
  });

  it("keeps the cached run pointer when the resume service is temporarily unavailable", async () => {
    saveResumeRunId("learner_synthetic_local", resumableWorkspace.run.workflow_run_id);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/session")) {
          return Response.json({
            learner_id: "learner_synthetic_local",
            nickname: "本地学习者",
            email: "local@binnagent.invalid",
            invite_code: "BINN-LOCAL",
            account_type: "registered",
          });
        }
        return Response.json({ detail: "temporarily_unavailable" }, { status: 503 });
      }),
    );

    render(<LearnerHomePage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("阅读位置已保留");
    expect(loadResumeRunId("learner_synthetic_local")).toBe(resumableWorkspace.run.workflow_run_id);
    expect(screen.getByRole("button", { name: "重试打开文章" })).toBeEnabled();
  });

  it("offers a new article when an old cached run is gone", async () => {
    saveResumeRunId("learner_synthetic_local", resumableWorkspace.run.workflow_run_id);
    const fallbackFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/resume-workspace")) return Response.json({}, { status: 404 });
      return fallbackFetch(input, init);
    }));

    render(<LearnerHomePage />);

    expect(await screen.findByRole("button", { name: "开始阅读" })).toBeEnabled();
    expect(loadResumeRunId("learner_synthetic_local")).toBeNull();
  });

  it("retries opening an already created run without creating a second run", async () => {
    const fallbackFetch = globalThis.fetch;
    const createRun = vi.fn<(body: unknown) => Response>(
      () => Response.json(resumableWorkspace.run, { status: 201 }),
    );
    const readWorkspace = vi.fn()
      .mockResolvedValueOnce(Response.json({ detail: "temporarily_unavailable" }, { status: 503 }))
      .mockResolvedValueOnce(Response.json(resumableWorkspace));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/v1/runs") && init?.method === "POST") return createRun(JSON.parse(String(init.body)));
      if (url.endsWith(`/${resumableWorkspace.run.workflow_run_id}/workspace`)) return readWorkspace();
      return fallbackFetch(input, init);
    }));

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "开始阅读" }));
    expect(await screen.findByRole("heading", { name: "阅读已准备好" })).toBeVisible();
    expect(loadResumeRunId("learner_synthetic_local")).toBe(resumableWorkspace.run.workflow_run_id);
    fireEvent.click(screen.getByRole("button", { name: "返回学习首页" }));
    fireEvent.click(screen.getByRole("button", { name: "继续阅读" }));
    fireEvent.click(screen.getByRole("button", { name: "重试打开文章" }));

    expect(await screen.findByRole("heading", { name: "Cached Passage" })).toBeVisible();
    expect(createRun).toHaveBeenCalledExactlyOnceWith({});
    expect(readWorkspace).toHaveBeenCalledTimes(2);
  });

  it("opens the evidence-based profile and preference controls", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "查看学习进度" }));
    expect(screen.getByRole("heading", { name: "学习进度" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "你的专属邀请码" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "返回" })).not.toBeInTheDocument();

    fireEvent.click(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    expect(await screen.findByRole("heading", { name: "你的专属邀请码" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "偏好设置" })).toBeVisible();
    expect(screen.getByText("BINN-LOCAL")).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "你的专属邀请码" }).closest("section"),
    ).toHaveTextContent("已成功邀请 0 人");
    fireEvent.click(screen.getByRole("button", { name: "复制邀请码" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("BINN-LOCAL"));
    expect(await screen.findByText("邀请码已复制。")).toBeVisible();
    expect(screen.getByRole("combobox", { name: "选中原文时的提示" })).not.toHaveAccessibleDescription();
    expect(screen.getByRole("button", { name: "复制邀请码" })).not.toHaveAccessibleDescription();
    expect(screen.getByRole("checkbox", { name: "允许插入短练习" })).toHaveAccessibleDescription(/1–3 分钟.*可随时退出/);
    expect(screen.getByRole("button", { name: "保存偏好" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "撤销修改" })).not.toBeInTheDocument();

    const legendaryTier = screen.getByRole("button", {
      name: "布偶猫陪伴的传说等级说明",
    });
    expect(legendaryTier).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(legendaryTier);
    expect(screen.getByRole("region", { name: "传说等级效果" })).toHaveTextContent(
      "皮肤专属页面布局和角色安全区",
    );
    const collectorTier = screen.getByRole("button", {
      name: "海豹夏日乐园的典藏等级说明",
    });
    fireEvent.click(collectorTier);
    expect(screen.getByRole("region", { name: "典藏等级效果" })).toHaveTextContent("完整外观");
    expect(screen.getByRole("radio", { name: /纸上专注/ })).toBeChecked();

    fireEvent.click(screen.getByRole("radio", { name: /布偶猫陪伴/ }));
    expect(document.documentElement).toHaveAttribute("data-theme", "ragdoll");
    expect(screen.getByText("有未保存的修改。")).toBeVisible();
    expect(screen.getByRole("button", { name: "撤销修改" })).toBeEnabled();
    expect(document.querySelector('[data-ui-anchor="app-shell"]')).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "阅读首页" }));
    expect(document.documentElement).toHaveAttribute("data-theme", "paper");

    fireEvent.click(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    expect(await screen.findByRole("radio", { name: /布偶猫陪伴/ })).toBeChecked();
    expect(document.documentElement).toHaveAttribute("data-theme", "ragdoll");
    expect(screen.getByText("有未保存的修改。")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "撤销修改" }));
    expect(screen.getByRole("radio", { name: /纸上专注/ })).toBeChecked();
    expect(document.documentElement).toHaveAttribute("data-theme", "paper");

    fireEvent.click(screen.getByRole("radio", { name: /布偶猫陪伴/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存偏好" }));
    expect(await screen.findByText("偏好已保存到当前账号。")).toBeVisible();
    expect(screen.getByRole("radio", { name: /布偶猫陪伴/ })).toBeChecked();
    expect(document.documentElement).toHaveAttribute("data-theme", "ragdoll");
  });

  it("requires a successful preference read and preserves settings during concurrent navigation changes", async () => {
    const fallbackFetch = globalThis.fetch;
    const serverState = {
      assistance_mode: "quiet",
      feedback_detail: "detailed",
      correction_tone: "direct",
      show_decision_trace: true,
      temporary_tasks_enabled: true,
      reading_comfort: "comfortable",
      reduced_motion: false,
      skin: "paper",
      navigation_collapsed: false,
      collector_mode: "day",
    };
    const respond = (preferences: typeof serverState) => Response.json({
      preferences,
      version: 1,
      persisted: true,
      updated_at: "2026-11-23T12:00:00Z",
    });
    let readCount = 0;
    let releaseSave = () => {};
    const firstSave = new Promise<void>((resolve) => { releaseSave = resolve; });
    const writes: (typeof serverState)[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith("/v1/preferences")) return fallbackFetch(input, init);
      if (init?.method !== "PUT") {
        readCount += 1;
        return readCount === 1 ? Response.json({}, { status: 503 }) : respond(serverState);
      }
      const next = JSON.parse(String(init.body)) as typeof serverState;
      writes.push(next);
      if (writes.length === 1) await firstSave;
      return respond(next);
    }));

    render(<LearnerHomePage />);
    fireEvent.click(within(await screen.findByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
      name: "偏好设置",
    }));
    const retry = await screen.findByRole("button", { name: "重新读取偏好" });
    expect(screen.queryByRole("button", { name: "保存偏好" })).not.toBeInTheDocument();
    expect(writes).toHaveLength(0);
    fireEvent.click(retry);
    expect(await screen.findByRole("combobox", { name: "选中原文时的提示" })).toHaveTextContent("只保留标记");
    const tone = screen.getByRole("combobox", { name: "反馈语气" });
    expect(tone).toHaveTextContent("直接指出");
    fireEvent.keyDown(tone, { key: "ArrowDown" });
    expect(within(screen.getByRole("listbox", { name: "反馈语气" })).getAllByRole("option")
      .map((option) => option.textContent)).toEqual(["温和提示", "鼓励优先", "提问引导", "直接指出"]);
    fireEvent.keyDown(tone, { key: "ArrowUp" });
    fireEvent.keyDown(tone, { key: "Enter" });
    expect(tone).toHaveTextContent("提问引导");
    fireEvent.click(screen.getByRole("combobox", { name: "页面留白" }));
    fireEvent.click(screen.getByRole("option", { name: "宽松" }));
    fireEvent.click(screen.getByRole("button", { name: "保存偏好" }));
    const updatedPreferences = { ...serverState, reading_comfort: "spacious", correction_tone: "guided" };
    await waitFor(() => expect(writes).toEqual([updatedPreferences]));
    fireEvent.click(screen.getByRole("button", { name: "收起左侧导航" }));
    expect(screen.getByRole("button", { name: "展开左侧导航" })).toBeVisible();
    expect(writes).toHaveLength(1);
    releaseSave();

    expect(await screen.findByText("偏好已保存到当前账号。")).toBeVisible();
    await waitFor(() => expect(writes).toEqual([
      updatedPreferences,
      { ...updatedPreferences, navigation_collapsed: true },
    ]));
    expect(tone).toHaveTextContent("提问引导");
    expect(screen.getByRole("button", { name: "展开左侧导航" })).toBeVisible();
  });

  it("opens the collector artbook after previewing the summer seal skin", async () => {

    render(<LearnerHomePage />);
    await screen.findByRole("heading", { name: "语境实验室" });
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    fireEvent.click(await screen.findByRole("radio", { name: /海豹夏日乐园/ }));

    expect(document.documentElement).toHaveAttribute("data-theme", "seal-summer");
    expect(document.documentElement).toHaveAttribute("data-theme-tier", "collector");
    fireEvent.click(screen.getByRole("button", { name: "打开海豹夏日乐园皮肤图鉴" }));
    expect(screen.getByRole("dialog", { name: "海豹夏日乐园" })).toBeVisible();
    expect(screen.getByRole("img", { name: "海豹夏日乐园角色概念设定" })).toBeVisible();
    expect(screen.getByRole("img", { name: "海豹夏日乐园组件装饰资源" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "关闭皮肤图鉴" }));
    expect(screen.queryByRole("dialog", { name: "海豹夏日乐园" })).not.toBeInTheDocument();
  });

  it("switches the collector skin between complete day and night presentations", async () => {

    render(<LearnerHomePage />);
    await screen.findByRole("heading", { name: "语境实验室" });
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    );
    const collectorSkin = await screen.findByRole("radio", { name: /海豹夏日乐园/ });
    expect(screen.queryByRole("group", { name: "典藏昼夜模式" })).not.toBeInTheDocument();
    fireEvent.click(collectorSkin);
    const preferenceMode = screen.getByRole("group", { name: "典藏昼夜模式" });
    expect(preferenceMode).toBeVisible();
    expect(within(preferenceMode).queryByRole("tooltip", { hidden: true })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保存偏好" }));
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem("pigfive:theme:v1") ?? "{}")).toMatchObject({
        theme: "seal-summer",
        collectorMode: "day",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "阅读首页" }));

    const modeGroup = screen.getByRole("group", { name: "典藏昼夜模式" });
    const dayComponentCount = document.querySelectorAll("button, input, select, textarea").length;
    for (const button of within(modeGroup).getAllByRole("button")) {
      expect(button).not.toHaveAccessibleDescription();
      expect(button).not.toHaveAttribute("interestfor");
      expect(button).not.toHaveAttribute("title");
    }
    expect(within(modeGroup).queryByText("典藏昼夜")).not.toBeInTheDocument();
    expect(within(modeGroup).getByRole("button", { name: "白昼" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "查看学习进度" })).toBeVisible();
    expect(
      within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", {
        name: "偏好设置",
      }),
    ).toBeVisible();

    fireEvent.click(within(modeGroup).getByRole("button", { name: "月夜" }));
    expect(document.documentElement).toHaveAttribute("data-collector-mode", "night");
    expect(within(modeGroup).getByRole("button", { name: "月夜" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(document.querySelectorAll("button, input, select, textarea")).toHaveLength(
      dayComponentCount,
    );

    fireEvent.click(within(modeGroup).getByRole("button", { name: "白昼" }));
    expect(document.documentElement).toHaveAttribute("data-collector-mode", "day");
    expect(document.querySelectorAll("button, input, select, textarea")).toHaveLength(
      dayComponentCount,
    );
  });

  it("keeps authenticated navigation on the left and supports learning assets", async () => {

    render(<LearnerHomePage />);
    const assetNavigation = await screen.findByRole("button", {
      name: "学习资产",
    });
    const frame = assetNavigation.closest(".experience-frame");
    expect(frame).toHaveClass("training-frame");

    expect(assetNavigation).not.toHaveAttribute("title");
    fireEvent.click(assetNavigation);
    expect(screen.getByRole("heading", { name: "学习资产", level: 1 })).toBeVisible();
    expect(frame).toHaveClass("training-frame");
    const summary = screen.getByRole("region", { name: "学习资产总览" });
    expect(within(summary).getByRole("group", { name: "资产统计" })).toBeVisible();
    expect(within(summary).getByRole("group", { name: "同步连接" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "收起左侧导航" }));
    expect(frame).toHaveClass("nav-collapsed");
    expect(assetNavigation).toHaveAttribute("title", "学习资产");
    expect(screen.getByRole("button", { name: "展开左侧导航" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "新增资产" }));
    fireEvent.change(screen.getByLabelText("标题"), {
      target: { value: "转折后找作者判断" },
    });
    expect(screen.queryByLabelText("内容")).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "创建索引" })).toBeEnabled());
    expect(screen.queryByRole("heading", { name: "阅读材料" })).not.toBeInTheDocument();
  });

  it("previews a pasted note in the asset dialog and uses confirmed vocabulary without a Vault", async () => {
    const pastedNote = "今天记了 resilient（有韧性的）和 adapt（适应）。例句：Plants adapt to dry conditions.";
    const wordAsset = {
      asset_id: "asset_word_resilient", kind: "vocabulary", title: "resilient", tags: [],
      source_type: "vocabulary_import", source_title: "批量导入单词", source_task_id: null,
      evidence_status: "pending_validation", evidence_count: 0, last_verified_at: null,
      next_review_at: "2026-11-30T18:00:00Z", starred: false, sync_status: "pending_export",
      sync_error_code: null, document_uri: null, document_updated_at: null,
      created_at: "2026-11-30T18:00:00Z", updated_at: "2026-11-30T18:00:00Z", version: 1,
    };
    const imported: (typeof wordAsset)[] = [];
    const save = vi.fn()
      .mockImplementationOnce(() => Response.json({}, { status: 503 }))
      .mockImplementationOnce(() => {
        imported.push(wordAsset);
        return Response.json({ items: imported, skipped_count: 1 });
      });
    const extract = vi.fn(() => Response.json({ words: ["resilient", "adapt"] }));
    const generate = vi.fn(() => Response.json({ material_id: "from_vocabulary", status: "requested" }, { status: 202 }));
    const fetchMock = vi.mocked(fetch);
    const defaultFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, options) => {
      const url = String(input);
      if (url.endsWith("/v1/assets")) return Response.json(imported);
      if (url.endsWith("/v1/assets/obsidian-plugin-status")) {
        return Response.json({ paired: false, connection_state: "unpaired", synced_context_count: 0 });
      }
      if (url.endsWith("/v1/assets/vocabulary/extract")) {
        expect(JSON.parse(String(options?.body))).toEqual({ text: pastedNote });
        return extract();
      }
      if (url.endsWith("/v1/assets/vocabulary/import")) return save(JSON.parse(String(options?.body)));
      if (url.endsWith("/v1/training-materials/personalized")) return generate();
      return defaultFetch(input, options);
    });

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习资产" }));
    const trigger = screen.getByRole("button", { name: "新增资产" });
    fireEvent.click(trigger);
    const dialogName = { name: "新增学习资产" };
    const first = screen.getByRole("dialog", dialogName);
    fireEvent.click(within(first).getByRole("button", { name: "批量导入单词" }));
    const input = within(first).getByRole("textbox", { name: "词表或背词笔记" });
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: pastedNote } });
    fireEvent(first, new Event("cancel", { cancelable: true }));
    expect(first).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    const dialog = within(screen.getByRole("dialog", dialogName));
    expect(dialog.getByRole("textbox", { name: "词表或背词笔记" })).toHaveValue(pastedNote);
    fireEvent.click(dialog.getByRole("button", { name: "提取单词" }));
    const preview = await dialog.findByRole("textbox", { name: "待导入单词" });
    expect(extract).toHaveBeenCalledOnce();
    expect(preview).toHaveValue("resilient\nadapt");
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(preview, { target: { value: "resilient\nResilient" } });
    const submit = dialog.getByRole("button", { name: "确认导入" });
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    expect(await dialog.findByRole("alert")).toHaveTextContent("已保留词表");
    expect(preview).toHaveValue("resilient\nResilient");
    expect(save).toHaveBeenCalledWith({ words: ["resilient", "Resilient"] });
    fireEvent.click(submit);
    expect(await screen.findByText("已导入 1 个单词，跳过 1 个重复词。")).toBeVisible();
    expect(screen.queryByRole("dialog", dialogName)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "resilient" })).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "阅读首页" }));
    fireEvent.click(screen.getByRole("button", { name: "由 AI 生成阅读材料" }));
    const generationDialog = within(screen.getByRole("dialog", { name: "生成阅读材料" }));
    fireEvent.click(generationDialog.getByRole("button", { name: "开始生成" }));
    await waitFor(() => expect(generate).toHaveBeenCalledOnce());
  });

  it("opens note review only with an active Obsidian connection and returns to assets when it is lost", async () => {
    const fetchMock = vi.mocked(fetch);
    const defaultFetch = fetchMock.getMockImplementation()!;
    let connection: "waiting" | "active" | "stale" | "failed" = "waiting";
    const loadTopics = vi.fn(() => Response.json([]));
    fetchMock.mockImplementation(async (input, options) => {
      const url = String(input);
      if (url.endsWith("/v1/assets/obsidian-plugin-status")) {
        return connection === "failed" ? new Response(null, { status: 503 }) : Response.json({
          paired: true,
          connection_state: connection,
          synced_context_count: connection === "active" ? 0 : 7,
          last_synced_at: connection === "waiting" ? null : "2026-11-30T18:00:00Z",
        });
      }
      if (url.endsWith("/v1/assets/study-topics")) return loadTopics();
      return defaultFetch(input, options);
    });

    render(<LearnerHomePage />);
    const nav = within(await screen.findByRole("navigation", { name: "学习功能导航" }));
    fireEvent.click(nav.getByRole("button", { name: "学习资产" }));
    expect(await screen.findByText("等待同步")).toBeVisible();
    expect(nav.queryByRole("button", { name: "笔记复习" })).toBeNull();

    connection = "active";
    fireEvent.focus(window);
    const review = await nav.findByRole("button", { name: "笔记复习" });
    expect(loadTopics).not.toHaveBeenCalled();
    fireEvent.click(review);
    expect(review).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { name: "笔记复习", level: 1 })).toBeVisible();
    expect(await screen.findByText("还没有同步可复习的笔记。")).toBeVisible();

    connection = "stale";
    fireEvent.focus(window);
    expect(await screen.findByRole("heading", { name: "学习资产", level: 1 })).toBeVisible();
    expect(nav.queryByRole("button", { name: "笔记复习" })).toBeNull();

    connection = "active";
    fireEvent.focus(window);
    const restored = await nav.findByRole("button", { name: "笔记复习" });
    expect(restored).not.toHaveAttribute("aria-current");
    fireEvent.click(restored);
    expect(await screen.findByText("还没有同步可复习的笔记。")).toBeVisible();

    connection = "failed";
    fireEvent.focus(window);
    expect(await screen.findByText("读取失败")).toBeVisible();
    expect(nav.queryByRole("button", { name: "笔记复习" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "笔记复习", level: 1 })).toBeNull();
  });

  it("opens the Wiki via the chosen paired Vault", async () => {
    localStorage.setItem("pigfive:obsidian-vault-name", "My Study Vault");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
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
      if (url.endsWith("/v1/assets")) return Response.json([]);
      if (url.endsWith("/vault-status")) {
        return Response.json({
          adapter: "disabled",
          connected: false,
          detail: "disabled",
        });
      }
      if (url.endsWith("/obsidian-plugin-status")) {
        return Response.json({
          paired: true,
          synced_context_count: 2,
          last_synced_at: null,
        });
      }
      if (url.endsWith("/v1/training-materials")) return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习资产" }));
    expect(await screen.findByRole("link", { name: "打开 PigFive Wiki" })).toHaveAttribute(
      "href", "obsidian://pigfive-wiki?vault=My%20Study%20Vault",
    );
  });

  it("opens a plugin-synced asset through its Obsidian URI without calling the bridge", async () => {
    const documentUri = "obsidian://open?vault=bin01&file=BinnAgentX%2FAssets%2Ffirst-day.md";
    const openWindow = vi.fn();
    vi.stubGlobal("open", openWindow);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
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
      if (url.endsWith("/v1/assets")) {
        return Response.json([
          {
            asset_id: "asset_first_day",
            kind: "vocabulary",
            title: "第一天词汇",
            tags: ["binnagent", "vocabulary"],
            source_type: "obsidian",
            source_title: "Obsidian",
            source_task_id: null,
            evidence_status: "pending_validation",
            evidence_count: 0,
            last_verified_at: null,
            next_review_at: null,
            starred: false,
            sync_status: "synced",
            sync_error_code: null,
            document_uri: documentUri,
            document_updated_at: "2026-07-21T12:00:00Z",
            created_at: "2026-07-21T12:00:00Z",
            updated_at: "2026-07-21T12:00:00Z",
            version: 1,
          },
        ]);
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
          paired: true,
          synced_context_count: 1,
          last_synced_at: null,
        });
      }
      if (url.endsWith("/v1/training-materials")) return Response.json([]);
      return Response.json({ detail: "not_found" }, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "学习资产" }));
    fireEvent.click(await screen.findByRole("button", { name: "在 Obsidian 中打开" }));

    expect(openWindow).toHaveBeenCalledWith(documentUri, "_blank", "noopener,noreferrer");
    expect(fetchMock).not.toHaveBeenCalledWith(
      expect.stringContaining("/v1/assets/asset_first_day/open"),
      expect.anything(),
    );
    expect(screen.queryByText(/操作未完成（503）/)).not.toBeInTheDocument();
  });

  it("shows persistent personalized materials in the home training queue", async () => {
    const material = {
      material_id: "training_material_0001",
      title: "Why Shared Workspaces Keep Growing",
      paragraphs: [
        "Although older offices separated teams, recent evidence supports shared spaces.",
        "Readers should distinguish the concession from the writer's main claim.",
        "The same structure can carry a new judgment in a different context.",
      ],
      focus_points: ["让步信息与主句判断"],
      source_context_count: 2,
      training_eligible: true,
      start_block_reason: null,
      quality_status: "semantic_reviewed",
      status: "ready",
      started_at: null,
      completed_at: null,
      created_at: "2026-07-21T12:00:00Z",
      updated_at: "2026-07-21T12:00:00Z",
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
        if (url.endsWith("/v1/assets")) return Response.json([]);
        if (url.includes("/v1/training-history")) {
          return Response.json({
            items: [
              {
                workflow_run_id: "workflow_run_completed_0001",
                run_version: 10,
                completed_at: "2026-07-21T11:00:00Z",
                difficulty_rating: "matched",
                completed_task_count: 4,
                supported_task_count: 0,
                matched_content_version_id: "matched_reading_01_v1",
              },
            ],
            page: 1,
            page_size: 5,
            total_items: 1,
            total_pages: 1,
            summary: {
              completed_sessions: 1,
              independent_sessions: 1,
              completed_tasks: 4,
              supported_tasks: 0,
              completed_last_7_days: 1,
            },
          });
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
            paired: true,
            synced_context_count: 2,
            last_synced_at: "2026-07-21T12:00:00Z",
          });
        }
        if (url.endsWith("/v1/training-materials") && !init?.method) {
          return Response.json([material]);
        }
        if (url.includes("/v1/training-materials/page?")) {
          return Response.json({
            items: [material], page: 1, page_size: 10, total_items: 1, total_pages: 1,
          });
        }
        if (url.endsWith("/v1/runs/personalized/training_material_0001")) {
          return Response.json({
            ...resumableWorkspace,
            run: {
              ...resumableWorkspace.run,
              workflow_run_id: "workflow_run_personalized_0001",
              current_task_id: "task_personalized_0001",
            },
            task: {
              ...resumableWorkspace.task,
              task_id: "task_personalized_0001",
              workflow_run_id: "workflow_run_personalized_0001",
              current_content_version_id: material.material_id,
            },
            material: {
              ...resumableWorkspace.material,
              content_version_id: material.material_id,
              title: material.title,
              paragraphs: material.paragraphs.map((text, index) => ({
                paragraph_id: `personalized_p_0${index + 1}`,
                text,
              })),
              question: {
                ...resumableWorkspace.material.question,
                prompt: "Which statement best captures the central purpose of the passage?",
                options: resumableWorkspace.material.question.options.map((option, index) => ({
                  ...option,
                  option_id: `option_${String.fromCharCode(97 + index)}`,
                })),
              },
            },
          });
        }
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);

    expect(await screen.findByRole("heading", { name: "阅读材料" })).toBeVisible();
    expect(await screen.findByText("AI 生成原文与训练内容 · 3 段 · 选取 2 条笔记内容 · 7/21")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "开始阅读" }));
    expect(await screen.findByText(/recent evidence supports shared spaces/)).toBeVisible();
    expect(
      screen.getByRole("heading", {
        name: "Which statement best captures the central purpose of the passage?",
      }),
    ).toBeVisible();
    expect(screen.queryByText("option_a")).not.toBeInTheDocument();
    expect(screen.getByText("A", { selector: ".option-list strong" })).toBeVisible();
    expect(screen.getByRole("button", { name: "保存 V1（不结束本步）" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "提前结束本步" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "完成本次阅读" })).not.toBeInTheDocument();
  });

  it("opens Obsidian setup from the generation prompt and restores the goal after connecting", async () => {
    let connected = false;
    const submitted = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
        if (url.endsWith("/v1/assets")) return Response.json([]);
        if (url.endsWith("/vault-status")) {
          return Response.json({
            adapter: "disabled",
            connected: false,
            detail: "disabled",
          });
        }
        if (url.endsWith("/obsidian-plugin-status")) {
          return Response.json({
            paired: connected,
            synced_context_count: 0,
            last_synced_at: connected ? "2026-08-05T08:06:57Z" : null,
          });
        }
        if (url.endsWith("/training-materials/personalized")) {
          submitted(JSON.parse(String(init?.body)));
          return Response.json({ detail: "unavailable" }, { status: 503 });
        }
        if (url.endsWith("/obsidian-plugin-connections")) {
          return Response.json({
            connection_id: "obsync_remote",
            sync_secret: "secret_remote",
          });
        }
        if (url.endsWith("/v1/training-materials")) return Response.json([]);
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);

    const generate = await screen.findByRole("button", { name: "由 AI 生成阅读材料" });
    fireEvent.click(generate);
    const prompt = screen.getByRole("dialog", { name: "生成阅读材料" });
    fireEvent.change(within(prompt).getByLabelText("练习目标（可选）"), { target: { value: "练习主旨判断" } });
    expect(submitted).not.toHaveBeenCalled();
    fireEvent.click(within(prompt).getByRole("button", { name: "去配置 Obsidian" }));
    const setup = screen.getByRole("dialog", { name: "连接你的知识库" });
    const download = within(setup).getByRole("link", {
      name: `下载 Obsidian 插件 v${obsidianPlugin.version}（ZIP）`,
    });
    expect(download).toBeVisible();
    expect(download).toHaveAttribute("href", `/downloads/${obsidianPlugin.id}-v${obsidianPlugin.version}.zip`);
    expect(download).toHaveAttribute("download");
    fireEvent.click(screen.getByRole("button", { name: "生成插件连接凭据" }));
    expect(
      await screen.findByText(/PigFive 地址: http:\/\/localhost:3000\/api\/learner/),
    ).toBeVisible();
    connected = true;
    fireEvent.click(screen.getByRole("button", { name: "关闭 Obsidian 配置" }));
    expect(screen.getByRole("heading", { name: "学习资产", level: 1 })).toBeVisible();
    fireEvent.click(within(screen.getByRole("navigation", { name: "学习功能导航" })).getByRole("button", { name: "阅读首页" }));
    const generateAfterSetup = await screen.findByRole("button", { name: "由 AI 生成阅读材料" });
    expect(screen.queryByLabelText("练习目标（可选）")).not.toBeInTheDocument();
    fireEvent.click(generateAfterSetup);
    const afterSetup = within(screen.getByRole("dialog", { name: "生成阅读材料" }));
    expect(afterSetup.getByLabelText("练习目标（可选）")).toHaveValue("练习主旨判断");
    expect(submitted).not.toHaveBeenCalled();
    fireEvent.click(afterSetup.getByRole("button", { name: "开始生成" }));
    await waitFor(() => expect(submitted).toHaveBeenCalledWith({ goal: "练习主旨判断", kinds: [] }));
  });

  it("starts stage progress at zero before any stage is completed", () => {
    expect(completedStageProgress(0, 3)).toBe(0);
    expect(completedStageProgress(1, 3)).toBe(50);
    expect(completedStageProgress(2, 3)).toBe(100);
  });

  it("completes email verification and first-account registration", async () => {
    let confirmations = 0;
    let lookups = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/session")) {
          return new Response(JSON.stringify({ detail: "authentication_required" }), {
            status: 401,
          });
        }
        if (url.endsWith("/email-verifications")) {
          return Response.json({ resend_after_seconds: 60 }, { status: 202 });
        }
        if (url.endsWith("/email-verifications/confirm")) {
          confirmations += 1;
          return Response.json({
            verification_token: "verified-email-token-0001",
          });
        }
        if (url.endsWith("/lookup")) {
          lookups += 1;
          if (lookups === 1) return Response.json({ detail: "unavailable" }, { status: 503 });
          return Response.json({ accounts: [] });
        }
        if (url.endsWith("/register")) {
          return Response.json(
            {
              learner_id: "learner_registered_0001",
              nickname: "小林",
              email: "lin@example.com",
              invite_code: "BINN-NEXT",
            },
            { status: 201 },
          );
        }
        return new Response(null, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);
    expect(await screen.findByRole("heading", { name: "登录或创建学习账号" })).toBeVisible();
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "typo@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));
    expect(await screen.findByLabelText("6 位验证码")).toHaveFocus();
    const changeEmailButton = screen.getByRole("button", { name: "更换邮箱" });
    await waitFor(() => expect(changeEmailButton).toBeEnabled());
    fireEvent.click(changeEmailButton);
    await waitFor(() => expect(screen.getByLabelText("邮箱")).toHaveFocus());
    fireEvent.change(screen.getByLabelText("邮箱"), {
      target: { value: "lin@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));
    const codeInput = await screen.findByLabelText("6 位验证码");
    await waitFor(() => expect(codeInput).not.toHaveAttribute("readonly"));
    fireEvent.change(codeInput, {
      target: { value: "123 456" },
    });
    expect(codeInput).toHaveValue("123456");
    fireEvent.change(codeInput, { target: { value: "１２３４５６" } });
    expect(codeInput).toHaveValue("123456");
    fireEvent.click(screen.getByRole("button", { name: "验证并继续" }));
    expect(await screen.findByText("学习服务暂时无法连接，请稍后重试。")).toBeVisible();
    fireEvent.click(await screen.findByRole("button", { name: "验证并继续" }));
    expect(await screen.findByRole("heading", { name: "选择学习账号" })).toHaveFocus();
    expect(confirmations).toBe(1);
    fireEvent.change(await screen.findByLabelText("昵称"), {
      target: { value: "小林" },
    });
    fireEvent.change(screen.getByLabelText("邀请码"), {
      target: { value: "BINN-LOCAL-FIRST" },
    });
    fireEvent.click(screen.getByRole("button", { name: "创建并进入" }));

    expect(await screen.findByRole("heading", { name: "语境实验室" })).toBeVisible();
    expect(screen.getByText("小林")).toBeVisible();
  });

  it("opens the quiet experience-code entry and enters with code plus username", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/session")) {
          return Response.json({ detail: "authentication_required" }, { status: 401 });
        }
        if (url.endsWith("/experience-login")) {
          return Response.json({
            learner_id: "learner_experience_0001",
            nickname: "小林",
            email: "",
            invite_code: "",
            account_type: "experience",
          });
        }
        return new Response(null, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);
    fireEvent.click(await screen.findByRole("button", { name: "有体验码？直接体验" }));
    expect(screen.getByRole("dialog", { name: "使用体验码" })).toBeVisible();
    expect(screen.getByLabelText("体验码")).toHaveFocus();
    fireEvent.change(screen.getByLabelText("体验码"), {
      target: { value: "TRY-8K4MN-9KX2P" },
    });
    fireEvent.change(screen.getByLabelText("用户名"), {
      target: { value: "小林" },
    });
    fireEvent.click(screen.getByRole("button", { name: "进入体验" }));

    expect(await screen.findByRole("heading", { name: "语境实验室" })).toBeVisible();
    expect(screen.getByText("体验账号")).toBeVisible();
  });

  it("lets learners close a pending experience code dialog and recover a failed request", async () => {
    const fallbackFetch = globalThis.fetch;
    let reply: (response: Response) => void = () => {};
    const experienceLogin = vi.fn(() => new Promise<Response>((resolve) => { reply = resolve; }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/session")) return Response.json({ detail: "authentication_required" }, { status: 401 });
      if (url.endsWith("/experience-login")) return experienceLogin();
      return fallbackFetch(input, init);
    }));

    render(<LearnerHomePage />);
    const trigger = await screen.findByRole("button", { name: "有体验码？直接体验" });
    fireEvent.click(trigger);
    fireEvent.change(screen.getByLabelText("体验码"), { target: { value: "TRY-8K4MN-9KX2P" } });
    fireEvent.change(screen.getByLabelText("用户名"), { target: { value: "小林" } });
    fireEvent.click(screen.getByRole("button", { name: "进入体验" }));
    const dialog = screen.getByRole("dialog", { name: "使用体验码" });
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    expect(screen.queryByRole("dialog", { name: "使用体验码" })).not.toBeInTheDocument();
    expect(screen.getByText("体验码登录仍在进行。")).toBeVisible();
    expect(experienceLogin).toHaveBeenCalledTimes(1);
    reply(Response.json({ detail: "unavailable" }, { status: 503 }));

    expect(await screen.findByText("学习服务暂时无法连接，请稍后重试。")).toBeVisible();
    expect(screen.queryByRole("dialog", { name: "使用体验码" })).not.toBeInTheDocument();
    fireEvent.click(trigger);
    expect(screen.getByLabelText("体验码")).toHaveValue("TRY-8K4MN-9KX2P");
    expect(screen.getByLabelText("用户名")).toHaveValue("小林");
    expect(screen.getByRole("button", { name: "进入体验" })).toBeEnabled();
  });

  it("requires guest logout confirmation and offers to bind the current account first", async () => {
    const fallbackFetch = globalThis.fetch;
    const logout = vi.fn(() => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/session")) return Response.json({
        learner_id: "learner_guest_0001",
        nickname: "游客 0001",
        email: "",
        invite_code: "",
        invited_count: 0,
        account_type: "guest",
      } satisfies LearnerIdentity);
      if (url.endsWith("/logout") && init?.method === "POST") return logout();
      return fallbackFetch(input, init);
    }));

    render(<LearnerHomePage />);
    const trigger = await screen.findByRole("button", { name: "退出登录" });
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "退出游客账号？" });
    expect(within(dialog).getByRole("button", { name: "继续学习" })).toHaveFocus();
    expect(logout).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "先绑定邮箱" }));
    expect(screen.queryByRole("dialog", { name: "退出游客账号？" })).not.toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "绑定邮箱" })).toBeVisible();
    expect(logout).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /关闭/ }));
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("button", { name: "仍要退出" }));

    expect(await screen.findByRole("heading", { name: "登录或创建学习账号" })).toBeVisible();
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it("enters as a guest and reuses verification after an invitation-code error", async () => {
    let confirmations = 0;
    let upgrades = 0;
    let identity: LearnerIdentity = {
      learner_id: "learner_guest_0001",
      nickname: "游客 0001",
      email: "",
      invite_code: "",
      invited_count: 0,
      account_type: "guest",
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/session")) {
          return Response.json({ detail: "authentication_required" }, { status: 401 });
        }
        if (url.endsWith("/guest-login")) return Response.json(identity, { status: 201 });
        if (url.endsWith("/email-verifications")) {
          return Response.json({ resend_after_seconds: 60 }, { status: 202 });
        }
        if (url.endsWith("/email-verifications/confirm")) {
          confirmations += 1;
          return Response.json({
            verification_token: "guest-verified-token-0001",
          });
        }
        if (url.endsWith("/upgrade-guest")) {
          upgrades += 1;
          if (upgrades === 1) {
            return Response.json({ detail: "invalid_invitation_code" }, { status: 400 });
          }
          identity = {
            ...identity,
            email: "guest@example.com",
            invite_code: "BINN-GUEST-NEXT",
            account_type: "registered",
          };
          return Response.json(identity);
        }
        if (url.endsWith("/v1/usage")) {
          return Response.json({
            token_limit: 50000,
            input_tokens: 0,
            output_tokens: 0,
            used_tokens: 0,
            remaining_tokens: 50000,
            remaining_percent: 100,
            cost_cny: "0",
            reset_at: null,
          });
        }
        if (url.endsWith("/v1/assets") || url.endsWith("/v1/training-materials"))
          return Response.json([]);
        return Response.json({ detail: "not_found" }, { status: 404 });
      }),
    );

    render(<LearnerHomePage />);
    fireEvent.click(
      await screen.findByRole("button", {
        name: "没有邀请码？先以游客身份体验",
      }),
    );
    expect(await screen.findByText("游客账号")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "绑定邮箱" }));
    expect(screen.getByRole("dialog", { name: "绑定邮箱" })).toBeVisible();
    fireEvent.change(screen.getByLabelText("邮箱"), {
      target: { value: "guest@example.com" },
    });
    fireEvent.change(screen.getByLabelText("邀请码"), {
      target: { value: "BINN-LOCAL-FIRST" },
    });
    fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));
    expect(await screen.findByRole("button", { name: /秒后可重发/ })).toBeDisabled();
    const codeInput = await screen.findByLabelText("6 位验证码");
    await waitFor(() => expect(codeInput).not.toHaveAttribute("readonly"));
    fireEvent.change(codeInput, {
      target: { value: "135790" },
    });
    fireEvent.click(screen.getByRole("button", { name: "验证并绑定" }));
    expect(await screen.findByText("邀请码无效，请向邀请人确认。")).toBeVisible();
    const inviteInput = screen.getByLabelText("邀请码");
    await waitFor(() => expect(inviteInput).not.toHaveAttribute("readonly"));
    fireEvent.change(inviteInput, { target: { value: "BINN-CORRECT" } });
    fireEvent.click(await screen.findByRole("button", { name: "验证并绑定" }));

    expect(await screen.findByText("guest@example.com")).toBeVisible();
    expect(confirmations).toBe(1);
    expect(screen.queryByText("游客账号")).not.toBeInTheDocument();
  });
});

describe("completion evidence", () => {
  it("shows a completed reading run with the next material action", () => {
    const workspace = {
      ...resumableWorkspace,
      run: {
        ...resumableWorkspace.run,
        lifecycle: "completed",
        stage: "completed",
      },
    } satisfies LearnerWorkspaceView;
    const onContinue = vi.fn();
    render(
      <CompletionPanel
        workspace={workspace}
        isPending={false}
        onContinue={onContinue}
        onHome={vi.fn()}
      />,
    );
    expect(screen.getByRole("heading", { name: "本次阅读已结束" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "阅读下一篇" }));
    expect(onContinue).toHaveBeenCalledOnce();
  });
});
