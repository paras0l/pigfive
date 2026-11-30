"use client";

import { useEffect, useId, useRef, useState } from "react";

import { LearnerApiError, learnerRequest } from "../../shared/api/api-client";
import { createClientToken } from "../../shared/ui/client-id";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";
import { OriginalQuote, StudyExample } from "./study-topic-evidence";
import type { ReviewRating, ReviewSchedule, StudyCard, StudyCardSelection } from "./study-topic-types";

type RatingCommand = StudyCardSelection & { rating: ReviewRating; version: number };
type PracticeAction = {
  onPracticeQueued?: () => void;
  onViewPractice?: (materialId: string) => void;
};

const dateTime = new Intl.DateTimeFormat("zh-CN", {
  month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit",
});

export function ReviewDate({ dueAt }: { dueAt: string }) {
  return <time dateTime={dueAt}>{dateTime.format(new Date(dueAt))}</time>;
}

function ReviewCardTurn({ card, alternatives, onSave, onRefresh, onNext, isLast, onPracticeQueued, onViewPractice }: {
  card: StudyCard;
  alternatives: StudyCard[];
  onSave: (schedule: ReviewSchedule) => void;
  onRefresh: () => void;
  onNext: (alternate?: StudyCard) => void;
  isLast: boolean;
} & PracticeAction) {
  const [revealed, setRevealed] = useState(false);
  const [saved, setSaved] = useState<ReviewSchedule | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<"retry" | "stale" | null>(null);
  const [practice, setPractice] = useState<"idle" | "pending" | "failed" | "unavailable" | { materialId: string }>("idle");
  const [version] = useState(card.review.version);
  const request = useRef<RatingCommand | null>(null);
  const pending = useRef(false);
  const practiceRequest = useRef<string | null>(null);
  const practicePending = useRef(false);
  const title = useRef<HTMLHeadingElement>(null);
  const answerTitle = useRef<HTMLHeadingElement>(null);
  const savedStatus = useRef<HTMLParagraphElement>(null);
  const practiceStatus = useRef<HTMLParagraphElement>(null);
  const { item, example } = card;
  const isVocabulary = item.kind === "word";
  const prompt = example.question
    ? "先作答，再回想支持你判断的线索。"
    : isVocabulary && example.quote
      ? "这个词在句中是什么意思？哪些词帮你判断？"
      : isVocabulary
        ? "回想这个词的含义和你记下的用法。"
        : "试着用这句原文解释你记下的规则。";

  useEffect(() => {
    if (saved) savedStatus.current?.focus();
    else if (revealed) answerTitle.current?.focus();
    else title.current?.focus();
  }, [revealed, saved]);

  useEffect(() => {
    if (typeof practice === "object") practiceStatus.current?.focus();
  }, [practice]);

  async function rate(rating: ReviewRating) {
    if (pending.current || saved) return;
    if (request.current?.rating !== rating) {
      request.current = {
        topic_key: card.topicKey, card_id: card.review.card_id, content_hash: card.review.content_hash,
        version, rating, request_id: createClientToken(),
      };
    }
    pending.current = true;
    setSaving(true);
    setError(null);
    try {
      const schedule = await learnerRequest<ReviewSchedule>("/v1/assets/study-topics/review", {
        method: "POST", body: JSON.stringify(request.current),
      });
      setSaved(schedule);
      onSave(schedule);
    } catch (reason) {
      const stale = reason instanceof LearnerApiError && (reason.status === 404 || reason.status === 409);
      setError(stale ? "stale" : "retry");
      if (stale) onRefresh();
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  async function queuePractice() {
    if (practicePending.current || typeof practice === "object") return;
    practicePending.current = true;
    practiceRequest.current ??= createClientToken();
    setPractice("pending");
    const body: StudyCardSelection = {
      topic_key: card.topicKey, card_id: card.review.card_id, content_hash: card.review.content_hash,
      request_id: practiceRequest.current,
    };
    try {
      const result = await learnerRequest<{ material_id: string }>("/v1/training-materials/personalized/study-card", {
        method: "POST", body: JSON.stringify(body),
      });
      setPractice({ materialId: result.material_id });
      onPracticeQueued?.();
    } catch (reason) {
      const unavailable = reason instanceof LearnerApiError && (reason.status === 403 || reason.status === 404);
      setPractice(unavailable ? "unavailable" : "failed");
      if (reason instanceof LearnerApiError && reason.status === 404) onRefresh();
    } finally {
      practicePending.current = false;
    }
  }

  return (
    <div className="asset-study-turn">
      <header className="asset-study-turn-cue">
        <p className="asset-study-meta">{card.topicTitle}</p>
        <h3 ref={title} tabIndex={-1} lang={isVocabulary ? "en" : undefined}>{item.title}</h3>
        {example.question ? <p className="asset-study-question">{example.question}</p> : null}
        <p className="asset-study-prompt">{prompt}</p>
      </header>
      {!example.question ? <OriginalQuote example={example} /> : null}

      {revealed ? (
        <div className="asset-study-answer">
          <h4 ref={answerTitle} tabIndex={-1}>核对笔记</h4>
          {example.question ? <OriginalQuote example={example} /> : null}
          <StudyExample example={example} sources={card.sources} isVocabulary={isVocabulary} showCue={false} />
        </div>
      ) : null}

      {saved ? (
        <div className="asset-study-turn-result">
          <p ref={savedStatus} tabIndex={-1} role="status">
            {saved.last_rating === "again" ? "稍后再练这张。" : "已保存自评。"}
            {saved.due_at ? <> 下次可复习时间为 <ReviewDate dueAt={saved.due_at} />。</> : null}
          </p>
          <div className="asset-study-actions">
            <button type="button" className="primary-button strong-action" disabled={practice === "pending"} onClick={() => onNext()}>{isLast ? "完成本轮" : "下一张"}</button>
            {alternatives[0] ? (
              <button type="button" className="secondary-button" disabled={practice === "pending"} onClick={() => onNext(alternatives[0])}>换句再练</button>
            ) : null}
            {typeof practice !== "object" && practice !== "unavailable" ? (
              <button type="button" className="quiet-button" disabled={practice === "pending"}
                onClick={() => void queuePractice()}>
                {practice === "pending" ? "正在提交生成任务…" : practice === "failed" ? "重试生成新阅读" : "用这张卡生成新阅读"}
              </button>
            ) : null}
          </div>
          {practice === "failed" ? <p role="alert">暂时无法确认任务已提交。重试会继续查询同一项任务。</p> : null}
          {practice === "unavailable" ? <p role="status">这张卡的来源暂时无法用于生成。</p> : null}
          {typeof practice === "object" ? (
            <div className="asset-study-actions">
              <p ref={practiceStatus} tabIndex={-1} role="status">已加入阅读材料队列。</p>
              {onViewPractice ? <button type="button" className="quiet-button" onClick={(event) => {
                dismissModalFrom(event.currentTarget, () => onViewPractice(practice.materialId));
              }}>查看任务</button> : null}
            </div>
          ) : null}
        </div>
      ) : (
        <div className="asset-study-turn-actions">
          {revealed && error !== "stale" ? <p>展开之前，想起来了吗？</p> : null}
          {error ? <p role="alert" className="asset-study-review-error">{error === "stale"
            ? "这张卡或它的复习时间已更新。可以继续下一张。"
            : "暂时未能确认保存。可以再次提交同一项自评。"}</p> : null}
          <div className="asset-study-actions">
            {error === "stale" ? null : revealed ? (
              <>
                <button type="button" className="secondary-button" disabled={saving} onClick={() => void rate("again")}>还没想起</button>
                <button type="button" className="primary-button strong-action" disabled={saving} onClick={() => void rate("remembered")}>想起来了</button>
              </>
            ) : <button type="button" className="primary-button strong-action" onClick={() => setRevealed(true)}>展开核对</button>}
            <button type="button" className="quiet-button" disabled={saving} onClick={() => onNext()}>{isLast ? "结束本轮" : "跳过"}</button>
            {saving ? <span role="status" className="asset-study-meta">正在保存…</span> : null}
          </div>
        </div>
      )}
    </div>
  );
}

export function StudyTopicRound({ initialCards, currentCards, onDismiss, onSave, onRefresh, onPracticeQueued, onViewPractice }: {
  initialCards: StudyCard[];
  currentCards: Map<string, StudyCard>;
  onDismiss: () => void;
  onSave: (schedule: ReviewSchedule) => void;
  onRefresh: () => void;
} & PracticeAction) {
  const titleId = useId();
  const [round, setRound] = useState(initialCards);
  const [position, setPosition] = useState(0);
  const [results, setResults] = useState<ReviewRating[]>([]);
  const summary = useRef<HTMLHeadingElement>(null);
  const expected = round[position];
  const current = expected ? currentCards.get(expected.review.card_id) : undefined;
  const card = current && current.review.content_hash === expected?.review.content_hash ? current : undefined;
  const tracked = new Set(round.slice(0, position + 1).map((entry) => entry.review.card_id));
  const alternatives = card?.item.kind === "word" && card.example.quote ? [...currentCards.values()].filter((entry) =>
    entry.item.key === card.item.key && entry.example.quote && entry.example.quote !== card.example.quote &&
    !tracked.has(entry.review.card_id),
  ) : [];
  const done = position >= round.length;
  const remembered = results.filter((rating) => rating === "remembered").length;

  useEffect(() => {
    if (done || !card) summary.current?.focus();
  }, [done, card]);

  function next(alternate?: StudyCard) {
    if (alternate) {
      setRound((queue) => [
        ...queue.slice(0, position + 1),
        alternate,
        ...queue.slice(position + 1).filter((entry) => entry.review.card_id !== alternate.review.card_id),
      ]);
    }
    setPosition((index) => index + 1);
  }

  return (
    <Modal className="asset-study-dialog" aria-labelledby={titleId} onDismiss={onDismiss}>
      <header className="asset-study-dialog-header">
        <h2 id={titleId}>笔记复习</h2>
        {!done && round.length > 1 ? <p>第 {position + 1} 张 / 共 {round.length} 张</p> : null}
        <button className="quiet-button" type="button" onClick={(event) => dismissModalFrom(event.currentTarget)}>
          {done ? "返回专题" : "退出复习"}
        </button>
      </header>
      {done ? (
        <div className="asset-study-turn asset-study-round-summary">
          <h3 ref={summary} tabIndex={-1}>本轮结束</h3>
          <p>{results.length > 0 ? `${remembered} 张想起来了，${results.length - remembered} 张稍后再练。` : "这轮没有提交自评。"}</p>
          {position > results.length ? <p>{position - results.length} 张未提交自评。</p> : null}
        </div>
      ) : card ? (
        <ReviewCardTurn key={card.review.card_id} card={card} alternatives={alternatives} onNext={next}
          onRefresh={onRefresh} onPracticeQueued={onPracticeQueued} onViewPractice={onViewPractice}
          isLast={position === round.length - 1} onSave={(schedule) => {
            const rating = schedule.last_rating;
            if (rating) setResults((list) => [...list, rating]);
            onSave(schedule);
          }} />
      ) : (
        <div className="asset-study-turn">
          <h3 ref={summary} tabIndex={-1}>这张卡已更新</h3>
          <p>返回专题可以查看当前可复习的卡片。</p>
          <button type="button" className="primary-button strong-action" onClick={() => next()}>{position === round.length - 1 ? "结束本轮" : "下一张"}</button>
        </div>
      )}
    </Modal>
  );
}
