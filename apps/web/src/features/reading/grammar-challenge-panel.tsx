import { CheckCircle } from "@phosphor-icons/react";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";

function selectionReason(reasonCodes: string[]): string {
  if (reasonCodes.length === 0) {
    return "本篇固定语法任务。";
  }
  if (reasonCodes.includes("conflicting_evidence_requires_recheck")) {
    return "前后证据有冲突，本轮优先复核。";
  }
  if (reasonCodes.includes("review_due")) {
    return "已到复习时间，本轮进行延迟复核。";
  }
  if (reasonCodes.includes("productive_transfer_state_selected")) {
    return "根据近期表达尝试，继续补足迁移能力。";
  }
  if (reasonCodes.includes("unverified_production_exploration")) {
    return "已有两次待验证表达，先换一个构式继续探索。";
  }
  if (reasonCodes.includes("target_facet_missing_evidence")) {
    return "这个能力面还缺少证据，本轮优先补齐。";
  }
  if (reasonCodes.includes("construction_goal_aligned")) {
    return "根据文章中值得练习的语法结构选择。";
  }
  if (reasonCodes.includes("imported_article_unique_anchor")) {
    return "根据导入文章中可唯一确认的结构选择。";
  }
  if (reasonCodes.includes("explicit_target")) {
    return "按本次明确指定的语法目标选择。";
  }
  if (reasonCodes.includes("catalog_priority_without_existing_evidence")) {
    return "根据当前语法进阶顺序选择。";
  }
  return "根据近期学习证据选择。";
}

export function GrammarChallengePanel({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    grammarCorrection,
    grammarFeedback,
    isGrammarPending,

    material,
    revealGrammarAnswer,
    revealGrammarHint,
    setGrammarCorrection,
    setGrammarFeedback,
    submitGrammarCorrection,
  } = model;

  if (material.content_type === "imported_reading") return null;
  const challenge = material.grammar_challenge;
  const isRelationChoice = challenge.task_kind === "relation_choice";
  const taskLabel = {
    correct_form: "语法找茬",
    identify_span: "结构定位",
    relation_choice: "关系判断",
    reconstruct: "结构还原",
  }[challenge.task_kind];
  const facetLabel = {
    form: "形式识别",
    meaning: "意义理解",
    use: "语境使用",
  }[challenge.tested_facet];
  return (
    <section
      className={"grammar-challenge-card grammar-challenge-" + challenge.status}
      aria-labelledby="grammar-challenge-title"
    >
      <div className="grammar-challenge-heading">
        <div>
          <h2 id="grammar-challenge-title">
            {challenge.status === "resolved" ? `${taskLabel}已完成` : taskLabel}
          </h2>
        </div>
        {challenge.status === "resolved" ? (
          <CheckCircle size={24} weight="fill" aria-hidden="true" />
        ) : null}
      </div>
      <p className="grammar-target-context">
        本轮目标：<strong>{challenge.construction_title}</strong>
        <span> · {facetLabel}</span>
        <small>{selectionReason(challenge.selection_reason_codes)}</small>
      </p>
      {challenge.status === "resolved" ? (
        <p className="grammar-challenge-success" role="status">
          参考答案：
          <strong>{challenge.answer ?? "本项已完成"}</strong>
          <span>
            {challenge.task_kind === "correct_form"
              ? "文章中的错误片段已经替换，刷新页面也会保留正确原文。"
              : "本次结果已记录；系统只更新这项任务实际验证到的语法能力。"}
          </span>
        </p>
      ) : (
        <>
          <p>{challenge.prompt}</p>
          <form
            className={isRelationChoice ? "grammar-choice-form" : "grammar-correction-form"}
            onSubmit={(event) => {
              event.preventDefault();
              void submitGrammarCorrection();
            }}
          >
            {isRelationChoice ? (
              <fieldset className="option-list" disabled={isGrammarPending}>
                <legend>选择最符合原句的关系或功能</legend>
                {challenge.options.map((option) => (
                  <label key={option.option_id}>
                    <input
                      type="radio"
                      name="grammar-relation-choice"
                      value={option.option_id}
                      checked={grammarCorrection === option.option_id}
                      onChange={(event) => {
                        setGrammarCorrection(event.target.value);
                        setGrammarFeedback(null);
                      }}
                    />
                    <strong>{option.option_id}.</strong>{" "}
                    <span lang="en">{option.text}</span>
                  </label>
                ))}
              </fieldset>
            ) : (
              <label className="pigfive-floating-field">
                <span className="floating-label">{challenge.task_kind === "correct_form" ? "正确写法" : "你的答案"}</span>
                <input
                  type="text"
                  lang="en"
                  value={grammarCorrection}
                  onChange={(event) => {
                    setGrammarCorrection(event.target.value);
                    setGrammarFeedback(null);
                  }}
                  placeholder={
                    challenge.task_kind === "correct_form"
                      ? "只输入需要替换的英文片段"
                      : "输入原句中的英文结构或还原结果"
                  }
                  autoComplete="off"
                  spellCheck={false}
                  disabled={isGrammarPending}
                />
              </label>
            )}
            <button
              type="submit"
              className="secondary-button"
              disabled={isGrammarPending || !grammarCorrection.trim()}
            >
              {isGrammarPending
                ? "正在验证…"
                : challenge.task_kind === "correct_form"
                  ? "验证修改"
                  : "提交答案"}
            </button>
          </form>
          <div className="grammar-hint-row">
            <div className="grammar-assistance-actions">
              {challenge.hint_revealed ? null : (
                <button
                  type="button"
                  className="quiet-button"
                  onClick={() => void revealGrammarHint()}
                  disabled={isGrammarPending}
                >
                  {challenge.task_kind === "correct_form" ? "查看提示（错误类型）" : "查看提示"}
                </button>
              )}
              <button
                type="button"
                className="grammar-give-up-button"
                onClick={() => void revealGrammarAnswer()}
                disabled={isGrammarPending}
              >
                放弃并显示答案
              </button>
            </div>
            {challenge.hint_revealed ? (
              <div className="grammar-hint" role="status">
                <strong>
                  {challenge.task_kind === "correct_form" ? "错误类型：" : "提示："}
                  {challenge.error_type}
                </strong>
                <span>{challenge.hint}</span>
              </div>
            ) : null}
            {challenge.attempt_count > 0 ? (
              <small>已验证 {challenge.attempt_count} 次</small>
            ) : null}
          </div>
          {grammarFeedback ? (
            <p className="grammar-feedback" role="status">
              {grammarFeedback}
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
