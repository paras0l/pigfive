"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getCurrentLevelHistory, type LevelAssessmentHistoryPage } from "../../shared/api/api";

export function useLevelAssessmentHistory(visible: boolean, refreshSequence: number) {
  const [history, setHistory] = useState<LevelAssessmentHistoryPage | null>(null);
  const [pending, setPending] = useState(true);
  const [failedPage, setFailedPage] = useState<number | null>(null);
  const requestedPage = useRef(1);
  const requestSequence = useRef(0);
  const reading = useRef(false);

  const read = useCallback(async (page: number) => {
    const request = ++requestSequence.current;
    reading.current = true;
    requestedPage.current = page;
    try {
      const result = await getCurrentLevelHistory(page);
      if (request !== requestSequence.current) return;
      setHistory(result);
      setFailedPage(null);
    } catch {
      if (request === requestSequence.current) setFailedPage(page);
    } finally {
      if (request === requestSequence.current) {
        reading.current = false;
        setPending(false);
      }
    }
  }, []);

  const showPage = useCallback((page: number) => {
    if (reading.current) return;
    setPending(true);
    void read(page);
  }, [read]);

  useEffect(() => {
    if (!visible) return;
    let active = true;
    queueMicrotask(() => {
      if (!active) return;
      setPending(true);
      void read(requestedPage.current);
    });
    return () => {
      active = false;
      requestSequence.current += 1;
      reading.current = false;
    };
  }, [read, refreshSequence, visible]);

  return { history, pending, failedPage, showPage };
}
