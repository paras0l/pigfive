"use client";

import { useId, useState, type FormEvent } from "react";

import { createClientToken } from "../../shared/ui/client-id";
import { startQuiz, submitQuiz, type Option, type Point, type Quiz } from "./api";
import { PilotReadingButton, useAssessmentProgress } from "./progress";

const offers: Record<Point["short_offer"], string> = {
  weak: "核实薄弱点", check: "换题核实", due: "待复测", untested: "首次测量", practice: "练一题",
};
const order: Point["short_offer"][] = ["weak", "check", "due", "untested", "practice"];

export function AssessmentReview({ onStart, onProgress }: {
  onStart: (material: { material_id: string }) => void;
  onProgress: () => void;
}) {
  const heading = useId();
  const { progress, failed, refresh } = useAssessmentProgress();
  const [selected, setSelected] = useState<string[]>([]);
  const [requestId, setRequestId] = useState<string | null>(null);
  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [answers, setAnswers] = useState<Record<string, Option>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const available = (progress?.points ?? []).filter((point) => point.can_review)
    .sort((a, b) => order.indexOf(a.short_offer) - order.indexOf(b.short_offer));

  function toggle(pointId: string) {
    setSelected((current) => current.includes(pointId) ? current.filter((id) => id !== pointId) : [...current, pointId]);
    setRequestId(null);
    setError(null);
  }

  async function begin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected.length) {
      setError("请选一或两个知识点。");
      return;
    }
    setBusy(true);
    setError(null);
    const key = requestId ?? createClientToken();
    setRequestId(key);
    try {
      setQuiz(await startQuiz(selected, key));
    } catch {
      setError("暂时无法打开这组短测。请重试或重新选择知识点。");
    } finally {
      setBusy(false);
    }
  }

  async function grade(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!quiz) return;
    setBusy(true);
    setError(null);
    try {
      setQuiz(await submitQuiz(quiz.id, answers));
      refresh();
    } catch {
      setError("暂时无法提交。选项已保留，可重试或重新选题。");
    } finally {
      setBusy(false);
    }
  }

  function chooseAgain() {
    setQuiz(null);
    setSelected([]);
    setRequestId(null);
    setAnswers({});
    setError(null);
    refresh();
  }

  return (
    <section className="assessment-panel" aria-labelledby={heading}>
      <h2 id={heading}>知识点短测</h2>
      {!progress && !failed ? <p role="status">正在读取可复习的知识点…</p> : null}
      {failed ? <p role="alert">暂时无法读取试点进度。 <button type="button" className="quiet-button" onClick={refresh}>重试</button></p> : null}
      {progress && !available.length && !quiz ? <p role="status">
        {progress.enabled ? "当前没有可用的短测题目。" : "试点当前已暂停。"}
      </p> : null}
      {error ? <p role="alert">{error}</p> : null}
      {!quiz && available.length ? <form onSubmit={begin}>
        <fieldset disabled={busy}>
          <legend>选一或两个知识点</legend>
          {available.map((point) => <label key={point.id} className="assessment-option">
            <input type="checkbox" checked={selected.includes(point.id)}
              disabled={selected.length === 2 && !selected.includes(point.id)} onChange={() => toggle(point.id)} />
            <span>{point.title} · {offers[point.short_offer]}</span>
          </label>)}
        </fieldset>
        <button type="submit" className="primary-button" disabled={busy}>{busy ? "正在选题…" : "开始短测"}</button>
      </form> : null}
      {quiz && !quiz.completed ? <form onSubmit={grade}>
        {quiz.questions.map((question) => <fieldset key={question.id} disabled={busy}>
          <legend>{question.title} · {question.prompt}</legend>
          {(["A", "B"] as const).map((option) => <label key={option} className="assessment-option">
            <input required type="radio" name={question.id} value={option} checked={answers[question.id] === option}
              onChange={() => setAnswers((current) => ({ ...current, [question.id]: option }))} />
            <span>{question.options[option]}</span>
          </label>)}
        </fieldset>)}
        <div className="assessment-actions">
          <button type="submit" className="primary-button" disabled={busy}>{busy ? "正在评分…" : "提交并核对"}</button>
          <button type="button" className="quiet-button" onClick={chooseAgain} disabled={busy}>重新选题</button>
        </div>
      </form> : null}
      {quiz?.completed ? <div aria-live="polite">
        <ul className="assessment-trail">
          {quiz.questions.map((question) => {
            const point = progress?.points.find((item) => item.id === question.point_id);
            const assisted = point?.recent_evidence.find((item) => item.scene === "reading" && item.outcome === "supported");
            return <li key={question.id}>
              <strong>{question.title} · {question.feedback?.correct ? "独立答对" : "待核实"}</strong>
              {question.feedback ? <span>{question.options[question.feedback.answer]} · {question.feedback.explanation}</span> : null}
              {assisted && question.feedback?.correct ? <span>上一条阅读证据来自《{assisted.title}》，当时答题用过辅助。此次在短句中独立答对。</span> : null}
            </li>;
          })}
        </ul>
        <div className="assessment-actions">
          {progress?.next_reading ? <PilotReadingButton next={progress.next_reading} onStart={onStart} /> : null}
          <button type="button" className="quiet-button" onClick={onProgress}>查看知识点进度</button>
          <button type="button" className="quiet-button" onClick={chooseAgain}>再选知识点</button>
        </div>
      </div> : null}
      {!quiz ? <button type="button" className="quiet-button" onClick={onProgress}>返回知识点进度</button> : null}
    </section>
  );
}
