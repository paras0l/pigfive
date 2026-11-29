"use client";

import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ArrowLeft, Check, SlidersHorizontal, X } from "@phosphor-icons/react";

import {
  addComponentMark,
  applyComponentStyle,
  COMPONENT_STYLE_LABELS,
  componentStyleOwner,
  type ComponentMarkStyle,
  type ComponentStyleMap,
  type IntensiveReadingSession,
  type SentenceComponentMark,
  type SentenceComponentRole,
  SENTENCE_COMPONENT_LABELS,
} from "./intensive-reading";
import { Select } from "../../shared/ui/select";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";

interface MarkDraft {
  start: number;
  end: number;
  textQuote: string;
}

interface PendingStyleChange {
  role: SentenceComponentRole;
  style: ComponentMarkStyle;
  owner: SentenceComponentRole;
}

interface PendingMarkReplacement {
  next: SentenceComponentMark;
  replaced: SentenceComponentMark[];
}

export function IntensiveComponentMarking({
  session,
  onExit,
  onMarksChange,
  onStylesChange,
  answer,
}: {
  session: IntensiveReadingSession;
  onExit: () => void;
  onMarksChange: (marks: SentenceComponentMark[]) => void;
  onStylesChange: (styles: ComponentStyleMap) => void;
  answer: ReactNode;
}) {
  const sentenceRef = useRef<HTMLParagraphElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [markDraft, setMarkDraft] = useState<MarkDraft | null>(null);
  const [pendingReplacement, setPendingReplacement] = useState<PendingMarkReplacement | null>(null);
  const [pendingStyle, setPendingStyle] = useState<PendingStyleChange | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [resetConfirmationOpen, setResetConfirmationOpen] = useState(false);
  const markingEnabled = session.phase !== "analyzing";

  useEffect(() => {
    titleRef.current?.focus({ preventScroll: true });
  }, [session.id]);

  const captureSelection = () => {
    if (!markingEnabled || !sentenceRef.current) return;
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) return;
    const range = selection.getRangeAt(0);
    if (!sentenceRef.current.contains(range.commonAncestorContainer)) return;
    const prefix = range.cloneRange();
    prefix.selectNodeContents(sentenceRef.current);
    prefix.setEnd(range.startContainer, range.startOffset);
    const start = prefix.toString().length;
    const textQuote = range.toString();
    if (!textQuote.trim()) return;
    setMarkDraft({ start, end: start + textQuote.length, textQuote });
  };

  const chooseRole = (role: SentenceComponentRole) => {
    if (!markDraft) return;
    const next: SentenceComponentMark = {
      id: `${session.id}-mark-${role}-${markDraft.start}-${markDraft.end}`,
      role,
      ...markDraft,
    };
    const result = addComponentMark(session.sentence.textQuote, session.marks, next);
    if (result.replaced.length > 0) {
      setPendingReplacement({ next, replaced: result.replaced });
      return;
    }
    onMarksChange(result.marks);
    setMarkDraft(null);
    window.getSelection()?.removeAllRanges();
  };

  const requestStyleChange = (role: SentenceComponentRole, style: ComponentMarkStyle) => {
    const owner = componentStyleOwner(session.styles, style, role);
    if (owner) {
      setPendingStyle({ role, style, owner });
      return;
    }
    onStylesChange(applyComponentStyle(session.styles, role, style));
  };

  return (
    <>
      <header>
        <button type="button" className="quiet-button" onClick={onExit}>
          <ArrowLeft size={17} /> 返回全文
        </button>
        <div>
          <p className="step-label">语境实验室 · 整句精读</p>
          <h2 ref={titleRef} id="intensive-reading-title" tabIndex={-1}>
            第 {session.paragraphNumber} 段 · 先自己拆，再核对
          </h2>
        </div>
        <button
          type="button"
          className="quiet-button component-display-settings-trigger"
          aria-haspopup="dialog"
          onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true });
            setSettingsOpen(true);
          }}
        >
          <SlidersHorizontal size={17} /> 标记显示设置
        </button>
      </header>

      <div className="intensive-sentence-stage">
        <p
          ref={sentenceRef}
          className="intensive-sentence"
          lang="en"
          data-intensive-sentence
          onMouseUp={captureSelection}
          onKeyUp={captureSelection}
          tabIndex={0}
          aria-label="当前精读完整句"
        >
          <MarkedSentence
            sentence={session.sentence.textQuote}
            marks={session.marks}
            styles={session.styles}
          />
        </p>
        {session.sentence.usedParagraphFallback ? (
          <small role="status">未识别到可靠句界，本次使用完整段落。</small>
        ) : null}
        {markingEnabled ? (
          <p className="intensive-stage-hint">
            选中句中范围，再选择成分；标错时可移除单项或全部重新标记。
          </p>
        ) : null}
        {answer}
      </div>

      {markDraft ? (
        <div className="component-role-picker" role="toolbar" aria-label="选择句子成分">
          <strong>“{markDraft.textQuote}”是：</strong>
          {(Object.keys(SENTENCE_COMPONENT_LABELS) as SentenceComponentRole[]).map((role) => (
            <button
              key={role}
              type="button"
              aria-haspopup="dialog"
              onClick={(event) => {
                event.currentTarget.focus({ preventScroll: true });
                chooseRole(role);
              }}
            >
              {SENTENCE_COMPONENT_LABELS[role]}
            </button>
          ))}
          <button type="button" onClick={() => setMarkDraft(null)}>
            取消
          </button>
        </div>
      ) : null}

      {pendingReplacement ? (
        <Modal
          className="component-conflict-dialog"
          role="alertdialog"
          aria-labelledby="component-overlap-title"
          aria-describedby="component-overlap-description"
          onDismiss={() => setPendingReplacement(null)}
        >
          <h1 id="component-overlap-title">这个范围与已有标记重叠</h1>
          <p id="component-overlap-description">
            确认后将用{SENTENCE_COMPONENT_LABELS[pendingReplacement.next.role]}
            替换
            {pendingReplacement.replaced
              .map((mark) => SENTENCE_COMPONENT_LABELS[mark.role])
              .join("、")}
            。
          </p>
          <div>
            <button
              type="button"
              className="quiet-button"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              保留原标记
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={(event) => dismissModalFrom(event.currentTarget, () => {
                const result = addComponentMark(
                  session.sentence.textQuote,
                  session.marks,
                  pendingReplacement.next,
                );
                onMarksChange(result.marks);
                setMarkDraft(null);
                window.getSelection()?.removeAllRanges();
                window.requestAnimationFrame(() => sentenceRef.current?.focus());
              })}
            >
              确认替换
            </button>
          </div>
        </Modal>
      ) : null}

      {settingsOpen ? (
        <Modal
          className="component-display-settings-dialog"
          aria-labelledby="component-display-settings-title"
          onDismiss={() => setSettingsOpen(false)}
        >
          <header>
            <div>
              <p className="step-label">整句精读</p>
              <h1 id="component-display-settings-title">标记显示设置</h1>
            </div>
            <button
              type="button"
              data-ui-anchor="modal-close"
              aria-label="关闭标记显示设置"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          <p>每种非空样式只归属一个成分；占用冲突会在确认后替换。</p>
          <div className="component-style-grid">
            {(Object.keys(SENTENCE_COMPONENT_LABELS) as SentenceComponentRole[]).map((role) => (
              <div className="component-style-field" key={role}>
                <span>{SENTENCE_COMPONENT_LABELS[role]}</span>
                <Select
                  id={`component-style-${role}`}
                  aria-label={`${SENTENCE_COMPONENT_LABELS[role]}标记样式`}
                  value={session.styles[role]}
                  onChange={(event) => {
                    document.getElementById(`component-style-${role}`)?.focus();
                    requestStyleChange(role, event.target.value as ComponentMarkStyle);
                  }}
                >
                  {(Object.keys(COMPONENT_STYLE_LABELS) as ComponentMarkStyle[]).map((style) => (
                    <option key={style} value={style}>
                      {COMPONENT_STYLE_LABELS[style]}
                    </option>
                  ))}
                </Select>
              </div>
            ))}
          </div>
        </Modal>
      ) : null}

      {pendingStyle ? (
        <Modal
          className="component-conflict-dialog"
          role="alertdialog"
          aria-labelledby="component-style-conflict-title"
          aria-describedby="component-style-conflict-description"
          onDismiss={() => setPendingStyle(null)}
        >
          <h1 id="component-style-conflict-title">{COMPONENT_STYLE_LABELS[pendingStyle.style]}已被占用</h1>
          <p id="component-style-conflict-description">
            {COMPONENT_STYLE_LABELS[pendingStyle.style]}当前用于
            {SENTENCE_COMPONENT_LABELS[pendingStyle.owner]}。替换后，
            {SENTENCE_COMPONENT_LABELS[pendingStyle.owner]}将改为“不显示线型”。
          </p>
          <div>
            <button
              type="button"
              className="quiet-button"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              取消
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={(event) => dismissModalFrom(event.currentTarget, () => {
                onStylesChange(
                  applyComponentStyle(session.styles, pendingStyle.role, pendingStyle.style),
                );
              })}
            >
              <Check size={16} /> 确认替换
            </button>
          </div>
        </Modal>
      ) : null}

      {resetConfirmationOpen ? (
        <Modal
          className="component-conflict-dialog"
          role="alertdialog"
          aria-labelledby="component-reset-title"
          aria-describedby="component-reset-description"
          onDismiss={() => setResetConfirmationOpen(false)}
        >
          <h1 id="component-reset-title">重新标记全部句子成分？</h1>
          <p id="component-reset-description">现有成分标记和旧分析会清除，已写的整句翻译会保留。</p>
          <div>
            <button
              type="button"
              className="quiet-button"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              取消
            </button>
            <button
              type="button"
              className="secondary-button"
              onClick={(event) => dismissModalFrom(event.currentTarget, () => {
                onMarksChange([]);
                window.requestAnimationFrame(() => sentenceRef.current?.focus());
              })}
            >
              确认重新标记
            </button>
          </div>
        </Modal>
      ) : null}

      {session.marks.length > 0 ? (
        <div className="component-legend" aria-label="我的句子成分标记">
          <div className="component-legend-heading">
            <strong>成分标记</strong>
            <button
              type="button"
              aria-haspopup="dialog"
              onClick={(event) => {
                event.currentTarget.focus({ preventScroll: true });
                setResetConfirmationOpen(true);
              }}
            >
              重新标记全部
            </button>
          </div>
          {session.marks.map((mark) => (
            <div className="component-legend-item" key={mark.id}>
              <span>
                {SENTENCE_COMPONENT_LABELS[mark.role]} · {mark.textQuote}
              </span>
              <button
                type="button"
                aria-label={`移除${SENTENCE_COMPONENT_LABELS[mark.role]}标记：${mark.textQuote}`}
                onClick={() => onMarksChange(session.marks.filter((item) => item.id !== mark.id))}
              >
                移除
              </button>
            </div>
          ))}
        </div>
      ) : null}
    </>
  );
}

function MarkedSentence({
  sentence,
  marks,
  styles,
}: {
  sentence: string;
  marks: SentenceComponentMark[];
  styles: ComponentStyleMap;
}) {
  const nodes: ReactNode[] = [];
  let cursor = 0;
  for (const mark of marks) {
    if (mark.start > cursor) nodes.push(sentence.slice(cursor, mark.start));
    nodes.push(
      <span
        key={mark.id}
        className={`component-mark component-style-${styles[mark.role]}`}
        aria-label={`${SENTENCE_COMPONENT_LABELS[mark.role]}：${mark.textQuote}`}
        data-component-role={mark.role}
      >
        {sentence.slice(mark.start, mark.end)}
      </span>,
    );
    cursor = mark.end;
  }
  if (cursor < sentence.length) nodes.push(sentence.slice(cursor));
  return nodes;
}
