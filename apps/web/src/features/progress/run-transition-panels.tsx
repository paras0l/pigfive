"use client";

import { useRef, useState, useTransition } from "react";

import {
  LearnerApiError,
  completeRun,
  getWorkspace,
  recordDifficulty,
  reserveNextTask,
} from "../../shared/api/api";
import type { LearnerWorkspaceView } from "../../shared/api/contracts";
import type { LearningAssetInput } from "../materials/learning-assets-storage";

const REFLECTION_NOTE = "由我在阅读回顾时总结，供下一篇阅读前复习。";
const REFLECTION_LIMIT = 12_000 - REFLECTION_NOTE.length - 4;

function messageFor(error: unknown): string {
  return error instanceof LearnerApiError
    ? error.message
    : "暂时无法完成训练。你填写的内容仍在本页，可以重试。";
}

export function WrapUpWorkspace({
  workspace,
  onWorkspaceChange,
  onError,
  onSaveReflection,
}: {
  workspace: LearnerWorkspaceView;
  onWorkspaceChange: (workspace: LearnerWorkspaceView) => void;
  onError: (message: string | null) => void;
  onSaveReflection: (input: LearningAssetInput) => Promise<unknown>;
}) {
  const [rating, setRating] = useState<"too_easy" | "matched" | "too_hard">("matched");
  const [reflection, setReflection] = useState("");
  const [reflectionSaved, setReflectionSaved] = useState(false);
  const [submitAction, setSubmitAction] = useState<"skip" | "rate" | null>(null);
  const [difficultyHandled, setDifficultyHandled] = useState(
    workspace.run.difficulty_feedback_status !== "pending",
  );
  const [failure, setFailure] = useState<{ message: string; reloadOnly: boolean } | null>(null);
  const [isPending, startTransition] = useTransition();
  const runRef = useRef(workspace.run);
  const pendingRef = useRef(false);
  const completedTasks = workspace.run.task_refs.filter((task) => task.completed && !task.ended_early);
  const endedEarlyCount = workspace.run.task_refs.filter((task) => task.ended_early).length;
  const supportedTasks = completedTasks.filter((task) => (task.highest_hint_level ?? 0) > 0);
  const independentTasks = completedTasks.length - supportedTasks.length;
  const retryLabel = failure?.reloadOnly ? "重新读取结果" : "重试完成训练";
  const primaryLabel = failure ? retryLabel : difficultyHandled ? "完成训练" : "提交评价并完成训练";
  const primaryPendingLabel = difficultyHandled ? "正在完成训练…" : "正在提交评价并完成训练…";
  const retryFromSkip = difficultyHandled && submitAction === "skip";

  const finish = (skip: boolean) => {
    if (pendingRef.current) return;
    pendingRef.current = true;
    onError(null);
    setSubmitAction(skip ? "skip" : "rate");
    startTransition(async () => {
      let run = runRef.current;
      try {
        if (run.difficulty_feedback_status === "pending") {
          run = await recordDifficulty(run, skip ? null : rating);
          runRef.current = run;
        }
        if (!run.next_task_placeholder_id) {
          run = await reserveNextTask(run);
          runRef.current = run;
        }
        if (reflection.trim() && !reflectionSaved) {
          const sourceDate = new Intl.DateTimeFormat("zh-CN", {
            month: "numeric",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          }).format(new Date(run.created_at));
          await onSaveReflection({
            kind: "reading_skill",
            title: "本次阅读收获",
            content: reflection,
            note: REFLECTION_NOTE,
            sourceTitle: `阅读回顾 · ${sourceDate}`,
          });
          setReflectionSaved(true);
        }
        if (run.lifecycle !== "completed") {
          run = await completeRun(run);
          runRef.current = run;
        }
        onWorkspaceChange(await getWorkspace(run.workflow_run_id));
      } catch (error) {
        setDifficultyHandled(run.difficulty_feedback_status !== "pending");
        const reloadOnly = run.lifecycle === "completed";
        setFailure({
          reloadOnly,
          message: reloadOnly
            ? "训练已收尾，暂时无法读取结果。"
            : `收尾暂未完成。${messageFor(error)}`,
        });
      } finally {
        pendingRef.current = false;
      }
    });
  };

  return (
    <main className="wrapup-shell">
      <header>
        <h1>{difficultyHandled ? "完成本次训练" : "这篇文章有多难？"}</h1>
        <p>难度反馈可跳过。它会和你的作答一起用于选择下一篇材料。</p>
      </header>
      {difficultyHandled ? (
        <p role="status">难度评价已处理，可以直接完成训练。</p>
      ) : (
        <fieldset className="difficulty-options" disabled={isPending}>
          <legend className="sr-only">选择材料难度</legend>
          {(
            [
              ["too_easy", "偏简单", "几乎不需要停下来判断"],
              ["matched", "刚刚好", "需要思考，但能形成自己的判断"],
              ["too_hard", "偏困难", "大量信息阻断了主要任务"],
            ] as const
          ).map(([value, label, description]) => (
            <label key={value}>
              <input
                type="radio"
                name="difficulty"
                checked={rating === value}
                onChange={() => setRating(value)}
              />
              <strong>{label}</strong>
              <span>{description}</span>
            </label>
          ))}
        </fieldset>
      )}
      <section
        className="session-gains"
        aria-labelledby="session-gains-title"
        data-ui-anchor="card"
      >
        <h2 id="session-gains-title">本次作答</h2>
        <div className="session-gain-grid">
          <article>
            <span>完整作答</span>
            <strong>{completedTasks.length} 项</strong>
            {endedEarlyCount > 0 ? <small>{endedEarlyCount} 项提前结束</small> : null}
          </article>
          <article>
            <span>独立性</span>
            <strong>{independentTasks} 个任务独立完成</strong>
            <small>
              {completedTasks.length === 0
                ? "本次没有完整作答"
                : supportedTasks.length
                ? `${supportedTasks.length} 个任务使用过最小帮助`
                : "已完成任务均未使用提示"}
            </small>
          </article>
        </div>
        <div className="session-reflection">
          <label className="pigfive-floating-field">
            <span className="floating-label" id="session-reflection-label">下次阅读想继续用的方法（可选）</span>
            <textarea
              aria-labelledby="session-reflection-label"
              aria-describedby="session-reflection-help"
              value={reflection}
              onChange={(event) => setReflection(event.target.value)}
              placeholder="例如：遇到转折词时，先比较转折前后的观点。"
              maxLength={REFLECTION_LIMIT}
              disabled={isPending || reflectionSaved}
            />
          </label>
          <small id="session-reflection-help">{reflectionSaved ? "已保存到学习资产。" : "填写后会保存到“学习资产 → 阅读技巧”。"}</small>
        </div>
      </section>
      <footer className="wrapup-footer">
        {failure ? <p className="wrapup-error" role="alert">{failure.message}</p> : null}
        <div className="wrapup-actions">
          {!difficultyHandled || retryFromSkip ? (
            <button
              className={retryFromSkip ? "primary-button strong-action" : "quiet-button"}
              type="button"
              onClick={() => finish(true)}
              aria-disabled={isPending || undefined}
            >
              {isPending && submitAction === "skip"
                ? (failure?.reloadOnly ? "正在读取结果…" : "正在完成训练…")
                : retryFromSkip ? retryLabel : "跳过评价并完成训练"}
            </button>
          ) : null}
          {!retryFromSkip ? (
            <button
              className="primary-button strong-action"
              type="button"
              onClick={() => finish(false)}
              aria-disabled={isPending || undefined}
            >
              {isPending && submitAction === "rate"
                ? (failure?.reloadOnly ? "正在读取结果…" : primaryPendingLabel)
                : primaryLabel}
            </button>
          ) : null}
        </div>
      </footer>
    </main>
  );
}
