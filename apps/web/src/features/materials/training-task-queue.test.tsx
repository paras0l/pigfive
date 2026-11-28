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
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import type { PersonalizedTrainingMaterial } from "../../shared/api/api";
import { TrainingTaskQueue } from "./training-task-queue";
import { useTrainingMaterialQueue } from "./use-training-material-queue";
import { useArticleImportDraft, useMaterialGenerationDraft } from "./use-material-drafts";

function TrainingQueueHarness({ visible = true, ...props }: Omit<ComponentProps<typeof TrainingTaskQueue>, "importDraft" | "generationDraft"> & { visible?: boolean }) {
  const importDraft = useArticleImportDraft();
  const generationDraft = useMaterialGenerationDraft();
  return visible ? <TrainingTaskQueue {...props} importDraft={importDraft} generationDraft={generationDraft} /> : null;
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

  it("shows a learner-requested failure with safe copy and a retry action", () => {
    const onRetryMaterial = vi.fn();
    render(
      <TrainingQueueHarness
        {...baseProps}
        materials={[material]}
        actions={{ generate: vi.fn(), importArticle: vi.fn(), retry: onRetryMaterial, feedback: {} }}
      />,
    );

    expect(
      screen.getByText("这份材料未通过质量审核。材料未进入训练。你可以重新准备。"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/candidate passage|ValueError/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重新处理" }));
    expect(onRetryMaterial).toHaveBeenCalledWith(material);
  });

  it("separates queue failures from an empty queue and retries reading", () => {
    const onRefresh = vi.fn();
    const actions = { generate: vi.fn(), importArticle: vi.fn(), retry: vi.fn(), feedback: {} };
    const { rerender } = render(<TrainingQueueHarness {...baseProps} actions={actions} loadState="loading" onRefresh={onRefresh} />);
    expect(screen.getByText("正在读取个性化材料…")).toBeVisible();
    expect(screen.queryByText("队列里还没有个性化材料")).not.toBeInTheDocument();
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} loadState="failed" onRefresh={onRefresh} />);
    const retry = screen.getByRole("button", { name: "重试读取材料" });
    retry.focus();
    fireEvent.click(retry);
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} loadState="failed" isRefreshing onRefresh={onRefresh} />);
    expect(retry).toHaveFocus();
    expect(retry).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(retry);
    expect(onRefresh).toHaveBeenCalledOnce();
    rerender(<TrainingQueueHarness {...baseProps} actions={actions} loadState="ready" onRefresh={onRefresh} />);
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
    expect(exact.querySelector("[data-ai-skeleton]")).toHaveAttribute("aria-hidden", "true");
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
    expect(exact.querySelector("[data-ai-skeleton]")).toBeInTheDocument();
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
});
