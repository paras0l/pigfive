"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getLearnerPreferences, putLearnerPreferences } from "../../shared/api/api";
import type { ThemeCollectorMode } from "../../shared/theme/contracts";
import { getThemeDefinition } from "../../shared/theme/registry";
import {
  clearLegacyLearnerPreferences,
  loadLearnerPreferences,
  type LearnerPreferences,
} from "./experience-storage";

export type PreferencesLoadState = "loading" | "ready" | "error";

export function useAccountPreferences(
  learnerId: string,
  onWriteError: (reason: unknown) => void,
) {
  const [saved, setSaved] = useState(() => loadLearnerPreferences(learnerId));
  const [loadState, setLoadState] = useState<PreferencesLoadState>("loading");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [navigationOverride, setNavigationOverride] = useState<boolean | null>(null);
  const [collectorModeOverride, setCollectorModeOverride] = useState<ThemeCollectorMode | null>(null);
  const savedRef = useRef<LearnerPreferences | null>(null);
  const mounted = useRef(false);
  const writeQueue = useRef<Promise<void>>(Promise.resolve());
  const navigationRequest = useRef(0);
  const collectorRequest = useRef(0);

  const acceptSaved = useCallback((preferences: LearnerPreferences) => {
    savedRef.current = preferences;
    setSaved(preferences);
    clearLegacyLearnerPreferences(learnerId);
  }, [learnerId]);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const record = await getLearnerPreferences();
        if (!active) return;
        const serverPreferences = record.persisted
          ? record
          : await putLearnerPreferences(loadLearnerPreferences(learnerId));
        if (!active) return;
        acceptSaved(serverPreferences.preferences);
        setNavigationOverride(null);
        setLoadState("ready");
      } catch {
        if (active) setLoadState("error");
      }
    };
    void load();
    return () => { active = false; };
  }, [acceptSaved, learnerId, loadAttempt]);

  const reload = () => {
    setLoadState("loading");
    setLoadAttempt((attempt) => attempt + 1);
  };

  const save = useCallback((changes: Partial<LearnerPreferences>) => {
    const write = writeQueue.current.then(async () => {
      if (!mounted.current) return;
      const base = savedRef.current;
      if (!base) throw new Error("Account preferences are unavailable");
      const record = await putLearnerPreferences({ ...base, ...changes });
      if (mounted.current) acceptSaved(record.preferences);
    });
    writeQueue.current = write.catch(() => undefined);
    return write;
  }, [acceptSaved]);

  const navCollapsed = navigationOverride ?? saved.navigationCollapsed;
  const toggleNavigation = () => {
    const next = !navCollapsed;
    setNavigationOverride(next);
    if (loadState !== "ready") return;
    const request = ++navigationRequest.current;
    void save({ navigationCollapsed: next })
      .catch(onWriteError)
      .finally(() => {
        if (request === navigationRequest.current) setNavigationOverride(null);
      });
  };

  const changeCollectorMode = (collectorMode: ThemeCollectorMode) => {
    if (loadState !== "ready" || !getThemeDefinition(saved.skin).capabilities.includes("day-night-modes")) return;
    if (collectorMode === (collectorModeOverride ?? saved.collectorMode)) return;
    setCollectorModeOverride(collectorMode);
    const request = ++collectorRequest.current;
    void save({ collectorMode })
      .catch(onWriteError)
      .finally(() => {
        if (request === collectorRequest.current) setCollectorModeOverride(null);
      });
  };

  return {
    saved,
    active: collectorModeOverride === null ? saved : { ...saved, collectorMode: collectorModeOverride },
    loadState,
    reload,
    save,
    navCollapsed,
    toggleNavigation,
    changeCollectorMode,
  };
}
