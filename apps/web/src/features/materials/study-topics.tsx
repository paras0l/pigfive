"use client";

import { useEffect, useId, useState } from "react";

import { learnerRequest } from "../../shared/api/api-client";

type TopicSource = {
  ref: string;
  title: string;
  quote: string;
  uri: string | null;
};

type TopicPage = {
  topic_key: string;
  title: string;
  summary_kind: "updating" | "synthesis" | "extractive";
  points: { text: string; refs: string[] }[];
  sources: TopicSource[];
  source_count: number;
};

function TopicDetails({ page }: { page: TopicPage }) {
  const id = useId();
  const sourceId = (ref: string) => `${id}-${ref}`;
  const numbers = new Map(page.sources.map((source, index) => [source.ref, index + 1]));

  return (
    <details>
      <summary>{page.title}</summary>
      {page.summary_kind === "updating" && <p role="status">专题正在更新，可先查看来源摘录。</p>}
      {page.summary_kind === "synthesis" && (
        <ul>
          {page.points.map((point, index) => (
            <li key={index}>
              {point.text}{" "}
              {point.refs.map((ref) => (
                <a key={ref} href={`#${sourceId(ref)}`}>[来源 {numbers.get(ref)}] </a>
              ))}
            </li>
          ))}
        </ul>
      )}
      <p>
        {page.source_count > page.sources.length
          ? `显示 ${page.sources.length} / ${page.source_count} 条摘录`
          : "来源摘录"}
      </p>
      <ol>
        {page.sources.map((source) => (
          <li id={sourceId(source.ref)} key={source.ref}>
            {source.uri?.startsWith("obsidian://open?") ? (
              <a href={source.uri}>{source.title}</a>
            ) : (
              <strong>{source.title}</strong>
            )}
            <blockquote>{source.quote}</blockquote>
          </li>
        ))}
      </ol>
    </details>
  );
}

export function StudyTopics() {
  const [open, setOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const [pages, setPages] = useState<TopicPage[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    async function load() {
      try {
        const data = await learnerRequest<TopicPage[]>("/v1/assets/study-topics", {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setPages(data);
        setFailed(false);
        const updating = data.some((page) => page.summary_kind === "updating");
        timer = setTimeout(load, updating ? 5000 : 30000);
      } catch {
        if (!controller.signal.aborted) {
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
  }, [open, revision]);

  return (
    <details
      className="asset-study-topics"
      onToggle={(event) => {
        const expanded = event.currentTarget.open;
        setOpen(expanded);
        if (!expanded) {
          setPages(null);
          setFailed(false);
        }
      }}
    >
      <summary>笔记专题</summary>
      {failed && (
        <p role="status">
          专题暂时无法读取。{" "}
          <button type="button" className="quiet-button" onClick={() => setRevision((value) => value + 1)}>
            重试
          </button>
        </p>
      )}
      {!failed && pages === null && <p role="status">正在读取专题…</p>}
      {pages?.length === 0 && <p>已授权笔记整理完成后，专题会出现在这里。</p>}
      {pages?.map((page) => <TopicDetails key={page.topic_key} page={page} />)}
    </details>
  );
}
