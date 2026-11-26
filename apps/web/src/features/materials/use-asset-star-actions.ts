"use client";

import { useRef, useState } from "react";
import { LearnerApiError, listLearningAssets, starLearningAsset } from "../../shared/api/api";
import type { LearningAsset } from "./learning-assets-storage";

type AssetStarStatus = { pending: boolean; notice: string };

export function useAssetStarActions(onUpdate: (asset: LearningAsset) => void) {
  const [status, setStatus] = useState<Record<string, AssetStarStatus>>({});
  const pending = useRef(new Set<string>());
  const needsRefresh = useRef(new Set<string>());

  const toggle = async (asset: LearningAsset) => {
    const id = asset.assetId;
    if (pending.current.has(id)) return;
    pending.current.add(id);
    const wanted = !asset.starred;
    const success = wanted ? "已标记为重点。" : "已取消重点。";
    const latestAsset = async () => {
      const latest = (await listLearningAssets()).items.find((item) => item.assetId === id);
      if (!latest) throw new Error("Missing asset");
      onUpdate(latest);
      needsRefresh.current.delete(id);
      return latest;
    };
    setStatus((current) => ({ ...current, [id]: { pending: true, notice: "" } }));

    let notice: string;
    try {
      const current = needsRefresh.current.has(id) ? await latestAsset() : asset;
      if (current.starred !== wanted) onUpdate(await starLearningAsset(id, wanted, current.version));
      notice = success;
    } catch (reason) {
      if (reason instanceof LearnerApiError && reason.status === 409) {
        needsRefresh.current.add(id);
        try {
          const latest = await latestAsset();
          notice = latest.starred === wanted ? success : "已读取最新状态，请再次操作。";
        } catch {
          notice = "暂时无法读取最新状态，请重试。";
        }
      } else {
        notice = "暂时无法更新重点标记，请重试。";
      }
    } finally {
      pending.current.delete(id);
    }

    setStatus((current) => ({ ...current, [id]: { pending: false, notice } }));
  };

  return { status, toggle };
}
