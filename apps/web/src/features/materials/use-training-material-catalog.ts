"use client";

import { useEffect, useRef, useState } from "react";

import {
  listTrainingMaterialPage,
  type PersonalizedTrainingMaterial,
  type TrainingMaterialPage,
} from "../../shared/api/api";
import { PREPARING_MATERIAL_STATUSES } from "./use-training-material-queue";

interface CatalogView {
  page: number;
  query: string;
  locateId?: string;
}

export function useTrainingMaterialCatalog(recentMaterials: PersonalizedTrainingMaterial[], locateId?: string) {
  const [view, setView] = useState<CatalogView>({ page: 1, query: "", locateId });
  const [revision, setRevision] = useState(0);
  const resolvedPage = useRef<{ view: CatalogView; page: number }>(null);
  const [response, setResponse] = useState<{
    view: CatalogView;
    revision: number;
    result: TrainingMaterialPage | null;
    failed: boolean;
  }>();
  const queueVersion = recentMaterials.map((item) =>
    `${item.material_id}:${item.status}:${item.updated_at}`,
  ).join("|");

  useEffect(() => {
    const controller = new AbortController();
    let timeout: number | undefined;

    async function read() {
      try {
        const resolved = resolvedPage.current;
        const request = resolved?.view === view ? { page: resolved.page, query: view.query } : view;
        const result = await listTrainingMaterialPage(request, controller.signal);
        if (controller.signal.aborted) return;
        resolvedPage.current = { view, page: result.page };
        setResponse({ view, revision, result, failed: false });
        if (result.items.some((item) => PREPARING_MATERIAL_STATUSES.has(item.status))) {
          timeout = window.setTimeout(read, 2000);
        }
      } catch {
        if (controller.signal.aborted) return;
        setResponse((current) => ({
          view,
          revision,
          result: current?.view === view ? current.result : null,
          failed: true,
        }));
      }
    }

    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timeout);
    };
  }, [view, revision, queueVersion]);

  const current = response?.view === view ? response : null;
  return {
    result: current?.result ?? null,
    isLoading: !current || current.revision !== revision,
    failed: current?.failed === true,
    query: view.query,
    search: (query: string) => setView({ page: 1, query: query.trim() }),
    goToPage: (page: number) => setView({ page, query: view.query }),
    locate: (locateId: string) => setView({ page: 1, query: "", locateId }),
    refresh: () => setRevision((value) => value + 1),
  };
}
