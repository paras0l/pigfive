"use client";

import { useEffect, useRef, useState } from "react";

import type { AnnotationAnalysisView, IntensiveDetailKind } from "../../shared/api/contracts";
import { messageFor } from "./active-workspace-shared";
import type { IntensiveFollowUpTarget } from "./intensive-reading";
import { KnowledgeCards, RelevantItems } from "./intensive-reading-widgets";
import styles from "./intensive-reading-feedback.module.css";

export type OpenIntensiveDetail = (
  analysisId: string,
  kind: IntensiveDetailKind,
  signal: AbortSignal,
) => Promise<AnnotationAnalysisView>;

export function IntensiveDetailDisclosure({
  analysis,
  kind,
  mode,
  onOpen,
  onFollowUp,
}: {
  analysis: AnnotationAnalysisView;
  kind: IntensiveDetailKind;
  mode: "eager" | "deferred";
  onOpen: OpenIntensiveDetail;
  onFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  const [result, setResult] = useState<AnnotationAnalysisView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const request = useRef<AbortController | null>(null);
  const summary = useRef<HTMLElement>(null);
  useEffect(() => () => request.current?.abort(), []);

  const ready = mode === "eager" ? analysis : result;
  const isKnowledge = kind === "knowledge_cards";
  const title = isKnowledge ? "知识卡片" : "句法详解";

  async function load() {
    if (request.current || result) return;
    const run = new AbortController();
    request.current = run;
    setError(null);
    setLoading(true);
    try {
      const response = await onOpen(analysis.analysis_id, kind, run.signal);
      if (run.signal.aborted) return;
      if (mode === "deferred" && response.analysis_status === "abstained") {
        setError("这次未能生成可核对的讲解。");
      } else {
        setResult(response);
      }
    } catch (cause) {
      if (mode === "deferred" && !run.signal.aborted) setError(messageFor(cause));
    } finally {
      request.current = null;
      if (!run.signal.aborted) setLoading(false);
    }
  }

  return (
    <details
      className={styles.detailDisclosure}
      onToggle={(event) => {
        if (event.currentTarget.open && !error) void load();
      }}
    >
      <summary ref={summary}>{title}</summary>
      {mode === "deferred" ? (
        <div role="status">
          {loading ? <p>正在生成{title}…</p> : error ? <p>{error}</p> : null}
        </div>
      ) : null}
      {error ? (
        <button type="button" onClick={() => {
          summary.current?.focus();
          void load();
        }}>重试{title}</button>
      ) : null}
      {ready && !ready[kind]?.length ? <p>本句暂无可核对的{title}。</p> : null}
      {ready && isKnowledge ? (
        <KnowledgeCards cards={ready.knowledge_cards ?? []} onFollowUp={onFollowUp} showHeading={false} />
      ) : ready ? (
        <RelevantItems
          title={title}
          items={ready.grammar_points}
          onFollowUp={onFollowUp}
          showHeading={false}
        />
      ) : null}
    </details>
  );
}
