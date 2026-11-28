"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  generatePersonalizedTrainingMaterial,
  importTrainingArticle,
  LearnerApiError,
  listTrainingMaterials,
  retryPersonalizedTrainingMaterial,
  type ImportedTrainingArticleInput,
  type PersonalizedMaterialGenerationInput,
  type PersonalizedTrainingMaterial,
} from "../../shared/api/api";

type MaterialQueueAction = "generate" | "import" | `retry:${string}`;

export type MaterialQueueFeedback =
  | { status: "submitting" }
  | { status: "queued"; materialId: string }
  | { status: "failed"; message: string };

export interface MaterialQueueActions {
  feedback: Partial<Record<MaterialQueueAction, MaterialQueueFeedback>>;
  generate: (input: PersonalizedMaterialGenerationInput) => void;
  importArticle: (input: ImportedTrainingArticleInput) => Promise<boolean>;
  retry: (material: PersonalizedTrainingMaterial) => void;
}

const MAX_TRACKED_MATERIALS = 30;
export const PREPARING_MATERIAL_STATUSES: ReadonlySet<PersonalizedTrainingMaterial["status"]> =
  new Set(["requested", "generating", "validating", "awaiting_review"]);

export type MaterialQueueLoadState = "loading" | "ready" | "failed";

function reconcileQueue(
  current: PersonalizedTrainingMaterial[],
  fetched: PersonalizedTrainingMaterial[],
): PersonalizedTrainingMaterial[] {
  const incoming = new Map(fetched.map((material) => [material.material_id, material]));
  const existing = current.flatMap((material) => {
    const updated = incoming.get(material.material_id);
    incoming.delete(material.material_id);
    return updated ? [updated] : [];
  });
  return [...incoming.values(), ...existing];
}

export function useTrainingMaterialQueue(learnerId: string) {
  const [materials, setMaterials] = useState<PersonalizedTrainingMaterial[]>([]);
  const [feedback, setFeedback] = useState<MaterialQueueActions["feedback"]>({});
  const [loadState, setLoadState] = useState<MaterialQueueLoadState>("loading");
  const [isRefreshing, setIsRefreshing] = useState(false);
  const refreshing = useRef(false);
  const pending = useRef(new Set<MaterialQueueAction>());
  const trackedIds = useRef(new Set<string>());
  const refreshSequence = useRef(0);

  const readQueue = useCallback(async () => {
    const request = ++refreshSequence.current;
    try {
      const fetched = await listTrainingMaterials([...trackedIds.current]);
      if (request === refreshSequence.current) {
        setMaterials((current) => reconcileQueue(current, fetched));
        setLoadState("ready");
      }
    } catch {
      if (request === refreshSequence.current) setLoadState("failed");
    }
  }, []);

  const refresh = useCallback(async () => {
    if (refreshing.current) return;
    refreshing.current = true;
    setIsRefreshing(true);
    try {
      await readQueue();
    } finally {
      refreshing.current = false;
      setIsRefreshing(false);
    }
  }, [readQueue]);

  useEffect(() => {
    void readQueue();
    return () => {
      refreshSequence.current += 1;
    };
  }, [learnerId, readQueue]);

  const hasPendingMaterial = materials.some((material) => PREPARING_MATERIAL_STATUSES.has(material.status));
  useEffect(() => {
    if (!hasPendingMaterial) return;
    let active = true;
    let timeout: number;
    async function poll() {
      await readQueue();
      if (active) timeout = window.setTimeout(poll, 2000);
    }
    timeout = window.setTimeout(poll, 2000);
    return () => {
      active = false;
      window.clearTimeout(timeout);
    };
  }, [hasPendingMaterial, readQueue]);

  async function submit(
    action: MaterialQueueAction,
    send: () => Promise<PersonalizedTrainingMaterial>,
  ) {
    if (pending.current.has(action)) return false;
    if (
      (action === "generate" || action === "import") &&
      (pending.current.has("generate") || pending.current.has("import"))
    ) {
      return false;
    }
    pending.current.add(action);
    setFeedback((current) => ({ ...current, [action]: { status: "submitting" } }));
    try {
      const material = await send();
      const materialId = material.material_id;
      refreshSequence.current += 1;
      trackedIds.current.delete(materialId);
      trackedIds.current.add(materialId);
      if (trackedIds.current.size > MAX_TRACKED_MATERIALS) {
        const oldest = trackedIds.current.values().next();
        if (!oldest.done) trackedIds.current.delete(oldest.value);
      }
      setMaterials((current) =>
        current.some((item) => item.material_id === materialId)
          ? current.map((item) => (item.material_id === materialId ? material : item))
          : [material, ...current],
      );
      setFeedback((current) => ({ ...current, [action]: { status: "queued", materialId } }));
      if (loadState !== "ready") void readQueue();
      return true;
    } catch (reason) {
      const message =
        action === "import" && reason instanceof LearnerApiError && reason.status === 422
          ? "导入未完成。请填写标题，并用空行将正文分为 3–6 段。"
          : reason instanceof LearnerApiError && reason.code !== "UNKNOWN"
            ? reason.message
            : "暂时无法加入训练队列，请重试。";
      setFeedback((current) => ({ ...current, [action]: { status: "failed", message } }));
      return false;
    } finally {
      pending.current.delete(action);
    }
  }

  const markStarted = useCallback((materialId: string) => {
    refreshSequence.current += 1;
    setMaterials((current) =>
      current.map((item) =>
        item.material_id === materialId
          ? { ...item, status: "in_progress", completed_at: null }
          : item,
      ),
    );
  }, []);

  const actions: MaterialQueueActions = {
    feedback,
    generate: (input) => void submit("generate", () => generatePersonalizedTrainingMaterial(input)),
    importArticle: (input) => submit("import", () => importTrainingArticle(input)),
    retry: (material) =>
      void submit(`retry:${material.material_id}`, () =>
        retryPersonalizedTrainingMaterial(material.material_id),
      ),
  };
  return { materials, actions, loadState, refresh, isRefreshing, markStarted };
}
