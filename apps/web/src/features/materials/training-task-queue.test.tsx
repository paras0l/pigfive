import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { webcrypto } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import type { PersonalizedTrainingMaterial } from "../../shared/api/api";
import { TrainingTaskQueue } from "./training-task-queue";
import { useTrainingMaterialQueue } from "./use-training-material-queue";
import { useTrainingMaterialCatalog } from "./use-training-material-catalog";
import { useArticleImportDraft, useMaterialGenerationDraft } from "./use-material-drafts";

type QueueProps = ComponentProps<typeof TrainingTaskQueue>;
type Catalog = QueueProps["catalog"];

function queuePage(items: PersonalizedTrainingMaterial[]): Catalog["result"] {
  return { items, page: 1, page_size: 10, total_items: items.length, total_pages: items.length ? 1 : 0 };
}

function TrainingQueueHarness({
  visible = true,
  catalog,
  ...props
}: Omit<QueueProps, "importDraft" | "generationDraft" | "catalog"> & { visible?: boolean; catalog?: Partial<Catalog> }) {
  const importDraft = useArticleImportDraft();
  const generationDraft = useMaterialGenerationDraft();
  const view: Catalog = {
    result: queuePage(props.materials),
    isLoading: false,
    failed: false,
    query: "",
    search: vi.fn(),
    goToPage: vi.fn(),
    locate: vi.fn(),
    refresh: vi.fn(),
    ...catalog,
  };
  return visible ? <TrainingTaskQueue {...props} catalog={view} importDraft={importDraft} generationDraft={generationDraft} /> : null;
}

const systemTask = {
  title: "推荐阅读",
  actionLabel: "开始阅读",
  statusLabel: "系统推荐",
};

const material: PersonalizedTrainingMaterial = {
  material_id: "training_material_rejected",
  title: "Keep Going, Keep Growing",
  paragraphs: ["First.", "Second.", "Third."],
  focus_points: [],
  source_context_count: 0,
  source_kind: "imported",
  request_origin: "learner_imported",
  training_eligible: false,
  start_block_reason: "material_not_ready",
  quality_status: "rejected",
  failure_reason: "这份材料未通过质量审核。材料未进入训练。你可以重新准备。",
  status: "rejected",
  started_at: null,
  completed_at: "2026-08-05T08:06:57Z",
  created_at: "2026-08-05T08:02:41Z",
  updated_at: "2026-08-05T08:06:57Z",
};

const baseProps = {
  materials: [],
  syncedContextCount: 0,
  obsidianConnection: "needs-setup" as const,
  onRetryObsidianStatus: vi.fn(),
  systemTask,
  onConfigureObsidian: vi.fn(),
  onOpenSystemTask: vi.fn(),
  onOpenMaterial: vi.fn(),
};

describe("TrainingTaskQueue", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("checks the connection before generating and keeps setup optional to dismiss", () => {
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} };
    const onRetry = vi.fn();
    const { rerender } = render(
      <TrainingQueueHarness {...baseProps} actions={actions} obsidianConnection="checking" />,
    );
    const trigger = screen.getByRole("button", { name: "正在检查 Obsidian 连接…" });
    expect(trigger).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(trigger);
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} obsidianConnection="unavailable" onRetryObsidianStatus={onRetry} />);
    fireEvent.click(screen.getByRole("button", { name: "重试检查 Obsidian 连接" }));
    expect(onRetry).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    rerender(<TrainingQueueHarness {...baseProps} actions={actions} />);
    expect(screen.queryByRole("button", { name: "去配置 Obsidian" })).not.toBeInTheDocument();
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "生成阅读材料" });
    expect(dialog).toHaveAccessibleDescription(/连接 Obsidian 同步插件/);
    fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(actions.generate).not.toHaveBeenCalled();
    expect(baseProps.onConfigureObsidian).not.toHaveBeenCalled();
  });

  it("keeps generation options in the dialog and submits them only on confirmation", () => {
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} };
    const { rerender } = render(
      <TrainingQueueHarness {...baseProps} actions={actions} obsidianConnection="connected" />,
    );
    const trigger = screen.getByRole("button", { name: "由 AI 生成阅读材料" });
    expect(trigger).toHaveAttribute("aria-haspopup", "dialog");
    expect(screen.queryByLabelText("练习目标（可选）")).not.toBeInTheDocument();
    trigger.focus();
    fireEvent.click(trigger);
    const first = within(screen.getByRole("dialog", { name: "生成阅读材料" }));
    expect(first.getByLabelText("练习目标（可选）")).toHaveFocus();
    expect(first.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(actions.generate).not.toHaveBeenCalled();
    fireEvent.click(first.getByRole("button", { name: "开始生成" }));
    expect(actions.generate).toHaveBeenLastCalledWith({ goal: "巩固阅读理解", kinds: [] });
    expect(trigger).toHaveFocus();

    rerender(<TrainingQueueHarness {...baseProps} actions={actions} obsidianConnection="connected" syncedContextCount={2} />);
    fireEvent.click(trigger);
    const draft = within(screen.getByRole("dialog", { name: "生成阅读材料" }));
    fireEvent.change(draft.getByLabelText("练习目标（可选）"), { target: { value: "  练习让步结构  " } });
    fireEvent.click(draft.getByRole("checkbox", { name: "语法" }));
    fireEvent.click(draft.getByRole("button", { name: "取消" }));
    expect(actions.generate).toHaveBeenCalledTimes(1);
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    const reopened = within(screen.getByRole("dialog", { name: "生成阅读材料" }));
    expect(reopened.getByRole("checkbox", { name: "语法" })).toBeChecked();
    expect(reopened.getByLabelText("练习目标（可选）")).toHaveValue("  练习让步结构  ");
    fireEvent.click(reopened.getByRole("button", { name: "开始生成" }));
    expect(actions.generate).toHaveBeenLastCalledWith({ goal: "练习让步结构", kinds: ["grammar"] });
    expect(actions.generate).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("queues pasted article text without an Obsidian connection", async () => {
    const onImport = vi.fn();
    render(
      <TrainingQueueHarness
        {...baseProps}
        actions={{ generate: vi.fn(), importArticle: onImport, retry: vi.fn(), feedback: {} }}
      />,
    );
    fireEvent.click(screen.getByText("导入已有文章"));
    fireEvent.change(screen.getByLabelText("文章标题"), {
      target: { value: "An Imported Reading" },
    });
    fireEvent.change(screen.getByLabelText("文章正文"), {
      target: {
        value: "First paragraph.\n\nSecond paragraph.\n\nThird paragraph.",
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "导入并加入训练队列" }));

    await waitFor(() =>
      expect(onImport).toHaveBeenCalledWith({
        title: "An Imported Reading",
        content: "First paragraph.\n\nSecond paragraph.\n\nThird paragraph.",
        goal: "理解文章并练习原文证据定位",
      }),
    );
  });

  it("previews and submits pasted exercises in their original order", async () => {
    const onImport = vi.fn().mockResolvedValue(true);
    render(
      <TrainingQueueHarness
        {...baseProps}
        actions={{ generate: vi.fn(), importArticle: onImport, retry: vi.fn(), feedback: {} }}
      />,
    );
    fireEvent.click(screen.getByText("导入已有文章"));
    fireEvent.change(screen.getByLabelText("文章标题"), { target: { value: "A Shared Garden" } });
    fireEvent.change(screen.getByLabelText("文章正文"), { target: { value: "First.\n\nSecond.\n\nThird." } });
    const exercises = screen.getByLabelText("习题（可选）");
    fireEvent.change(exercises, {
      target: { value: "Choose [A] or [B].\n２１．Who worked there?\n（Ａ）The local volunteers [B] Tourists in 2023. 22. When? A. In 2024. B. In winter" },
    });
    expect(screen.getByText("已识别 2 道习题。")).toHaveAttribute("role", "status");
    fireEvent.click(screen.getByText("预览排版"));
    expect(screen.getByText("Who worked there?").closest("li")).toHaveAttribute("value", "21");
    expect(screen.getByText("In 2024.")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "导入并加入训练队列" }));
    expect(onImport).toHaveBeenCalledWith(expect.objectContaining({
      exercises: [
        { number: 21, prompt: "Who worked there?", options: [
          { option_id: "A", text: "The local volunteers" }, { option_id: "B", text: "Tourists in 2023." },
        ] },
        { number: 22, prompt: "When?", options: [
          { option_id: "A", text: "In 2024." }, { option_id: "B", text: "In winter" },
        ] },
      ],
    }));
    await waitFor(() => expect(exercises).toHaveValue(""));
  });

  it("keeps an incomplete exercise in the draft and focuses it on submit", () => {
    const onImport = vi.fn();
    render(
      <TrainingQueueHarness
        {...baseProps}
        actions={{ generate: vi.fn(), importArticle: onImport, retry: vi.fn(), feedback: {} }}
      />,
    );
    fireEvent.click(screen.getByText("导入已有文章"));
    fireEvent.change(screen.getByLabelText("文章标题"), { target: { value: "Reading" } });
    fireEvent.change(screen.getByLabelText("文章正文"), { target: { value: "First.\n\nSecond.\n\nThird." } });
    const exercises = screen.getByLabelText("习题（可选）");
    fireEvent.change(exercises, { target: { value: "1. When? A. In winter" } });
    fireEvent.click(screen.getByRole("button", { name: "导入并加入训练队列" }));
    expect(exercises).toHaveFocus();
    expect(exercises).toHaveValue("1. When? A. In winter");
    expect(exercises).toHaveAccessibleDescription(/请检查第 1 题/);
    expect(onImport).not.toHaveBeenCalled();
  });

  it("shows a quality rejection with the same reason on the card and in progress", async () => {
    const onRetryMaterial = vi.fn();
    const reason = "这份材料未通过质量审核。材料未进入训练。你可以重新准备。";
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({
      status: "rejected",
      generation_issue: { code: "quality_review_rejected", message: reason, retry_at: null },
      steps: [{ id: "review", label: "质量复核", state: "rejected", detail: reason }],
    })));
    render(
      <TrainingQueueHarness
        {...baseProps}
        materials={[material]}
        actions={{ generate: vi.fn(), importArticle: vi.fn(), retry: onRetryMaterial, feedback: {} }}
      />,
    );

    expect(screen.getByText(reason)).toBeInTheDocument();
    const trigger = screen.getByRole("button", { name: "查看上次进度" });
    expect(trigger).toHaveAttribute("data-running", "false");
    fireEvent.click(trigger);
    const drawer = within(screen.getByRole("dialog", { name: "材料处理进度" }));
    expect(await drawer.findByRole("button", { name: /质量复核\s*未通过/ })).toBeVisible();
    expect(drawer.getByRole("status")).toHaveTextContent(reason);
    expect(drawer.queryByText("失败步骤")).not.toBeInTheDocument();
    fireEvent.click(drawer.getByRole("button", { name: "关闭进度" }));
    expect(screen.queryByText(/candidate passage|ValueError/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重新处理" }));
    expect(onRetryMaterial).toHaveBeenCalledWith(material);
  });

  it("opens the latest failed step and clears the retry card's queued feedback", async () => {
    const issue = { code: "learner_model_balance_insufficient", message: "你的 AI 模型额度不足。", retry_at: null };
    const failed: PersonalizedTrainingMaterial = {
      ...material,
      material_id: "failed_generation",
      source_kind: "agent_generated",
      request_origin: "learner_generated",
      status: "generation_failed",
      quality_status: "not_evaluated",
      failure_reason: issue.message,
      generation_issue: issue,
    };
    const queued = { ...failed, status: "requested" as const, failure_reason: null, generation_issue: null };
    const actions = {
      generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(),
      feedback: { "retry:failed_generation": { status: "queued" as const, materialId: failed.material_id } },
    };
    const fetchMock = vi.fn().mockResolvedValueOnce(Response.json({
      status: "generation_failed",
      generation_issue: issue,
      steps: [
        { id: "article", label: "生成阅读正文", state: "completed", detail: "正文已准备好。" },
        { id: "question", label: "生成阅读题", state: "failed", detail: issue.message },
      ],
    }));
    vi.stubGlobal("fetch", fetchMock);
    const { rerender } = render(<TrainingQueueHarness {...baseProps} materials={[queued]} actions={actions} />);
    expect(screen.getByText("已重新加入训练队列。")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /查看这份材料/ })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    rerender(<TrainingQueueHarness {...baseProps} materials={[failed]} actions={actions} />);
    expect(screen.queryByText("已重新加入训练队列。")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新生成" })).toHaveAccessibleDescription(issue.message);
    const trigger = screen.getByRole("button", { name: "查看上次进度" });
    expect(trigger).toHaveAttribute("data-running", "false");
    fireEvent.click(trigger);
    const drawer = within(screen.getByRole("dialog", { name: "材料生成进度" }));
    expect(await drawer.findByRole("button", { name: /生成阅读题\s*失败/ })).toBeVisible();
    expect(drawer.getByText("失败步骤")).toHaveTextContent("失败步骤 生成阅读题");
    expect(drawer.getByRole("status")).toHaveTextContent(issue.message);
    expect(drawer.queryByRole("button", { name: "暂停路线动效" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock.mock.lastCall?.[0]).toBe("/api/learner/v1/training-materials/failed_generation/progress");
    fireEvent.click(drawer.getByRole("button", { name: "关闭进度" }));
    expect(trigger).toHaveFocus();
    expect(actions.retry).not.toHaveBeenCalled();
  });

  it("shows repair progress and the states of dependent nodes", async () => {
    const repairing: PersonalizedTrainingMaterial = {
      ...material,
      status: "generating",
      quality_status: "not_evaluated",
      failure_reason: null,
      completed_at: null,
    };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      status: "generating",
      steps: [
        { id: "question", label: "生成阅读题", state: "revising", detail: "正在返修。" },
        { id: "language", label: "准备语法标注", state: "reused", detail: "已沿用原标注。" },
        { id: "review", label: "质量复核", state: "blocked", detail: "等待本轮校验。" },
        { id: "publish", label: "保存训练材料", state: "unknown", detail: "记录待确认。" },
      ],
    })));
    render(<TrainingQueueHarness
      {...baseProps}
      materials={[repairing]}
      actions={{ generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} }}
    />);
    fireEvent.click(screen.getByRole("button", { name: "查看处理进度" }));
    const drawer = within(screen.getByRole("dialog", { name: "材料处理进度" }));
    const current = await drawer.findByRole("button", { name: /生成阅读题\s*返修中/ });
    expect(current).toHaveAttribute("aria-current", "step");
    expect(drawer.getByRole("button", { name: /准备语法标注\s*已沿用/ })).toBeVisible();
    expect(drawer.getByRole("button", { name: /质量复核\s*等待前序/ })).toBeVisible();
    expect(drawer.getByRole("button", { name: /保存训练材料\s*状态待确认/ })).toBeVisible();
    fireEvent.click(drawer.getByRole("button", { name: "暂停路线动效" }));
    expect(drawer.getByRole("button", { name: "恢复路线动效" })).toBeVisible();
    expect(current).toHaveAttribute("aria-current", "step");
  });

  it("shows a scheduled retry and counts selected note contents on a pending card", async () => {
    const issue = {
      code: "provider_timeout",
      message: "AI 模型服务响应超时。后台已安排自动重试。",
      retry_at: "2026-08-05T08:07:27Z",
    };
    const queued: PersonalizedTrainingMaterial = {
      ...material,
      source_context_count: 6,
      source_kind: "agent_generated",
      request_origin: "learner_generated",
      status: "requested",
      quality_status: "not_evaluated",
      failure_reason: null,
      generation_issue: issue,
    };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({
      status: "requested",
      generation_issue: issue,
      steps: [{ id: "article", label: "生成阅读正文", state: "retrying", detail: issue.message }],
    })));
    render(<TrainingQueueHarness
      {...baseProps}
      materials={[queued]}
      actions={{ generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} }}
    />);
    expect(screen.getByText("等待自动重试")).toBeVisible();
    expect(screen.getByText(/选取 6 条笔记内容/)).toBeVisible();
    expect(screen.getByText(issue.message)).toBeVisible();
    expect(screen.queryByRole("button", { name: "重新生成" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "查看生成进度" }));
    const drawer = within(screen.getByRole("dialog", { name: "材料生成进度" }));
    expect(await drawer.findByText(issue.message)).toBeVisible();
    expect(drawer.getByRole("status")).toHaveTextContent("待重试步骤 生成阅读正文");
  });

  it("separates queue failures from an empty queue and retries reading", () => {
    const onRefresh = vi.fn();
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} };
    const { rerender } = render(<TrainingQueueHarness {...baseProps} actions={actions} catalog={{ result: null, isLoading: true }} onRefresh={onRefresh} />);
    expect(screen.getByText("正在读取个性化材料…")).toBeVisible();
    expect(screen.queryByText("队列里还没有个性化材料")).not.toBeInTheDocument();
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} catalog={{ result: null, failed: true }} onRefresh={onRefresh} />);
    const retry = screen.getByRole("button", { name: "重试读取材料" });
    retry.focus();
    fireEvent.click(retry);
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} catalog={{ result: null, failed: true, isLoading: true }} onRefresh={onRefresh} />);
    expect(retry).toHaveFocus();
    expect(retry).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(retry);
    expect(onRefresh).toHaveBeenCalledOnce();
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} onRefresh={onRefresh} />);
    expect(screen.getByRole("button", { name: "刷新材料列表" })).toBe(retry);
    expect(retry).toHaveFocus();
  });

  it("retains the opened article and the new edit while a submitted draft finishes off-page", async () => {
    let finishImport!: (accepted: boolean) => void;
    const imported = new Promise<boolean>((resolve) => { finishImport = resolve; });
    const actions = { generate: vi.fn(), importArticle: vi.fn().mockReturnValue(imported), retry: vi.fn(), feedback: {} };
    const { rerender } = render(<TrainingQueueHarness {...baseProps} actions={actions} />);
    fireEvent.click(screen.getByText("导入已有文章"));
    const title = screen.getByLabelText("文章标题");
    const body = screen.getByLabelText("文章正文");
    fireEvent.change(title, { target: { value: "Old title" } });
    fireEvent.change(body, { target: { value: "First.\n\nSecond.\n\nThird." } });
    fireEvent.click(screen.getByRole("button", { name: "导入并加入训练队列" }));
    fireEvent.change(title, { target: { value: "New title" } });
    await waitFor(() => expect(title).toBeVisible());
    await act(async () => {});
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} visible={false} />);
    await act(async () => finishImport(true));
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} />);
    expect(screen.getByLabelText("文章标题")).toBeVisible();
    expect(screen.getByLabelText("文章标题")).toHaveValue("New title");
    expect(screen.getByLabelText("文章正文")).toHaveValue("First.\n\nSecond.\n\nThird.");
  });

  it("focuses and describes an invalid article before submitting it", () => {
    const onImport = vi.fn();
    render(<TrainingQueueHarness {...baseProps} actions={{ generate: vi.fn(), importArticle: onImport, retry: vi.fn(), feedback: {} }} />);
    fireEvent.click(screen.getByText("导入已有文章"));
    fireEvent.change(screen.getByLabelText("文章标题"), { target: { value: "Reading" } });
    const content = screen.getByLabelText("文章正文");
    fireEvent.change(content, { target: { value: "One paragraph." } });
    fireEvent.click(screen.getByRole("button", { name: "导入并加入训练队列" }));
    expect(content).toHaveFocus();
    expect(content).toHaveAccessibleDescription(/当前识别到 1 段/);
    expect(onImport).not.toHaveBeenCalled();
  });

  it("ignores a file that finishes reading after the learner chose a different one", async () => {
    let finishFirst = () => {};
    const first = new File(["Delayed"], "first.txt");
    const second = new File(["Current"], "second.txt");
    Object.defineProperty(first, "text", {
      value: () => new Promise<string>((resolve) => { finishFirst = () => resolve("Delayed"); }),
    });
    Object.defineProperty(second, "text", { value: () => Promise.resolve("Current") });
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} };
    render(<TrainingQueueHarness {...baseProps} actions={actions} />);
    fireEvent.click(screen.getByText("导入已有文章"));
    const selector = screen.getByLabelText("选择文本文件（可选）");
    fireEvent.change(selector, { target: { files: [first] } });
    fireEvent.change(selector, { target: { files: [second] } });

    await screen.findByText(/已读取 second.txt/);
    await act(async () => finishFirst());
    expect(screen.getByLabelText("文章标题")).toHaveValue("second");
    expect(screen.getByLabelText("文章正文")).toHaveValue("Current");
  });

  it("keeps focus during queue updates and takes the receipt to the exact material ID", () => {
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn() };
    const original = { ...material, material_id: "older_article" };
    const queued: PersonalizedTrainingMaterial = {
      ...material,
      material_id: "new_article",
      source_kind: "agent_generated",
      request_origin: "learner_generated",
      status: "requested",
      quality_status: "not_evaluated",
      failure_reason: null,
    };
    const { rerender } = render(
      <TrainingQueueHarness
        {...baseProps}
        materials={[original]}
        actions={{ ...actions, feedback: { generate: { status: "submitting" } } }}
      />,
    );
    const trigger = screen.getByRole("button", { name: "由 AI 生成阅读材料" });
    trigger.focus();
    expect(trigger).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("正在加入训练队列…")).toHaveAttribute("role", "status");

    const feedback = { generate: { status: "queued" as const, materialId: queued.material_id } };
    rerender(
      <TrainingQueueHarness
        {...baseProps}
        materials={[original, queued]}
        actions={{ ...actions, feedback }}
      />,
    );
    expect(trigger).toHaveFocus();
    const [other, exact] = screen.getAllByRole("article", { name: queued.title });
    if (!other || !exact) throw new Error("Expected two cards with the same title");
    expect(other.querySelector("[data-ai-skeleton]")).toBeNull();
    expect(within(exact).getByRole("button", { name: "查看生成进度" })).toHaveAttribute("data-running", "false");
    const scroll = vi.fn();
    Object.defineProperty(exact, "scrollIntoView", { value: scroll });
    expect(exact).not.toHaveAttribute("data-feedback-highlight");
    expect(screen.getByText("生成请求已加入训练队列。")).toHaveAttribute("role", "status");
    fireEvent.click(screen.getByRole("button", { name: `查看这份材料：${queued.title}` }));
    expect(exact).toHaveFocus();
    expect(exact).toHaveAttribute("data-feedback-highlight", "true");
    expect(other).not.toHaveAttribute("data-feedback-highlight");
    expect(scroll).toHaveBeenCalledOnce();
    expect(baseProps.onOpenMaterial).not.toHaveBeenCalled();

    rerender(
      <TrainingQueueHarness
        {...baseProps}
        materials={[original, { ...queued, status: "generating" }]}
        actions={{ ...actions, feedback }}
      />,
    );
    expect(exact).toHaveFocus();
    expect(within(exact).getByText("正在生成")).toHaveAttribute("aria-live", "polite");
    expect(within(exact).getByRole("button", { name: "查看生成进度" })).toHaveAttribute("data-running", "true");
    expect(within(exact).queryByText("准备耗时")).not.toBeInTheDocument();
    expect(scroll).toHaveBeenCalledOnce();

    rerender(
      <TrainingQueueHarness
        {...baseProps}
        materials={[
          original,
          { ...queued, status: "ready", quality_status: "semantic_reviewed", generation_elapsed_ms: 2350 },
        ]}
        actions={{ ...actions, feedback }}
      />,
    );
    expect(exact.querySelector("[data-ai-skeleton]")).toBeNull();
    expect(within(exact).getByText("准备耗时")).toBeVisible();
    expect(within(exact).getByText(/2\.4\s*秒/)).toHaveAttribute("datetime", "PT2.4S");
  });

  it("browses the full catalog and locates a submitted card outside the search results", async () => {
    const articles = Array.from({ length: 31 }, (_, index): PersonalizedTrainingMaterial => ({
      ...material,
      material_id: `article_${index + 1}`,
      title: index === 30 ? "The Rain Garden" : `Article ${index + 1}`,
      status: "ready",
    }));
    const tracked = articles[30]!;
    const recent = [tracked];
    const fetchMock = vi.fn(async (url: string) => {
      const params = new URL(url, "http://test").searchParams;
      const filtered = articles.filter((article) => article.title.toLowerCase().includes(
        (params.get("q") ?? "").toLowerCase(),
      ));
      const page = params.get("locate_material_id") ? 4 : Number(params.get("page"));
      return Response.json({
        items: filtered.slice((page - 1) * 10, page * 10),
        page,
        page_size: 10,
        total_items: filtered.length,
        total_pages: Math.ceil(filtered.length / 10),
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    function Harness() {
      const catalog = useTrainingMaterialCatalog(recent);
      const actions = {
        generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(),
        feedback: { generate: { status: "queued" as const, materialId: tracked.material_id } },
      };
      return <TrainingQueueHarness {...baseProps} materials={recent} actions={actions} catalog={catalog} />;
    }
    render(<Harness />);

    const pager = await screen.findByRole("navigation", { name: "阅读材料分页" });
    expect(within(pager).getByRole("button", { name: "上一页" })).toBeDisabled();
    expect(screen.getByRole("article", { name: "Article 1" })).toBeVisible();
    fireEvent.click(within(pager).getByRole("button", { name: "下一页" }));
    expect(await screen.findByRole("article", { name: "Article 11" })).toBeVisible();
    expect(screen.queryByRole("article", { name: "Article 1" })).not.toBeInTheDocument();
    const search = screen.getByRole("searchbox", { name: "搜索阅读材料" });
    fireEvent.change(search, { target: { value: "  RAIN GARDEN  " } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByRole("article", { name: tracked.title })).toBeVisible();
    expect(screen.getByText("共 1 篇材料")).toBeVisible();
    expect(fetchMock.mock.lastCall?.[0]).toContain("page=1&q=RAIN+GARDEN");

    fireEvent.change(search, { target: { value: "nonexistent" } });
    fireEvent.click(screen.getByRole("button", { name: "搜索" }));
    expect(await screen.findByText("没有符合搜索条件的材料")).toBeVisible();
    expect(screen.getByRole("button", { name: "开始阅读" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: `查看这份材料：${tracked.title}` }));
    const card = await screen.findByRole("article", { name: tracked.title });
    expect(card).toHaveFocus();
    expect(screen.getByText("第 4 / 4 页")).toBeVisible();
    expect(search).toHaveValue("");
  });

  it("keeps an accepted queue card when an older list response arrives late", async () => {
    let finishInitialList = () => {};
    const initialList = new Promise<Response>((resolve) => {
      finishInitialList = () => resolve(Response.json([]));
    });
    const materialId = "queued_after_initial_request";
    const queued: PersonalizedTrainingMaterial = {
      ...material,
      material_id: materialId,
      status: "requested",
      quality_status: "not_evaluated",
      failure_reason: null,
    };
    const fetchMock = vi.fn((input: string) => {
      if (input.endsWith("/training-materials/imported")) return Promise.resolve(Response.json(queued));
      if (input.endsWith("/training-materials")) return initialList;
      return Promise.resolve(Response.json([{ ...queued, status: "generating" }]));
    });
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useTrainingMaterialQueue("learner"));
    await act(async () => {
      result.current.actions.importArticle({
        title: queued.title,
        content: queued.paragraphs.join("\n\n"),
        goal: "巩固阅读理解",
      });
    });
    expect(result.current.actions.feedback.import).toEqual({ status: "queued", materialId });
    await act(async () => {
      finishInitialList();
    });
    expect(result.current.materials.map((item) => item.material_id)).toEqual([materialId]);
    await act(async () => {
      await result.current.refresh();
    });
    expect(fetchMock.mock.lastCall?.[0]).toContain(`?include_material_id=${materialId}`);
    expect(result.current.materials[0]?.status).toBe("generating");
  });

  it.each([
    ["the response timed out", () => Response.json({}, { status: 503 })],
    ["the success response was incomplete", () => Response.json({}, { status: 202 })],
  ])("replays the same generation after a remount when %s", async (_scenario, ambiguous) => {
    const original: PersonalizedTrainingMaterial = {
      ...material,
      material_id: "queued_after_timeout",
      source_kind: "agent_generated",
      request_origin: "learner_generated",
      status: "requested",
      quality_status: "not_evaluated",
      failure_reason: null,
    };
    const keys: Array<string | null> = [];
    const fetchMock = vi.fn(async (input: string, init: RequestInit) => {
      if (!input.endsWith("/personalized")) return Response.json(keys.length ? [original] : []);
      keys.push(new Headers(init.headers).get("Idempotency-Key"));
      if (keys.length === 1) return ambiguous();
      if (keys.length === 2) return Response.json({}, { status: 429 });
      if (keys.length === 3) return Response.json(original, { status: 202 });
      return Response.json({ ...original, material_id: "a_new_generation" }, { status: 202 });
    });
    sessionStorage.clear();
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("fetch", fetchMock);
    const input = { goal: "Read context clues", kinds: ["reading_skill", "vocabulary"] } as const;
    const before = renderHook(() => useTrainingMaterialQueue("learner_replaying"));
    act(() => before.result.current.actions.generate({ ...input, kinds: [...input.kinds] }));
    await waitFor(() => expect(before.result.current.actions.feedback.generate?.status).toBe("failed"));
    before.unmount();

    const after = renderHook(() => useTrainingMaterialQueue("learner_replaying"));
    act(() => after.result.current.actions.generate({
      goal: "  Read context\tclues ",
      kinds: ["vocabulary", "reading_skill"],
    }));
    await waitFor(() => expect(after.result.current.actions.feedback.generate?.status).toBe("failed"));
    act(() => after.result.current.actions.generate({ ...input, kinds: [...input.kinds] }));
    await waitFor(() => expect(after.result.current.actions.feedback.generate).toEqual({
      status: "queued", materialId: original.material_id,
    }));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).toBe(keys[0]);
    expect(after.result.current.materials.map((item) => item.material_id)).toEqual([original.material_id]);

    act(() => after.result.current.actions.generate({ ...input, kinds: [...input.kinds] }));
    await waitFor(() => expect(after.result.current.actions.feedback.generate).toEqual({
      status: "queued", materialId: "a_new_generation",
    }));
    expect(keys[3]).toBeTruthy();
    expect(keys[3]).not.toBe(keys[0]);
    expect(sessionStorage.length).toBe(0);
  });

  it.each([
    ["the connection was lost", () => Promise.reject(new TypeError("Connection lost"))],
    ["the API proxy timed out", () => Promise.resolve(Response.json(
      { code: "TEMPORARY_UNAVAILABLE", reason: "learner_api_unreachable" }, { status: 503 },
    ))],
  ])("refreshes the queue after submitting when %s", async (_scenario, submit) => {
    const queued = { ...material, status: "requested", failure_reason: null };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json([]))
      .mockImplementationOnce(submit)
      .mockResolvedValueOnce(Response.json([queued]));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() => useTrainingMaterialQueue("learner"));
    await waitFor(() => expect(result.current.loadState).toBe("ready"));
    await act(async () => {
      await result.current.actions.importArticle({ title: queued.title, content: "Text", goal: "read" });
    });
    expect(result.current.actions.feedback.import).toEqual({
      status: "failed",
      message: "暂时无法确认任务是否已提交。请查看材料列表后再试。",
    });
    await waitFor(() => expect(result.current.materials).toEqual([queued]));
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/imported"))).toHaveLength(1);
  });

  it("stops the affected progress button on a 404 and restores it after a successful retry", async () => {
    const running: PersonalizedTrainingMaterial = {
      ...material,
      material_id: "running_article",
      title: "Reading in Progress",
      source_kind: "agent_generated",
      request_origin: "learner_generated",
      status: "generating",
      quality_status: "not_evaluated",
      failure_reason: null,
      completed_at: null,
    };
    const other = { ...running, material_id: "another_article", title: "Another Reading" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ detail: "Not Found" }, { status: 404 }))
      .mockResolvedValueOnce(Response.json({
        status: "generating",
        steps: [{ id: "article", label: "生成阅读正文", state: "running", detail: "正在撰写正文。" }],
      }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <TrainingQueueHarness
        {...baseProps}
        materials={[running, other]}
        actions={{ generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} }}
      />,
    );

    const card = within(screen.getByRole("article", { name: running.title }));
    const otherCard = within(screen.getByRole("article", { name: other.title }));
    const trigger = card.getByRole("button", { name: "查看生成进度" });
    expect(trigger).toHaveAttribute("data-running", "true");
    trigger.focus();
    fireEvent.click(trigger);
    const drawer = within(screen.getByRole("dialog", { name: "材料生成进度" }));
    expect(await drawer.findByText("这份材料的进度已不可用。")).toHaveAttribute("role", "status");
    expect(trigger).toHaveAttribute("data-running", "false");
    fireEvent.click(drawer.getByRole("button", { name: "关闭进度" }));

    expect(card.getByRole("button", { name: "重试查看进度" })).toBe(trigger);
    expect(trigger).toHaveFocus();
    expect(otherCard.getByRole("button", { name: "查看生成进度" })).toHaveAttribute("data-running", "true");

    fireEvent.click(trigger);
    const reopened = within(screen.getByRole("dialog", { name: "材料生成进度" }));
    expect(await reopened.findByRole("button", { name: /生成阅读正文/ })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(trigger).toHaveAttribute("data-running", "true");
    fireEvent.click(reopened.getByRole("button", { name: "关闭进度" }));
    expect(card.getByRole("button", { name: "查看生成进度" })).toBe(trigger);
  });
});
