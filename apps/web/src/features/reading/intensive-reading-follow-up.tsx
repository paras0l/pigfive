"use client";

import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { AiSkeleton } from "../../shared/ui/ai-skeleton";

import type { IntensiveFollowUpTarget, IntensiveFollowUpThread } from "./intensive-reading";

function draftKey(target: IntensiveFollowUpTarget) {
  return JSON.stringify([target.kind, target.label, target.content]);
}

export function useIntensiveFollowUpComposer(
  onFollowUp: (target: IntensiveFollowUpTarget, question: string) => void,
  canSubmit: boolean,
) {
  const [target, setTarget] = useState<IntensiveFollowUpTarget | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const invokerRef = useRef<HTMLElement | null>(null);
  const activeKey = target ? draftKey(target) : "";
  const draft = drafts[activeKey] ?? "";

  const open = (next: IntensiveFollowUpTarget, question?: string) => {
    if (document.activeElement instanceof HTMLElement) invokerRef.current = document.activeElement;
    const key = draftKey(next);
    const defaultDraft = question ??
      (next.kind === "self_check" || next.kind === "sentence" ? "" : (next.suggestedQuestions[0] ?? ""));
    setDrafts((current) => current[key]?.trim() || !defaultDraft
      ? current
      : { ...current, [key]: defaultDraft });
    setTarget(next);
  };

  const updateDraft = (value: string) => {
    setDrafts((current) => ({ ...current, [activeKey]: value }));
  };

  return {
    open,
    target,
    draft,
    inputRef,
    canSubmit,
    onDraftChange: updateDraft,
    onClose: () => {
      setTarget(null);
      invokerRef.current?.focus();
    },
    onSubmit: () => {
      if (!canSubmit || !target || !draft.trim()) return;
      onFollowUp(target, draft.trim());
      updateDraft("");
    },
  };
}

export function IntensiveAnalysisDeliveryNotice({
  source,
  replayed,
}: {
  source: "model" | "local_dictionary" | "local_fallback";
  replayed: boolean;
}) {
  if (!replayed && source !== "local_fallback") return null;
  return (
    <div
      className={`intensive-agent-retry${replayed ? " idempotency-replay-notice" : ""}`}
    >
      <span>
        {replayed ? (
          <>
            <strong>已恢复上次结果</strong>
            {source === "local_fallback"
              ? "。这次显示的是简要分析。"
              : "。可以继续阅读分析和追问。"}
          </>
        ) : (
          "当前显示简要分析，原翻译和标记均已保留。"
        )}
      </span>
      {source === "local_fallback" && replayed ? (
        <small>更新翻译或成分标记后，可以重新核对。</small>
      ) : null}
    </div>
  );
}

export function IntensiveSelfCheck({
  nextCheck,
  onOpenFollowUp,
}: {
  nextCheck: string;
  onOpenFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  return (
    <div className="intensive-next-actions">
      <section className="intensive-self-check" aria-label="下一步自检">
        <header>
          <h4>下一步自检</h4>
          <button
            type="button"
            className="intensive-self-check-help"
            aria-label="开始下一步自检"
            onClick={() =>
              onOpenFollowUp({
                kind: "self_check",
                label: "下一步自检",
                content: nextCheck,
                suggestedQuestions: [],
              })
            }
          >
            开始自检
          </button>
        </header>
        <p>{nextCheck}</p>
      </section>
    </div>
  );
}

export function IntensiveSentenceFollowUp({
  sentence,
  onOpenFollowUp,
}: {
  sentence: string;
  onOpenFollowUp: (target: IntensiveFollowUpTarget) => void;
}) {
  return (
    <div className="intensive-next-actions">
      <section className="intensive-general-follow-up" aria-label="整句自由追问">
        <button
          type="button"
          onClick={() =>
            onOpenFollowUp({
              kind: "sentence",
              label: "当前整句",
              content: sentence,
              suggestedQuestions: [],
            })
          }
        >
          问这句话的其他知识点
        </button>
      </section>
    </div>
  );
}

export function FollowUpComposer({
  target,
  draft,
  inputRef,
  canSubmit,
  onDraftChange,
  onClose,
  onSubmit,
}: {
  target: IntensiveFollowUpTarget;
  draft: string;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  canSubmit: boolean;
  onDraftChange: (value: string) => void;
  onClose: () => void;
  onSubmit: () => void;
}) {
  const isSelfCheck = target.kind === "self_check";
  const isSentenceQuestion = target.kind === "sentence";
  useEffect(() => {
    inputRef.current?.focus();
  }, [inputRef, target.kind, target.label, target.content]);
  return (
    <section className="intensive-follow-up-composer" aria-label="继续追问">
      <header>
        <div>
          <span>正在追问</span>
          <strong>{target.label}</strong>
        </div>
        <button type="button" onClick={onClose}>
          关闭
        </button>
      </header>
      <div className="intensive-quick-questions">
        {target.suggestedQuestions.slice(0, 3).map((question) => (
          <button type="button" key={question} onClick={() => onDraftChange(question)}>
            {question}
          </button>
        ))}
      </div>
      <label className="pigfive-floating-field">
        <span className="floating-label">
          {isSelfCheck
            ? "写下你的改写与语义判断"
            : isSentenceQuestion
              ? "输入你想了解的问题"
              : "围绕这处继续问"}
        </span>
        <textarea
          ref={inputRef}
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          placeholder={
            isSelfCheck
              ? "先写出改写后的句子，再说明你认为语义是否变化。"
              : isSentenceQuestion
                ? "例如：这句话还有哪些值得注意的语法或表达？"
                : "例如：为什么边界到这里结束？"
          }
        />
      </label>
      <button
        type="button"
        className="primary-button"
        disabled={!canSubmit || !draft.trim()}
        onClick={onSubmit}
      >
        {isSelfCheck ? "提交自检" : "发送追问"}
      </button>
    </section>
  );
}

export function FollowUpHistory({
  threads,
  onContinue,
  onRetry,
}: {
  threads: IntensiveFollowUpThread[];
  onContinue: (target: IntensiveFollowUpTarget, question: string) => void;
  onRetry: (target: IntensiveFollowUpTarget, question: string) => void;
}) {
  if (threads.length === 0) return null;
  return (
    <section className="intensive-follow-up-history" aria-label="精读追问记录">
      <h4>继续追问</h4>
      {threads.map((thread) => (
        <article key={thread.id} tabIndex={-1}>
          <span>{thread.target.label}</span>
          <strong>{thread.question}</strong>
          {thread.status === "asking" ? (
            <>
              <p role="status">正在核对原句依据…</p>
              <AiSkeleton />
            </>
          ) : null}
          {thread.status === "failed" ? (
            <>
              <p role="alert">{thread.error ?? "追问暂时未完成，请稍后重试。"}</p>
              <button
                type="button"
                onClick={(event) => {
                  event.currentTarget.closest("article")?.focus();
                  onRetry(thread.target, thread.question);
                }}
              >
                重试此追问
              </button>
            </>
          ) : null}
          {thread.status === "answered" ? (
            <div role="status">
              <AiElapsed milliseconds={thread.elapsedMs} />
              <p>{thread.answer}</p>
              {thread.evidenceQuotes.length > 0 ? (
                <p className="follow-up-evidence">
                  原句依据：
                  {thread.evidenceQuotes.map((quote) => `“${quote}”`).join("、")}
                </p>
              ) : null}
              <div className="intensive-quick-questions">
                {thread.nextQuestions.map((question) => (
                  <button
                    type="button"
                    key={question}
                    onClick={() => onContinue(thread.target, question)}
                  >
                    {question}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </article>
      ))}
    </section>
  );
}
