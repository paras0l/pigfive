"use client";

import { useEffect, useId, useState } from "react";

import { getProgress, getReadingChanges, prepareReading, type Evidence, type Outcome, type Phase, type Progress, type Projection, type ReadingChanges } from "./api";
import "./assessment.css";

const statusLabel: Record<Phase, string> = {
  untested: "待测",
  exposed: "已接触，待测",
  check: "待核实",
  weak: "薄弱",
  independent: "独立通过",
  delayed: "间隔后在新语境通过",
};

const evidenceLabel: Record<Outcome, string> = {
  exposure: "已接触",
  missed: "首次作答有失误",
  supported: "借助提示或再次尝试后答对",
  independent: "首次作答独立通过",
};

const displayDate = new Intl.DateTimeFormat("zh-CN", { month: "long", day: "numeric" });

export function useAssessmentProgress() {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retries = 0;
    const load = async () => {
      try {
        const result = await getProgress(controller.signal);
        if (controller.signal.aborted) return;
        if (!Array.isArray(result?.points)) throw new Error("Invalid assessment progress response");
        setProgress(result);
        setFailed(false);
        if (result.pending && retries++ < 10) timer = setTimeout(load, 1500);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    };
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);
  return { progress, failed, refresh: () => setRevision((value) => value + 1) };
}

function ProjectionState({ name, state }: { name: string; state: Projection }) {
  const date = state.next_review_at ? new Date(state.next_review_at) : null;
  return (
    <div>
      <dt>{name}</dt>
      <dd><strong>{statusLabel[state.phase]}</strong>{date ? <> · {state.review_due ? "待复测" : `${displayDate.format(date)}可复测`}</> : null}</dd>
    </div>
  );
}

function EvidenceTrail({ records }: { records: Evidence[] }) {
  return (
    <ol className="assessment-trail">
      {records.map((item) => (
        <li key={item.id}>
          <strong>{item.title ?? (item.scene === "reading" ? "整篇阅读" : "复习短测")}</strong>
          <span>{displayDate.format(new Date(item.observed_at))} · {evidenceLabel[item.outcome]}</span>
          {item.response ? <span>首答 · {item.response}</span> : null}
          {item.error ? <span>{item.error}</span> : null}
          {item.quote ? <q lang={item.scene === "reading" ? "en" : undefined}>{item.quote}</q> : null}
          {item.explanation ? <span>{item.explanation}</span> : null}
        </li>
      ))}
    </ol>
  );
}

type StartReading = (material: { material_id: string }) => void;

export function PilotReadingButton({ next, onStart }: {
  next: NonNullable<Progress["next_reading"]>;
  onStart: StartReading;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  async function open() {
    setPending(true);
    setError(false);
    try {
      onStart(await prepareReading(next.key));
    } catch {
      setError(true);
    } finally {
      setPending(false);
    }
  }
  return (
    <div className="assessment-start">
      <button type="button" className="primary-button" disabled={pending} onClick={open}>
        {pending ? "正在准备文章…" : `阅读 ${next.title}`}
      </button>
      {error ? <p role="alert">文章暂时无法打开。请刷新后重试。</p> : null}
    </div>
  );
}

export function AssessmentProgress({ onStart, onReview }: { onStart: StartReading; onReview: () => void }) {
  const heading = useId();
  const { progress, failed, refresh } = useAssessmentProgress();
  if (!failed && (!progress || !progress.points.length)) return null;
  return (
    <section className="assessment-panel" aria-labelledby={heading}>
      <header className="assessment-heading">
        <h2 id={heading}>知识点进度</h2>
        {progress ? <p>篇章逻辑 · 已测 {progress.coverage}/{progress.total} 项</p> : null}
      </header>
      {failed ? <p role="alert">暂时无法读取知识点进度。 <button type="button" className="quiet-button" onClick={refresh}>重试</button></p> : null}
      {progress?.pending ? <p role="status">作答已保存，知识进度更新中。 <button type="button" className="quiet-button" onClick={refresh}>刷新</button></p> : null}
      <div className="assessment-points">
        {progress?.points.map((point) => (
          <article key={point.id} className="assessment-point">
            <h3>{point.title}</h3>
            <p>{point.can_do}</p>
            <dl>
              <ProjectionState name="整篇阅读" state={point.reading} />
              <ProjectionState name="复习短测" state={point.quiz} />
            </dl>
            {point.recent_evidence.length ? (
              <details>
                <summary>查看作答与进展</summary>
                <EvidenceTrail records={point.recent_evidence} />
              </details>
            ) : null}
          </article>
        ))}
      </div>
      {progress?.enabled ? <div className="assessment-actions">
        {progress.next_reading ? <PilotReadingButton next={progress.next_reading} onStart={onStart} /> : null}
        <button type="button" className="quiet-button" onClick={onReview}>做复习短测</button>
      </div> : null}
    </section>
  );
}

export function AssessmentReadingChanges({ runId, onReview }: { runId: string; onReview: () => void }) {
  const heading = useId();
  const [result, setResult] = useState<ReadingChanges | null>(null);
  const [revision, setRevision] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retries = 0;
    const load = async () => {
      try {
        const changes = await getReadingChanges(runId, controller.signal);
        if (controller.signal.aborted) return;
        setFailed(false);
        setResult(changes);
        if (changes.status === "pending" && retries++ < 10) timer = setTimeout(load, 1500);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    };
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [runId, revision]);
  if (!result || result.status === "none") return null;
  return (
    <section className="assessment-panel" aria-labelledby={heading}>
      <h2 id={heading}>本篇知识进展</h2>
      {result.status === "pending" ? <p role="status">
        {failed ? "暂时无法读取本次进展。" : "作答已保存，知识进度更新中。"}
        <button type="button" className="quiet-button" onClick={() => setRevision((value) => value + 1)}>刷新</button>
      </p> : <ul className="assessment-trail">
        {result.changes.map((item) => (
          <li key={item.id}>
            <strong>{item.point_title} · {item.first_independent ? "首次在篇章中独立通过" : statusLabel[item.after]}</strong>
            <span>{evidenceLabel[item.outcome]}{item.error ? ` · ${item.error}` : ""}</span>
            {item.quote ? <q lang="en">{item.quote}</q> : null}
          </li>
        ))}
      </ul>}
      <button type="button" className="quiet-button" onClick={onReview}>用短测核实知识点</button>
    </section>
  );
}
