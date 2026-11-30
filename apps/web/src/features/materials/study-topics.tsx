"use client";

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";

import { learnerRequest } from "../../shared/api/api-client";
import { ListPagination } from "../../shared/ui/list-pagination";
import { openModalFrom } from "../../shared/ui/modal";

import { StudyExample, TopicSources } from "./study-topic-evidence";
import { ReviewDate, StudyTopicRound } from "./study-topic-round";
import type { ReviewSchedule, StudyCard, TopicPage } from "./study-topic-types";
import "./study-topics.css";

const REVIEW_PAGE_SIZE = 4;
const ROUND_SIZE = 8;

function cardsForPages(pages: TopicPage[] | null): Map<string, StudyCard> {
  const cards = new Map<string, StudyCard>();
  for (const page of pages ?? []) {
    const sources = new Map(page.sources.map((source) => [source.ref, source]));
    for (const item of page.review_items ?? []) {
      for (const example of item.examples) {
        const review = example.review;
        if (review) cards.set(review.card_id, {
          topicKey: page.topic_key, topicTitle: page.title, item, example, review, sources,
        });
      }
    }
  }
  return cards;
}

function queuePriority(card: StudyCard) {
  if (card.review.state === "due") return card.review.last_rating === "again" ? 0 : 1;
  if (card.example.records.some((record) => record.label === "我的记录")) return 2;
  return 3;
}

function byReviewTime(a: StudyCard, b: StudyCard) {
  return (a.review.due_at ? Date.parse(a.review.due_at) : 0) - (b.review.due_at ? Date.parse(b.review.due_at) : 0);
}

type StartReview = (cards: StudyCard[], trigger: HTMLButtonElement) => void;

function ReviewQueue({ cards, start, headingRef }: {
  cards: Map<string, StudyCard>;
  start: StartReview;
  headingRef: RefObject<HTMLHeadingElement | null>;
}) {
  const headingId = useId();
  const available = [...cards.values()].filter((card) => card.review.state !== "scheduled")
    .sort((a, b) => queuePriority(a) - queuePriority(b) || byReviewTime(a, b));
  const nextDue = available.length === 0
    ? [...cards.values()].sort(byReviewTime)[0]?.review.due_at
    : null;
  const due = available.filter((card) => card.review.state === "due").length;
  const fresh = available.length - due;

  return (
    <section className="study-queue" aria-labelledby={headingId}>
      <div>
        <h2 id={headingId} ref={headingRef} tabIndex={-1}>待复习</h2>
        {available.length > 0 ? (
          <p>{[due ? `${due} 张到期` : "", fresh ? `${fresh} 张新卡` : ""].filter(Boolean).join(" · ")}</p>
        ) : nextDue ? (
          <p>下一张在 <ReviewDate dueAt={nextDue} /> 到期。</p>
        ) : <p>还没有可复习的卡片。</p>}
      </div>
      {available.length > 0 ? (
        <button type="button" aria-haspopup="dialog" className="primary-button strong-action"
          onClick={(event) => start(available.slice(0, ROUND_SIZE), event.currentTarget)}>
          {available.length > ROUND_SIZE ? `开始复习 · ${ROUND_SIZE} 张` : "开始复习"}
        </button>
      ) : null}
    </section>
  );
}
function TopicSynthesis({ page }: { page: TopicPage }) {
  const id = useId();
  const evidenceDetails = useRef<HTMLDetailsElement>(null);
  const referenced = new Set(page.points.flatMap((point) => point.refs));
  const evidence = page.sources.filter((source) => referenced.has(source.ref));
  const numbers = new Map(evidence.map((source, index) => [source.ref, index + 1]));

  return (
    <details className="asset-study-topic-evidence">
      <summary>跨笔记小结</summary>
      <ul className="asset-study-topic-points">
        {page.points.map((point, index) => (
          <li key={index}>
            {point.text}{" "}
            {point.refs.map((ref) => numbers.has(ref) ? (
              <a key={ref} href={`#${id}-${ref}`} onClick={() => {
                if (evidenceDetails.current) evidenceDetails.current.open = true;
              }}>[来源 {numbers.get(ref)}]</a>
            ) : null)}
          </li>
        ))}
      </ul>
      {evidence.length > 0 ? (
        <details ref={evidenceDetails} className="asset-study-topic-evidence">
          <summary>查看小结的来源</summary>
          <TopicSources sources={evidence} anchorPrefix={id} />
        </details>
      ) : null}
    </details>
  );
}

function TopicReading({ page, cards, start, paneId, headingRef }: {
  page: TopicPage;
  cards: Map<string, StudyCard>;
  start: StartReview;
  paneId: string;
  headingRef: RefObject<HTMLHeadingElement | null>;
}) {
  const [search, setSearch] = useState("");
  const [requestedPage, setRequestedPage] = useState(1);
  const id = useId();
  const items = page.review_items ?? [];
  const query = search.trim().toLowerCase();
  const filtered = query ? items.filter((item) => item.title.toLowerCase().includes(query)) : items;
  const totalPages = Math.ceil(filtered.length / REVIEW_PAGE_SIZE);
  const index = Math.min(requestedPage, Math.max(1, totalPages));
  const visible = filtered.slice((index - 1) * REVIEW_PAGE_SIZE, index * REVIEW_PAGE_SIZE);
  const sources = new Map(page.sources.map((source) => [source.ref, source]));
  const hasSynthesis = page.summary_kind === "synthesis" && page.points.length > 0;

  return (
    <section className="study-topic-reading" id={paneId} aria-labelledby={`${id}-heading`}>
      <header className="study-topic-heading">
        <h2 id={`${id}-heading`} ref={headingRef} tabIndex={-1}>{page.title}</h2>
        {items.length > 0 ? <p>{items.length} 个条目</p> : null}
      </header>
      {hasSynthesis ? <TopicSynthesis page={page} /> : null}
      {!hasSynthesis && items.length === 0 && page.sources.length > 0 ? (
        <details className="asset-study-topic-evidence">
          <summary>查看来源</summary>
          <TopicSources sources={page.sources} />
        </details>
      ) : null}
      {items.length > REVIEW_PAGE_SIZE ? (
        <search className="asset-study-topic-search" aria-label={`${page.title}条目搜索`}>
          <label htmlFor={id}>查找本专题条目</label>
          <input id={id} type="search" value={search} onChange={(event) => {
            setSearch(event.currentTarget.value);
            setRequestedPage(1);
          }} />
        </search>
      ) : null}
      {visible.length > 0 ? (
        <ul className="asset-study-review-list" aria-label="复习条目" role="list">
          {visible.map((item) => {
            const examples = item.examples.map((example, contextIndex) => {
              const card = example.review ? cards.get(example.review.card_id) : undefined;
              return (
                <div key={example.refs[0]} className="asset-study-browse-example">
                  <StudyExample example={example} sources={sources} isVocabulary={item.kind === "word"} />
                  {card ? (
                    <div className="asset-study-browse-actions">
                      <button type="button" className="quiet-button" aria-haspopup="dialog"
                        aria-label={`复习这一条 · ${item.title}${item.examples.length > 1 ? ` · 语境 ${contextIndex + 1}` : ""}`}
                        onClick={(event) => start([card], event.currentTarget)}>复习这一条</button>
                      {card.review.state === "scheduled" && card.review.due_at ? (
                        <small>下次复习 <ReviewDate dueAt={card.review.due_at} /></small>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              );
            });
            return (
              <li key={item.key} className="asset-study-review-item">
                <h3 lang={item.kind === "word" ? "en" : undefined}>{item.title}</h3>
                {examples[0]}
                {examples.length > 1 ? (
                  <details className="asset-study-topic-evidence study-other-contexts">
                    <summary>其他 {examples.length - 1} 个语境</summary>
                    {examples.slice(1)}
                  </details>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : query ? <p role="status">没有匹配的条目。</p> : null}
      <ListPagination label={`${page.title}复习条目分页`} page={index} totalPages={totalPages} onChange={(next) => {
        setRequestedPage(next);
        headingRef.current?.focus();
      }} />
    </section>
  );
}

export function StudyTopics({ onPracticeQueued, onViewPractice }: {
  onPracticeQueued?: () => void;
  onViewPractice?: (materialId: string) => void;
}) {
  const [revision, setRevision] = useState(0);
  const [pages, setPages] = useState<TopicPage[] | null>(null);
  const [topicKey, setTopicKey] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState<StudyCard[] | null>(null);
  const cards = useMemo(() => cardsForPages(pages), [pages]);
  const readSequence = useRef(0);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const pageTitle = useRef<HTMLHeadingElement>(null);
  const queueTitle = useRef<HTMLHeadingElement>(null);
  const topicTitle = useRef<HTMLHeadingElement>(null);
  const activeTopicButton = useRef<HTMLButtonElement>(null);
  const focusTopicTitle = useRef(false);
  const readingPaneId = useId();
  const topic = pages?.find((page) => page.topic_key === topicKey);

  useLayoutEffect(() => {
    if (focusTopicTitle.current) {
      focusTopicTitle.current = false;
      topicTitle.current?.focus();
    }
  }, [topic?.topic_key]);

  const refresh = () => {
    readSequence.current += 1;
    setRevision((value) => value + 1);
  };

  function start(nextRound: StudyCard[], trigger: HTMLButtonElement) {
    triggerRef.current = trigger;
    openModalFrom(trigger, () => setRound(nextRound));
  }

  function save(schedule: ReviewSchedule) {
    setPages((current) => current?.map((page) => ({
      ...page,
      review_items: page.review_items?.map((item) => ({
        ...item,
        examples: item.examples.map((example) =>
          example.review?.card_id === schedule.card_id && example.review.content_hash === schedule.content_hash &&
          example.review.version < schedule.version ? { ...example, review: schedule } : example),
      })),
    })) ?? null);
    refresh();
  }

  useEffect(() => {
    const controller = new AbortController();
    const reading = readSequence.current;
    let timer: ReturnType<typeof setTimeout>;

    async function load() {
      try {
        const data = await learnerRequest<TopicPage[]>("/v1/assets/study-topics", {
          signal: controller.signal,
        });
        if (controller.signal.aborted || reading !== readSequence.current) return;
        setPages(data);
        setTopicKey((current) => data.some((page) => page.topic_key === current)
          ? current
          : (data.find((page) => page.review_items?.length) ?? data[0])?.topic_key ?? null);
        setFailed(false);
        timer = setTimeout(load, 30_000);
      } catch {
        if (!controller.signal.aborted && reading === readSequence.current) {
          setPages(null);
          setFailed(true);
        }
      }
    }

    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [revision]);

  return (
    <main className="study-topics-page">
      <header className="study-page-heading" data-ui-anchor="workspace-header">
        <h1 className="learning-page-title" ref={pageTitle} tabIndex={-1}>笔记复习</h1>
      </header>
      {failed ? (
        <div className="study-page-notice">
          <p role="status">暂时无法读取笔记。</p>
          <button type="button" className="quiet-button" onClick={() => {
            setFailed(false);
            refresh();
          }}>重试</button>
        </div>
      ) : pages === null ? <p className="study-page-notice" role="status">正在读取笔记…</p> : null}
      {pages?.length === 0 ? <p className="study-page-notice">还没有同步可复习的笔记。</p> : null}
      {pages && topic ? (
        <>
          {cards.size > 0 ? <ReviewQueue cards={cards} start={start} headingRef={queueTitle} /> : null}
          <div className="study-topic-layout">
            <nav className="study-topic-nav" aria-label="专题目录">
              <h2>专题目录</h2>
              <ul role="list">
                {pages.map((page) => (
                  <li key={page.topic_key}>
                    <button
                      type="button"
                      ref={page.topic_key === topic.topic_key ? activeTopicButton : undefined}
                      aria-current={page.topic_key === topic.topic_key ? "true" : undefined}
                      aria-controls={readingPaneId}
                      onClick={() => {
                        if (page.topic_key === topic.topic_key) {
                          topicTitle.current?.focus();
                          return;
                        }
                        focusTopicTitle.current = true;
                        setTopicKey(page.topic_key);
                      }}
                    >
                      <span>{page.title}</span>
                      {page.review_items?.length ? <small>{page.review_items.length} 个条目</small> : null}
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
            <TopicReading key={topic.topic_key} page={topic} cards={cards} start={start}
              paneId={readingPaneId} headingRef={topicTitle} />
            {pages.length > 1 ? (
              <button type="button" className="quiet-button study-topic-return" onClick={() => activeTopicButton.current?.focus()}>
                返回专题目录
              </button>
            ) : null}
          </div>
        </>
      ) : null}
      {round ? <StudyTopicRound initialCards={round} currentCards={cards} onSave={save} onRefresh={refresh}
        onPracticeQueued={onPracticeQueued} onViewPractice={onViewPractice} onDismiss={() => {
        setRound(null);
        if (!triggerRef.current?.isConnected) (queueTitle.current ?? pageTitle.current)?.focus();
      }} /> : null}
    </main>
  );
}
