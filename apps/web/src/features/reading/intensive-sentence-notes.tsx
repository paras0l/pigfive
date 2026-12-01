"use client";

import { ArrowsInIcon } from "@phosphor-icons/react/dist/ssr/ArrowsIn";
import { ArrowsOutIcon } from "@phosphor-icons/react/dist/ssr/ArrowsOut";
import { CaretRightIcon } from "@phosphor-icons/react/dist/ssr/CaretRight";
import { useEffect, useRef, useState } from "react";

import { LearnerApiError } from "../../shared/api/api-client";
import type { SentenceNoteBranch, SentenceNotesView, TextSelection } from "../../shared/api/contracts";
import { createSentenceMindMap } from "../../shared/api/task-api";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";
import styles from "./intensive-reading-feedback.module.css";

const conversionLabels = {
  pending: "正在转换…",
  ready: "转换完成",
  failed: "转换失败",
  disabled: "已在控制舱停用",
  missing: "暂无可转换的知识笔记，请重新核对本句。",
};

export function IntensiveSentenceNotes({
  notes,
  sentence,
  taskId,
  analysisId,
}: {
  notes: SentenceNotesView | null;
  sentence: TextSelection;
  taskId: string;
  analysisId: string;
}) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    attempt: number;
    status: Exclude<keyof typeof conversionLabels, "pending">;
    notes?: SentenceNotesView;
    tool?: string;
    html?: string | null;
    elapsed_ms?: number | null;
  } | null>(null);
  const [mapOpen, setMapOpen] = useState(false);
  const statusRef = useRef<HTMLDivElement>(null);
  const current = result?.attempt === attempt ? result : null;
  const status = current?.status ?? "pending";
  const availableNotes = notes ?? result?.notes;

  useEffect(() => {
    const controller = new AbortController();
    void createSentenceMindMap(taskId, analysisId, sentence, controller.signal).then(
      (response) => {
        if (!controller.signal.aborted) setResult({ attempt, ...response });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const missing = error instanceof LearnerApiError && error.detail === "sentence_notes_not_found";
        setResult((previous) => ({ attempt, notes: previous?.notes, status: missing ? "missing" : "failed" }));
      },
    );
    return () => controller.abort();
  }, [analysisId, taskId, sentence, attempt]);

  return (
    <section className={styles.sentenceStudy} aria-label="句子知识笔记和思维导图">
      {availableNotes ? <SentenceNotes notes={availableNotes} /> : null}
      {availableNotes ? (
        <details className={styles.sentenceDisclosure} onToggle={(event) => setMapOpen(event.currentTarget.open)}>
          <summary><CaretRightIcon size={16} aria-hidden="true" />思维导图</summary>
          {mapOpen && current?.status === "ready" && current.html ? (
            <SentenceMindMap html={current.html} />
          ) : null}
        </details>
      ) : null}
      <div className={styles.sentenceMapStatus}>
        <div role="status" ref={statusRef} tabIndex={-1}>
          <span>{conversionLabels[status]}</span>
          <AiElapsed milliseconds={current?.elapsed_ms} />
          <span className={styles.sentenceMapTool}>MCP · <code>{current?.tool ?? "markdown_to_mindmap"}</code></span>
        </div>
        {status === "failed" || status === "disabled" ? (
          <button
            type="button"
            className={`quiet-button ${styles.sentenceStudyButton}`}
            onClick={() => {
              statusRef.current?.focus();
              setAttempt((previous) => previous + 1);
            }}
          >
            重试生成思维导图
          </button>
        ) : null}
      </div>
    </section>
  );
}

function SentenceMindMap({ html }: { html: string }) {
  const viewer = useRef<HTMLDivElement>(null);
  const fullscreenButton = useRef<HTMLButtonElement>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [enlarged, setEnlarged] = useState(false);

  useEffect(() => {
    const target = viewer.current;
    if (!target) return;
    const syncFullscreen = () => {
      const active = document.fullscreenElement === target;
      setFullscreen(active);
      if (!active) fullscreenButton.current?.focus({ preventScroll: true });
    };
    target.addEventListener("fullscreenchange", syncFullscreen);
    return () => target.removeEventListener("fullscreenchange", syncFullscreen);
  }, []);

  async function toggleFullscreen() {
    const target = viewer.current;
    if (!target) return;
    if (document.fullscreenElement === target) {
      await document.exitFullscreen().catch(() => {});
      return;
    }
    if (document.fullscreenEnabled && target.requestFullscreen) {
      try {
        await target.requestFullscreen();
        return;
      } catch {
        // The browser can reject fullscreen, for example when this page is embedded.
      }
    }
    fullscreenButton.current?.focus();
    setEnlarged(true);
  }

  return (
    <>
      <div className={styles.sentenceMapViewer} ref={viewer}>
        <div className={styles.sentenceMapActions}>
          <button
            type="button"
            className={`quiet-button ${styles.sentenceStudyButton}`}
            ref={fullscreenButton}
            onClick={toggleFullscreen}
          >
            {fullscreen ? <ArrowsInIcon size={16} aria-hidden="true" /> : <ArrowsOutIcon size={16} aria-hidden="true" />}
            {fullscreen ? "退出全屏" : "全屏查看"}
          </button>
        </div>
        <MindMapFrame html={html} />
      </div>
      {enlarged ? (
        <Modal
          className={styles.sentenceMapDialog}
          aria-label="思维导图"
          onDismiss={() => setEnlarged(false)}
          fromTrigger={false}
        >
          <div className={styles.sentenceMapActions}>
            <button
              type="button"
              className={`quiet-button ${styles.sentenceStudyButton}`}
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              <ArrowsInIcon size={16} aria-hidden="true" />关闭放大视图
            </button>
          </div>
          <MindMapFrame html={html} />
        </Modal>
      ) : null}
    </>
  );
}

function MindMapFrame({ html }: { html: string }) {
  return (
    <iframe
      className={styles.sentenceMindMap}
      title="句子知识笔记思维导图"
      sandbox="allow-scripts allow-downloads"
      referrerPolicy="no-referrer"
      srcDoc={html}
    />
  );
}

function SentenceNotes({ notes }: { notes: SentenceNotesView }) {
  return (
    <details className={styles.sentenceDisclosure}>
      <summary><CaretRightIcon size={16} aria-hidden="true" />句子知识笔记</summary>
      <div className={styles.sentenceNotes}>
        <h3>原句</h3>
        <p lang="en">{notes.original}</p>
        {notes.reference_translation ? (
          <>
            <h3>参考译文</h3>
            <p>{notes.reference_translation}</p>
          </>
        ) : null}
        <h3>结构拆解</h3>
        <SentenceNoteBranches branches={notes.structure} />
        {notes.grammar_points.length ? (
          <>
            <h3>语法难点</h3>
            <SentenceNoteBranches branches={notes.grammar_points} />
          </>
        ) : null}
      </div>
    </details>
  );
}

function SentenceNoteBranches({ branches }: { branches: SentenceNoteBranch[] }) {
  return (
    <ul className={styles.noteBranches}>
      {branches.map((branch, index) => (
        <li key={`${branch.label}:${index}`}>
          <strong>{branch.label}</strong>
          {branch.text_quote ? <p lang="en">{branch.text_quote}</p> : null}
          <p>{branch.explanation}</p>
          {branch.children.length > 0 ? <SentenceNoteBranches branches={branch.children} /> : null}
        </li>
      ))}
    </ul>
  );
}
