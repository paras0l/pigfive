"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  generatePersonalizedTrainingMaterial,
  importTrainingArticle,
  LearnerApiError,
  listTrainingMaterials,
  retryPersonalizedTrainingMaterial,
  sha256Text,
  type ImportedTrainingArticleInput,
  type PersonalizedMaterialGenerationInput,
  type PersonalizedTrainingMaterial,
} from "../../shared/api/api";
import { idempotencyKey } from "../../shared/api/api-client";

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
  const unconfirmedGenerations = useRef(new Map<string, string>());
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
    clearIdempotencyKey?: () => void,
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
      clearIdempotencyKey?.();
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
      const error = reason instanceof LearnerApiError ? reason : null;
      const staleRetry = action.startsWith("retry:") && (
        error?.detail === "training_material_retry_not_allowed" ||
        error?.detail === "training_material_not_found"
      );
      const unconfirmed = !error || error.status >= 500 || error.status === 408;
      if (error?.detail === "idempotency_key_reused_with_different_material_request") {
        clearIdempotencyKey?.();
      }
      let message = "提交失败。现有信息无法确认具体原因。";
      if (unconfirmed) message = "暂时无法确认任务是否已提交。请查看材料列表后再试。";
      else if (staleRetry) message = "这份材料的状态已变更。请查看材料列表里的最新状态。";
      else if (error.code !== "UNKNOWN") message = error.message;
      else if (action === "import" && error.status === 422) {
        message = "导入未完成。请检查标题、正文、习题和练习目标是否符合输入要求。";
      }
      setFeedback((current) => ({ ...current, [action]: { status: "failed", message } }));
      if (staleRetry || unconfirmed) void readQueue();
      return false;
    } finally {
      pending.current.delete(action);
    }
  }

  function generate(input: PersonalizedMaterialGenerationInput) {
    const fingerprint = JSON.stringify([
      learnerId,
      input.goal.trim().replace(/\s+/g, " ") || "练习英语阅读与语法",
      [...new Set(input.kinds)].sort(),
    ]);
    let storageKey: string | undefined;
    let key: string | undefined;
    void submit(
      "generate",
      async () => {
        try {
          storageKey = `pigfive:pending-material:${await sha256Text(fingerprint)}`;
          key = sessionStorage.getItem(storageKey) ?? undefined;
        } catch {
          // The in-memory key also supports environments without browser storage or Web Crypto.
        }
        key ??= unconfirmedGenerations.current.get(fingerprint) ??
          idempotencyKey("generate_personalized_material");
        unconfirmedGenerations.current.set(fingerprint, key);
        try {
          if (storageKey) sessionStorage.setItem(storageKey, key);
        } catch {
          // The request can still be replayed from this mounted queue.
        }
        return generatePersonalizedTrainingMaterial(input, key);
      },
      () => {
        unconfirmedGenerations.current.delete(fingerprint);
        try {
          if (storageKey && sessionStorage.getItem(storageKey) === key) {
            sessionStorage.removeItem(storageKey);
          }
        } catch {
          // Storage is optional.
        }
      },
    );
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
    generate,
    importArticle: (input) => submit("import", () => importTrainingArticle(input)),
    retry: (material) =>
      void submit(`retry:${material.material_id}`, () =>
        retryPersonalizedTrainingMaterial(material.material_id),
      ),
  };
  return { materials, actions, loadState, refresh, isRefreshing, markStarted };
}
