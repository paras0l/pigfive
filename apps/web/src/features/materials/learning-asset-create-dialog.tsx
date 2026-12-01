"use client";

import { X } from "@phosphor-icons/react";
import { type FormEvent, useEffect, useRef } from "react";

import { extractVocabularyWords, LearnerApiError } from "../../shared/api/api";
import { HintButton } from "../../shared/ui/control-hint";
import { dismissModalFrom, Modal } from "../../shared/ui/modal";
import { Select } from "../../shared/ui/select";
import type {
  LearningAsset,
  LearningAssetInput,
  LearningAssetKind,
  VocabularyImportResult,
} from "./learning-assets-storage";
import type { useLearningAssetDraft } from "./use-material-drafts";

const WORD_LIMIT = 100;
const PASTED_TEXT_LIMIT = 20_000;

export function LearningAssetCreateDialog({
  assetDraft,
  kindMeta,
  assetsPending,
  onAdd,
  onImportVocabulary,
  onDismiss,
  onCreated,
}: {
  assetDraft: ReturnType<typeof useLearningAssetDraft>;
  kindMeta: Record<LearningAssetKind, { label: string }>;
  assetsPending: boolean;
  onAdd: (input: LearningAssetInput) => Promise<LearningAsset>;
  onImportVocabulary: (words: string[]) => Promise<VocabularyImportResult>;
  onDismiss: () => void;
  onCreated: (notice: string) => void;
}) {
  const {
    tags: [tagInput, setTagInput],
    pending: [pending, setPending],
    error: [error, setError],
    mode: [mode, setMode],
    vocabularySource: [source, setSource],
    vocabularyPreview: [preview, setPreview],
    fields: [draft, setDraft],
    submittingRef,
  } = assetDraft;
  const titleRef = useRef<HTMLInputElement>(null);
  const vocabularyRef = useRef<HTMLTextAreaElement>(null);
  const batch = mode === "vocabulary";
  const reviewing = preview !== null;
  const extracting = batch && !reviewing;
  const saving = pending && !extracting;
  const waitingForAssets = assetsPending && !extracting;
  const words = preview?.split(/[\s,，、;；]+/u).filter(Boolean) ?? [];

  useEffect(() => {
    if (batch) vocabularyRef.current?.focus();
    else titleRef.current?.focus();
  }, [batch, reviewing]);

  const changeMode = (next: typeof mode) => {
    setMode(next);
    setError(null);
  };

  const editPreview = (value: string | null) => {
    setPreview(value);
    setError(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submittingRef.current || waitingForAssets) return;
    const title = draft.title.trim();
    const tags = tagInput.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean);
    if (batch) {
      if (reviewing && (!words.length || words.length > WORD_LIMIT)) {
        setError({
          message: words.length ? `每次最多导入 ${WORD_LIMIT} 个单词。` : "请填写至少一个单词。",
          invalidVocabulary: true,
        });
        vocabularyRef.current?.focus();
        return;
      }
      if (extracting && (!source.trim() || source.length > PASTED_TEXT_LIMIT)) {
        setError({
          message: source.trim() ? "原文超过 20,000 字符，请分批提取。" : "请粘贴词表或背词笔记。",
          invalidVocabulary: true,
        });
        vocabularyRef.current?.focus();
        return;
      }
    } else if (!title || tags.length > 12) {
      setError({ message: !title ? "请输入资产标题。" : "最多可添加 12 个标签，请删除多余的标签。" });
      return;
    }

    submittingRef.current = true;
    setPending(true);
    setError(null);
    let notice = "";
    try {
      if (extracting) {
        const candidates = await extractVocabularyWords(source);
        if (candidates.length) setPreview(candidates.join("\n"));
        else setError({ message: "没找到明确的目标单词。可以补充原文，或手动填写词表。" });
      } else if (batch) {
        const result = await onImportVocabulary(words);
        setSource("");
        setPreview(null);
        notice = `已导入 ${result.items.length} 个单词${result.skippedCount ? `，跳过 ${result.skippedCount} 个重复词` : ""}。`;
      } else {
        const asset = await onAdd({ ...draft, title, tags });
        setDraft((current) => ({ ...current, title: "", sourceTitle: "" }));
        setTagInput("");
        notice = `已创建「${asset.title}」。`;
      }
    } catch (reason) {
      const fallback = extracting
        ? "暂时无法提取单词，可以重试或手动填写词表。"
        : batch ? "暂时无法导入单词。已保留词表，可以重试。"
        : "暂时无法创建索引。已保留你填写的内容，可以重试。";
      if (reason instanceof LearnerApiError && reason.detail === "vocabulary_import_too_many_words") {
        setError({ message: `识别到超过 ${WORD_LIMIT} 个单词，请分批导入。`, invalidVocabulary: true });
        vocabularyRef.current?.focus();
      } else if (reason instanceof LearnerApiError && reason.detail === "vocabulary_import_word_invalid") {
        setError({ message: "词表只能包含英文单词。请删除释义和其他内容后再导入。", invalidVocabulary: true });
        vocabularyRef.current?.focus();
      } else {
        setError({ message: reason instanceof LearnerApiError && (!batch || reason.code !== "UNKNOWN") ? reason.message : fallback });
      }
    } finally {
      submittingRef.current = false;
      setPending(false);
    }
    if (notice) onCreated(notice);
  };

  return (
    <Modal
      id="asset-add-dialog"
      className="asset-add-dialog"
      aria-labelledby="asset-add-title"
      initialFocus={batch ? "#asset-add-vocabulary" : "#asset-add-asset-title"}
      dismissDisabled={saving}
      onDismiss={onDismiss}
    >
      <header>
        <h1 id="asset-add-title">新增学习资产</h1>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭新增资产"
          disabled={saving}
          onClick={(event) => dismissModalFrom(event.currentTarget)}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <div className="asset-add-modes" role="group" aria-label="新增方式">
        <button type="button" className="quiet-button" aria-pressed={!batch} disabled={pending} onClick={() => changeMode("single")}>
          单条新增
        </button>
        <button type="button" className="quiet-button" aria-pressed={batch} disabled={pending} onClick={() => changeMode("vocabulary")}>
          批量导入单词
        </button>
      </div>
      <form className="asset-add-form" method="post" aria-labelledby="asset-add-title" aria-busy={pending} onSubmit={(event) => void submit(event)}>
        {batch ? (
          <div className="asset-vocabulary-field">
            <label htmlFor="asset-add-vocabulary">{reviewing ? "待导入单词" : "词表或背词笔记"}</label>
            <p id="asset-vocabulary-help">
              {reviewing
                ? `当前 ${words.length} 个。可增删或改正，每行一个，最多 ${WORD_LIMIT} 个。`
                : "粘贴最近背过的词表或整段笔记，包含释义和例句也可以。"}
            </p>
            <textarea
              id="asset-add-vocabulary"
              ref={vocabularyRef}
              name={reviewing ? "words" : "text"}
              required
              readOnly={pending}
              spellCheck={false}
              autoCorrect="off"
              autoCapitalize="none"
              rows={8}
              aria-invalid={error?.invalidVocabulary === true}
              aria-describedby={error ? "asset-vocabulary-help asset-add-error" : "asset-vocabulary-help"}
              value={preview ?? source}
              onChange={(event) => {
                if (reviewing) setPreview(event.target.value);
                else setSource(event.target.value);
                setError(null);
              }}
              placeholder={reviewing ? "resilient\nadapt" : "今天背了 resilient（有韧性的）和 adapt（适应）。"}
            />
          </div>
        ) : (
          <fieldset className="asset-form-grid" disabled={pending}>
            <div className="asset-form-field">
              <span>分类</span>
              <Select
                aria-label="资产分类"
                value={draft.kind}
                onChange={(event) => setDraft((current) => ({ ...current, kind: event.target.value as LearningAssetKind }))}
              >
                {Object.entries(kindMeta).map(([value, meta]) => <option value={value} key={value}>{meta.label}</option>)}
              </Select>
            </div>
            <label className="pigfive-floating-field">
              <span className="floating-label">标题</span>
              <input
                id="asset-add-asset-title"
                name="title"
                ref={titleRef}
                required
                maxLength={240}
                value={draft.title}
                onChange={(event) => setDraft((current) => ({ ...current, title: event.target.value }))}
                placeholder="例如：转折后优先找作者判断"
              />
            </label>
            <label className="pigfive-floating-field">
              <span className="floating-label">索引标签</span>
              <input name="tags" value={tagInput} onChange={(event) => setTagInput(event.target.value)} placeholder="可选，用逗号分隔" />
            </label>
            <label className="pigfive-floating-field">
              <span className="floating-label">来源</span>
              <input
                name="source_title"
                value={draft.sourceTitle ?? ""}
                maxLength={240}
                onChange={(event) => setDraft((current) => ({ ...current, sourceTitle: event.target.value }))}
                placeholder="可选：文章或训练名称"
              />
            </label>
          </fieldset>
        )}
        {error ? <p id="asset-add-error" className="asset-add-error" role="alert">{error.message}</p> : null}
        <footer>
          {batch ? (
            <>
              <button type="button" className="quiet-button" disabled={pending} onClick={() => editPreview(reviewing ? null : "")}>
                {reviewing ? "返回原文" : "手动填写词表"}
              </button>
              <button type="submit" className="primary-button strong-action" disabled={pending || waitingForAssets}>
                {pending ? (reviewing ? "正在导入…" : "正在提取…")
                  : waitingForAssets ? "等待列表读取…" : reviewing ? "确认导入" : "提取单词"}
              </button>
            </>
          ) : (
            <HintButton hint="创建后可以在 Obsidian 中补充笔记正文。" type="submit" className="primary-button" disabled={pending || waitingForAssets}>
              {pending ? "正在创建…" : waitingForAssets ? "等待列表读取…" : "创建索引"}
            </HintButton>
          )}
        </footer>
      </form>
    </Modal>
  );
}
