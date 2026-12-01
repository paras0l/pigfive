"use client";

import { CheckCircle } from "@phosphor-icons/react";
import { useEffect, useRef } from "react";

import { HintButton } from "../../shared/ui/control-hint";
import { conciseQuestionPrompt, readingOptionLabel } from "./workspace-domain";
import { ThinkingGuide } from "./task-evidence-panels";
import {
  AttemptTimeline,
  ImmediateFeedback,
  readingDifficultyLabel,
  readingQuestionTypeLabel,
} from "./task-support-panels";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";
import { GrammarChallengePanel } from "./grammar-challenge-panel";
import { ImportedReadingTaskPanel } from "./imported-reading-task-panel";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";

export function ActiveWorkspaceTaskPanel({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    material,
    task,

    choice,
    setChoice,
    setSaveState,
    progressMessage,
    showThinkingGuide,
    setShowThinkingGuide,
    showEarlyEndConfirm,
    setShowEarlyEndConfirm,
    setShowRevisionEditor,

    isPending,
    isGrammarPending,

    responseRef,
    hasAttempt,
    latestIntervention,
    hasUnansweredIntervention,

    linkedRevision,
    needsRevisionLink,

    submitTask,
    requestMinimalHint,
    requestMoreReadingHelp,

    confirmEarlyEnd,
    earlyEndError,
    openEarlyEndConfirmation,
    requiredSteps,
    selectedOption,
    revisionEditorCollapsed,
    showSubmittedAnswer,
    responseEditor,
    isWorkspaceTabActive,
    preferences,
  } = model;
  const nextStepRef = useRef<HTMLHeadingElement>(null);
  const previousHasAttempt = useRef(hasAttempt);
  useEffect(() => {
    if (hasAttempt && !previousHasAttempt.current) nextStepRef.current?.focus();
    previousHasAttempt.current = hasAttempt;
  }, [hasAttempt]);
  if (material.content_type === "imported_reading") {
    return (
      <ImportedReadingTaskPanel
        key={`${task.task_id}:${material.content_version_id}`}
        task={task}
        exercises={material.exercises}
        isActive={isWorkspaceTabActive("task")}
        isPending={isPending}
        onComplete={submitTask}
      />
    );
  }
  if (!isWorkspaceTabActive("task")) return null;
  const remainingSteps = requiredSteps.filter((step) => !step.complete).length;

  return (
    <div
      id="workspace-panel-task"
      className="workspace-tab-panel task-tab-panel"
      role="tabpanel"
      aria-labelledby="workspace-tab-task"
    >
      <section
        className="task-checklist"
        aria-labelledby="task-checklist-title"
        data-ui-anchor="card"
      >
        <div>
          <h2 id="task-checklist-title">
            {remainingSteps > 0 ? `本步还需完成 ${remainingSteps} 项` : "本步条件已全部完成"}
          </h2>
        </div>
        <ul>
          {requiredSteps.map((step) => (
            <li key={step.label} className={step.complete ? "complete" : "pending"}>
              <span aria-hidden="true">{step.complete ? "✓" : "○"}</span>
              <span className="sr-only">{step.complete ? "已完成：" : "待完成："}</span>
              {step.label}
            </li>
          ))}
        </ul>
      </section>

      <GrammarChallengePanel model={model} />

      {!hasAttempt ? (
        <section
          className="thinking-scaffold"
          aria-labelledby="thinking-scaffold-title"
          data-ui-anchor="card"
        >
          <button
            type="button"
            className="thinking-toggle"
            aria-expanded={showThinkingGuide}
            aria-controls="thinking-guide"
            onClick={() => setShowThinkingGuide((current) => !current)}
          >
            <span aria-hidden="true">↗</span>
            <span>
              <strong id="thinking-scaffold-title">不知道怎么想？打开思考起点</strong>
            </span>
            <span aria-hidden="true">{showThinkingGuide ? "收起" : "展开"}</span>
          </button>
          {showThinkingGuide ? <ThinkingGuide /> : null}
        </section>
      ) : null}

      <p className="step-label">本步任务</p>
      <p className="question-adaptive-label">
        {readingQuestionTypeLabel(material.question.question_type ?? "main_idea")} ·{" "}
        {readingDifficultyLabel(material.question.difficulty_tier ?? "standard")}
        {(material.question_count ?? 1) > 1
          ? ` · 本文题库 ${material.question_count} 题，本次按当前水平选取`
          : ""}
      </p>
      <h2 id="response-title" className="question-prompt" lang="en">
        {conciseQuestionPrompt(material.question.prompt)}
      </h2>
      {showSubmittedAnswer && selectedOption ? (
        <section className="submitted-answer" aria-label="已保存的当前答案">
          <CheckCircle size={19} weight="fill" aria-hidden="true" />
          <strong>{readingOptionLabel(selectedOption.option_id)}</strong>
          <p lang="en">{selectedOption.text}</p>
          {revisionEditorCollapsed ? (
            <button
              type="button"
              onClick={() => {
                setShowRevisionEditor(true);
                window.requestAnimationFrame(() => responseRef.current?.focus());
              }}
              disabled={isPending}
            >
              开始修改
            </button>
          ) : null}
        </section>
      ) : (
        <fieldset className="option-list" disabled={isPending}>
          <legend className="sr-only">选择一个答案</legend>
          {material.question.options.map((option) => (
            <label key={option.option_id}>
              <input
                type="radio"
                name="reading-answer"
                checked={choice === option.option_id}
                onChange={() => {
                  setChoice(option.option_id);
                  setSaveState("pending");
                }}
              />
              <strong>{readingOptionLabel(option.option_id)}</strong>
              <span lang="en">{option.text}</span>
            </label>
          ))}
        </fieldset>
      )}

      {responseEditor}

      {hasAttempt ? (
        <>
          <h2 className="task-next-step" ref={nextStepRef} tabIndex={-1}>
            {latestIntervention ? "查看反馈与作答记录" : "首次作答已保存，选择下一步"}
          </h2>
          <ImmediateFeedback
            task={task}
            linkedRevision={linkedRevision}
            hasUnansweredIntervention={hasUnansweredIntervention}
          />
          <AttemptTimeline
            attempts={task.attempts}
            interventions={task.interventions}
            revisions={task.revisions}
            preferences={preferences}
          />
        </>
      ) : null}

      {hasAttempt && !latestIntervention ? (
        <section
          className="intervention-offer"
          aria-labelledby="h1-offer-title"
          data-ui-anchor="card"
        >
          <div>
            <p className="step-label">反馈与纠偏 · 可选最小帮助</p>
            <h3 id="h1-offer-title">看一条反馈，再修改作答</h3>
            <p>领取后需要提交修改版。</p>
          </div>
          <button
            type="button"
            className="secondary-button"
            onClick={requestMinimalHint}
            disabled={isPending}
          >
            领取反馈 H1
          </button>
        </section>
      ) : null}

      {linkedRevision && task.highest_hint_level < 4 ? (
        <section
          className="intervention-offer"
          aria-labelledby="reading-help-escalation-title"
          data-ui-anchor="card"
        >
          <div>
            <p className="step-label">仍然卡住 · 继续加深帮助</p>
            <h3 id="reading-help-escalation-title">
              下一层 H{task.highest_hint_level + 1} 会更具体，但仍要求你亲自重写
            </h3>
          </div>
          <HintButton
            type="button"
            className="secondary-button"
            hint="H2 聚焦局部关系，H3 提供候选线索比较，H4 给最小示范并转成迁移任务。"
            onClick={requestMoreReadingHelp}
            disabled={isPending}
          >
            我仍需要 H{task.highest_hint_level + 1}
          </HintButton>
        </section>
      ) : null}

      {revisionEditorCollapsed ? null : (
        <div className="action-footer">
          <p className="progress-message" aria-live="polite">
            {progressMessage}
          </p>
          <HintButton
            className="primary-button"
            type="button"
            hint={hasAttempt ? undefined : "先选择答案，标记你认为关键的原文，再写下解释。"}
            onClick={() => submitTask()}
            disabled={isPending || isGrammarPending}
          >
            {isGrammarPending
              ? "正在验证语法练习…"
              : isPending
                ? "正在确认保存…"
                : !hasAttempt
                  ? "保存 V1（不结束本步）"
                  : hasUnansweredIntervention
                    ? "保存修改版"
                    : needsRevisionLink
                      ? "保存修改与反馈的关联"
                      : latestIntervention
                        ? "确认作答并完成本步"
                        : "不看提示，直接完成本步"}
          </HintButton>
        </div>
      )}

      <div className="early-end-row">
        <button
          className="early-end-trigger"
          type="button"
          onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true });
            openEarlyEndConfirmation();
          }}
          disabled={isPending}
          aria-haspopup="dialog"
        >
          提前结束本步
        </button>
      </div>

      {showEarlyEndConfirm ? (
        <Modal
          className="early-end-confirmation"
          role="alertdialog"
          aria-labelledby="early-end-title"
          aria-describedby="early-end-description"
          onDismiss={() => setShowEarlyEndConfirm(false)}
          dismissDisabled={isPending}
        >
          <h1 id="early-end-title">确定提前结束这一步吗？</h1>
          <p id="early-end-description">
            当前草稿、标注和随手记会保留，但缺少的作答与修订证据不会被补记为完成。之后仍可进入下一步。
          </p>
          {earlyEndError ? <p className="early-end-error" role="alert">{earlyEndError}</p> : null}
          <div>
            <button
              type="button"
              className="quiet-button"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
              disabled={isPending}
            >
              继续本步
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={confirmEarlyEnd}
              disabled={isPending}
            >
              {isPending ? "正在保留记录…" : "确认提前结束"}
            </button>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
