import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, expect, it, vi } from "vitest";

import type { LearningAsset } from "./learning-assets-storage";
import { LearningAssetsPanel } from "./learning-assets-panel";
import { useLearningAssetDraft } from "./use-material-drafts";
import { useAssetStarActions } from "./use-asset-star-actions";

type PanelProps = ComponentProps<typeof LearningAssetsPanel>;

function AssetsHarness({ visible = true, onImportVocabulary = vi.fn(), ...props }: Omit<PanelProps, "assetDraft" | "starActions" | "onImportVocabulary"> & {
  visible?: boolean;
  onImportVocabulary?: PanelProps["onImportVocabulary"];
}) {
  const assetDraft = useLearningAssetDraft();
  const starActions = useAssetStarActions(vi.fn());
  return visible ? <LearningAssetsPanel {...props} onImportVocabulary={onImportVocabulary} assetDraft={assetDraft} starActions={starActions} /> : null;
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

it("invalidates the locally selected Vault when the plugin heartbeat is stale", () => {
  localStorage.setItem("pigfive:obsidian-vault-name", "Deleted Vault");

  render(
    <AssetsHarness
      state={{ schemaVersion: 2, items: [] }}
      onAdd={vi.fn()}
      onOpen={vi.fn()}
      vaultStatus={null}
      onRefreshVaultStatus={vi.fn()}
      onRefreshAssets={vi.fn()}
      pluginSyncStatus={{
        paired: true,
        connection_state: "stale",
        synced_context_count: 4,
        last_synced_at: "2026-08-05T10:00:00Z",
      }}
    />,
  );

  expect(screen.getByText("连接已失效")).toBeVisible();
  expect(screen.getByText("重新选择")).toBeVisible();
  expect(screen.queryByText("Deleted Vault")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /当前 Vault/ }));
  expect(screen.getByText("尚未选择 Vault")).toBeVisible();
  expect(screen.getByLabelText("Vault 名称")).toHaveValue("");
});

it("shows isolated raw and denoised copies side by side", async () => {
  const asset: LearningAsset = {
    assetId: "asset_compare_1",
    kind: "reading_skill",
    title: "主句承载作者判断",
    tags: [],
    sourceType: "annotation",
    sourceTitle: "A passage",
    sourceTaskId: "task_1",
    evidenceStatus: "pending_validation",
    evidenceCount: 0,
    lastVerifiedAt: null,
    nextReviewAt: "2026-07-29T00:00:00Z",
    starred: false,
    syncStatus: "pending_export",
    syncErrorCode: null,
    documentUri: null,
    documentUpdatedAt: null,
    createdAt: "2026-07-29T00:00:00Z",
    updatedAt: "2026-07-29T00:00:00Z",
    version: 1,
  };
  const fetchMock = vi.fn().mockResolvedValue(
    Response.json({
      asset_id: asset.assetId,
      status: "ready",
      raw_content: "原始内容\n训练中主动记录的思考笔记。",
      denoised_content: "原始内容",
      decision: "KEEP",
      reason_codes: ["empty_or_ui_boilerplate_removed"],
      retained_segment_ids: ["learner"],
      removed_segment_ids: ["ui-note"],
      before_character_count: 20,
      after_character_count: 4,
      reduction_ratio: 0.8,
      projected_at: "2026-07-29T00:01:00Z",
    }),
  );
  vi.stubGlobal("fetch", fetchMock);

  render(
    <AssetsHarness
      state={{ schemaVersion: 2, items: [asset] }}
      onAdd={vi.fn()}
      onOpen={vi.fn()}
      vaultStatus={null}
      onRefreshVaultStatus={vi.fn()}
      onRefreshAssets={vi.fn()}
      pluginSyncStatus={null}
    />,
  );

  const trigger = screen.getByRole("button", { name: "查看内容对照" });
  trigger.focus();
  fireEvent.click(trigger);

  const dialog = await screen.findByRole("dialog", {
    name: "主句承载作者判断",
  });
  expect(await within(dialog).findByText("整理前的学习记录")).toBeInTheDocument();
  expect(within(dialog).getByText("整理后的笔记摘要")).toBeInTheDocument();
  expect(within(dialog).getByText(/移除 1 段/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/ui-note/)).not.toBeInTheDocument();
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/learner/v1/assets/asset_compare_1/denoise-comparison",
      expect.any(Object),
    ),
  );
  fireEvent(dialog, new Event("cancel", { cancelable: true }));
  expect(dialog).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
});

it("retains the add draft and comma-separated tags after a failed save", async () => {
  const onAdd = vi.fn().mockRejectedValue(new Error("Network error"));
  const props = {
    state: { schemaVersion: 2 as const, items: [] },
    onAdd,
    onOpen: vi.fn(),
    vaultStatus: null,
    onRefreshVaultStatus: vi.fn(),
    onRefreshAssets: vi.fn(),
    pluginSyncStatus: null,
  };
  const { rerender } = render(<AssetsHarness {...props} />);

  fireEvent.click(screen.getByRole("button", { name: "新增资产" }));
  expect(screen.getByRole("dialog", { name: "新增学习资产" })).toBeVisible();
  const title = screen.getByLabelText("标题");
  const tags = screen.getByLabelText("索引标签");
  expect(title).toHaveFocus();
  fireEvent.change(title, { target: { value: "转折后的判断" } });
  fireEvent.change(tags, { target: { value: "证据," } });
  expect(tags).toHaveValue("证据,");
  fireEvent.change(tags, { target: { value: "证据, 段落" } });
  fireEvent.click(screen.getByRole("button", { name: "创建索引" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("已保留你填写的内容");
  expect(title).toHaveValue("转折后的判断");
  expect(tags).toHaveValue("证据, 段落");
  expect(onAdd).toHaveBeenCalledWith(expect.objectContaining({ tags: ["证据", "段落"] }));

  rerender(<AssetsHarness {...props} visible={false} />);
  rerender(<AssetsHarness {...props} />);
  expect(screen.getByRole("form", { name: "新增学习资产" })).toBeVisible();
  expect(screen.getByLabelText("标题")).toHaveValue("转折后的判断");
  expect(screen.getByLabelText("索引标签")).toHaveValue("证据, 段落");
});

it("searches assets across pages and resets pagination when filters change", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json([])));
  const items = Array.from({ length: 24 }, (_, index): LearningAsset => ({
    assetId: `asset_${index + 1}`,
    title: `学习笔记 ${index + 1}`,
    sourceType: "manual",
    sourceTitle: index === 23 ? "Rain Garden" : null,
    sourceTaskId: null,
    kind: index >= 12 ? "grammar" : "vocabulary",
    tags: index === 23 ? ["topic/环保"] : [],
    evidenceStatus: "pending_validation",
    evidenceCount: 0,
    lastVerifiedAt: null,
    nextReviewAt: null,
    starred: false,
    syncStatus: "pending_export",
    syncErrorCode: null,
    documentUri: null,
    documentUpdatedAt: null,
    createdAt: "2026-11-30T00:00:00Z",
    updatedAt: "2026-11-30T00:00:00Z",
    version: 1,
  }));
  render(<AssetsHarness state={{ schemaVersion: 2, items }} onAdd={vi.fn()} onOpen={vi.fn()}
    vaultStatus={null} onRefreshVaultStatus={vi.fn()} onRefreshAssets={vi.fn()} pluginSyncStatus={null} />);

  const pager = within(screen.getByRole("navigation", { name: "学习资产分页" }));
  expect(screen.getByText("24 条资产")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "学习笔记 11" })).not.toBeInTheDocument();
  fireEvent.click(pager.getByRole("button", { name: "下一页" }));
  expect(screen.getByRole("heading", { name: "学习笔记 11" })).toBeVisible();
  expect(screen.getByText("第 2 / 3 页")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /语法/ }));
  expect(screen.getByText("第 1 / 2 页")).toBeVisible();
  expect(screen.getByRole("heading", { name: "学习笔记 13" })).toBeVisible();
  const search = screen.getByRole("searchbox", { name: "搜索学习资产" });
  fireEvent.change(search, { target: { value: "#topic/环保" } });
  expect(await screen.findByRole("heading", { name: "学习笔记 24" })).toBeVisible();
  expect(screen.getByText("1 条资产")).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "学习资产分页" })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "not here" } });
  fireEvent.click(await screen.findByRole("button", { name: "清除筛选" }));
  expect(screen.getByRole("heading", { name: "学习笔记 1" })).toBeVisible();
});

it("coalesces a pending star action and refreshes a conflicting version before retry", async () => {
  type ToggleAsset = Parameters<ReturnType<typeof useAssetStarActions>["toggle"]>[0];
  const asset = { assetId: "asset1", starred: false, version: 1 } as ToggleAsset;
  const refreshed = { asset_id: "asset1", starred: false, version: 2 };
  let returnConflict = () => {};
  const firstSave = new Promise<Response>((resolve) => {
    returnConflict = () => resolve(Response.json({ detail: "asset_version_conflict" }, { status: 409 }));
  });
  const fetchMock = vi.fn<(url: string, options?: RequestInit) => Promise<Response>>()
    .mockReturnValueOnce(firstSave)
    .mockResolvedValueOnce(Response.json([refreshed]))
    .mockResolvedValueOnce(Response.json({ ...refreshed, starred: true, version: 3 }));
  vi.stubGlobal("fetch", fetchMock);
  const update = vi.fn();
  const { result } = renderHook(() => useAssetStarActions(update));
  let first!: Promise<void>;
  act(() => {
    first = result.current.toggle(asset);
    void result.current.toggle(asset);
  });
  expect(fetchMock).toHaveBeenCalledOnce();
  expect(result.current.status.asset1?.pending).toBe(true);
  await act(async () => { returnConflict(); await first; });
  expect(fetchMock.mock.calls[1]?.[0]).toBe("/api/learner/v1/assets");
  expect(result.current.status.asset1?.notice).toContain("已读取最新状态");
  expect(update).toHaveBeenCalledWith(expect.objectContaining({ version: 2, starred: false }));

  await act(async () => result.current.toggle({ ...asset, version: 2 }));
  expect(JSON.parse(String(fetchMock.mock.calls[2]?.[1]?.body))).toEqual({ starred: true, expected_version: 2 });
  expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ version: 3, starred: true }));
});
