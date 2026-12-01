"use client";

import { useLayoutEffect, useRef, useState, useTransition } from "react";

import { LearnerApiError } from "../../shared/api/api-client";
import { advanceRun, getWorkspace } from "../../shared/api/task-api";
import { ActiveTaskWorkspace } from "./active-task-workspace-controller";
import type { LearningWorkspaceProps } from "./active-workspace-shared";
import { WrapUpWorkspace } from "../progress/run-transition-panels";
import type { LearningAssetInput } from "../materials/learning-assets-storage";

export function LearningWorkspace({ onSaveReflection, ...props }: LearningWorkspaceProps & {
  onSaveReflection: (input: LearningAssetInput) => Promise<unknown>;
}) {
  const { workspace } = props;
  if (workspace.run.stage === "wrap_up") return <WrapUpWorkspace {...props} onSaveReflection={onSaveReflection} />;
  if (!workspace.task || !workspace.material) {
    return (
      <main className="loading-shell" role="alert">
        当前运行缺少可继续的任务，请稍后重新载入。
      </main>
    );
  }
  if (["completed", "ended_early"].includes(workspace.task.state)) {
    return (
      <CompletedStageRest
        workspace={workspace}
        onWorkspaceChange={props.onWorkspaceChange}
        onError={props.onError}
      />
    );
  }
  return (
    <ActiveTaskWorkspace
      {...props}
      onSaveLearningAsset={onSaveReflection}
      workspace={{
        ...workspace,
        task: workspace.task,
        material: workspace.material,
      }}
    />
  );
}

function CompletedStageRest({
  workspace,
  onWorkspaceChange,
  onError,
}: Pick<LearningWorkspaceProps, "workspace" | "onWorkspaceChange" | "onError">) {
  const [isPending, startTransition] = useTransition();
  const [loadStatus, setLoadStatus] = useState<"advance" | "advanced" | "reconcile">("advance");
  const [stageError, setStageError] = useState<string | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const task = workspace.task;
  const endedEarly = task?.state === "ended_early";
  const importedExercises = workspace.material?.content_type === "imported_reading"
    ? workspace.material.exercises
    : undefined;
  const submittedChoices = (importedExercises ?? []).flatMap((exercise) => {
    const answer = task?.imported_answers?.[exercise.number];
    const option = exercise.options.find(({ option_id }) => option_id === answer);
    return option ? [{ number: exercise.number, ...option }] : [];
  });
  useLayoutEffect(() => {
    const heading = headingRef.current;
    heading?.scrollIntoView?.({ block: "nearest" });
    heading?.focus({ preventScroll: true });
  }, []);

  const continueToNextStage = () => {
    if (isPending) return;
    onError(null);
    setStageError(null);
    startTransition(async () => {
      let nextLoadStatus = loadStatus;
      if (nextLoadStatus === "advance") {
        try {
          await advanceRun(workspace.run);
          nextLoadStatus = "advanced";
        } catch (error) {
          if (!(error instanceof LearnerApiError) || error.status !== 409) {
            setStageError("暂时无法进入下一步。请重试。");
            return;
          }
          nextLoadStatus = "reconcile";
        }
      }
      try {
        const next = await getWorkspace(workspace.run.workflow_run_id);
        if (
          nextLoadStatus === "reconcile" &&
          next.run.stage === workspace.run.stage &&
          next.run.current_task_id === workspace.run.current_task_id
        ) {
          setLoadStatus("advance");
          setStageError(
            next.run.version === workspace.run.version
              ? "暂时无法进入下一步。请稍后重试。"
              : "训练记录已更新。请再试一次进入下一步。",
          );
        }
        onWorkspaceChange(next);
      } catch {
        setLoadStatus(nextLoadStatus);
        setStageError(
          nextLoadStatus === "advanced"
            ? "阶段已推进，下一步暂时未载入。"
            : "训练记录有变化，暂时无法载入最新状态。请重新载入。",
        );
      }
    });
  };

  return (
    <main className="stage-rest-shell">
      <section className="stage-rest-card" aria-labelledby="stage-rest-title" data-ui-anchor="card">
        <header className="stage-rest-header">
          <div>
            <h1 id="stage-rest-title" ref={headingRef} tabIndex={-1} data-particle-heading="off">
              {endedEarly ? "本步已提前结束" : "本步已保存"}
            </h1>
            {endedEarly ? <p className="stage-rest-lead">本步不计为完整作答。</p> : null}
          </div>
        </header>
        <div className="stage-rest-feedback">
          <section>
            <h2>本步记录</h2>
            <dl className="stage-rest-record">
              {importedExercises === undefined ? (
                <div>
                  <dt>答案版本</dt>
                  <dd>{task?.attempts.length ?? 0} 个</dd>
                </div>
              ) : importedExercises.length > 0 && (
                <div>
                  <dt>已作答</dt>
                  <dd>{submittedChoices.length} / {importedExercises.length} 道</dd>
                </div>
              )}
              <div>
                <dt>标注</dt>
                <dd>{task?.annotation_count ?? 0} 条</dd>
              </div>
              {importedExercises === undefined && (
                <div>
                  <dt>提示</dt>
                  <dd>{(task?.highest_hint_level ?? 0) > 0 ? "已使用" : "未使用"}</dd>
                </div>
              )}
            </dl>
            {submittedChoices.length > 0 && (
              <details className="stage-rest-exercise-review">
                <summary>查看本次作答</summary>
                <ul>
                  {submittedChoices.map(({ number, option_id, text }) => (
                    <li key={number}>第 {number} 题 · {option_id}. {text}</li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          <section>
            <h2>下一步</h2>
            <p>评价文章难度，也可记下阅读方法。</p>
            <footer className="stage-rest-actions">
              {stageError ? (
                <p id="stage-advance-error" className="action-feedback-status error" role="alert">{stageError}</p>
              ) : null}
              <button
                className="primary-button strong-action"
                type="button"
                onClick={continueToNextStage}
                aria-disabled={isPending}
                aria-describedby={stageError ? "stage-advance-error" : undefined}
              >
                {isPending
                  ? "正在准备下一步…"
                  : loadStatus === "advanced"
                    ? "重新载入下一步"
                    : loadStatus === "reconcile"
                      ? "重新载入训练状态"
                      : "进入阅读回顾"}
              </button>
            </footer>
          </section>
        </div>
      </section>
    </main>
  );
}
