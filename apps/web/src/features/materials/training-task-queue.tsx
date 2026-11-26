"use client";

import { useEffect, useRef, useState, type ChangeEvent } from "react";

import { BookOpenText, CaretRight, CheckCircle, Clock, GearSix, Plus, Sparkle } from "@phosphor-icons/react";

import type {
  PersonalizedMaterialGenerationInput,
  PersonalizedTrainingMaterial,
} from "../../shared/api/api";
import type {
  MaterialQueueActions,
  MaterialQueueFeedback,
  MaterialQueueLoadState,
} from "./use-training-material-queue";
import { DEFAULT_IMPORT_GOAL, type useArticleImportDraft } from "./use-material-drafts";

interface SystemTrainingTask {
  title: string;
  description: string;
  actionLabel: string;
  statusLabel: string;
}

interface TrainingTaskQueueProps {
  materials: PersonalizedTrainingMaterial[];
  syncedContextCount: number;
  obsidianConfigurationChecked: boolean;
  obsidianConfigured: boolean;
  actions: MaterialQueueActions;
  importDraft: ReturnType<typeof useArticleImportDraft>;
  loadState?: MaterialQueueLoadState;
  isRefreshing?: boolean;
  onRefresh?: () => void;
  systemTask: SystemTrainingTask;
  systemPending?: boolean;
  onConfigureObsidian: () => void;
  onOpenSystemTask: () => void;
  onOpenMaterial: (material: PersonalizedTrainingMaterial) => void;
}

const STATUS_LABEL: Record<PersonalizedTrainingMaterial["status"], string> = {
  requested: "等待生成",
  generating: "正在生成",
  validating: "正在校验",
  awaiting_review: "等待质量审核",
  ready: "可开始阅读",
  in_progress: "进行中",
  completed: "已完成",
  generation_failed: "生成失败",
  rejected: "质量审核未通过",
};

const IMPORTED_STATUS_LABEL: Record<PersonalizedTrainingMaterial["status"], string> = {
  requested: "等待处理",
  generating: "正在处理",
  validating: "正在校验",
  awaiting_review: "等待质量审核",
  ready: "可开始阅读",
  in_progress: "进行中",
  completed: "已完成",
  generation_failed: "处理失败",
  rejected: "质量审核未通过",
};

const IMPORT_BODY_LIMIT = 30_000;
const IMPORT_PARAGRAPH_LIMIT = 5_000;

function importBodyError(content: string): string | null {
  if (!content.trim()) return "请输入文章正文，或选择一个文本文件。";
  if (content.length > IMPORT_BODY_LIMIT) return "正文最多可包含 30,000 个字符。";
  const paragraphs = content.trim().replace(/\r\n?/g, "\n").split(/\n[ \t]*\n/).filter((part) => part.trim());
  if (paragraphs.length < 3 || paragraphs.length > 6) {
    return `当前识别到 ${paragraphs.length} 段，请用空行分成 3–6 段。`;
  }
  if (paragraphs.some((part) => part.trim().length > IMPORT_PARAGRAPH_LIMIT)) {
    return "每段最多可包含 5,000 个字符，请拆分过长的段落。";
  }
  return null;
}

function materialCardId(materialId: string) {
  return `training-material-${materialId}`;
}

function materialActionLabel(material: PersonalizedTrainingMaterial, failed: boolean) {
  const imported = material.source_kind === "imported";
  if (failed) return imported ? "重新处理" : "重新生成";
  if (material.training_eligible) {
    if (material.status === "in_progress") return "继续阅读";
    if (material.status === "completed") return "再次阅读";
    return "选择并开始";
  }
  if (material.start_block_reason === "material_not_ready") return imported ? "处理中" : "生成处理中";
  if (material.start_block_reason === "quality_review_required") return "质量审核中";
  if (material.start_block_reason === "active_training") return "先继续当前阅读";
  return "暂不可开始";
}

function MaterialActionResult({
  feedback,
  queuedMessage,
  materialTitles,
  onView,
}: {
  feedback: MaterialQueueFeedback | undefined;
  queuedMessage: string;
  materialTitles: Map<string, string>;
  onView: (materialId: string) => void;
}) {
  const materialId = feedback?.status === "queued" ? feedback.materialId : null;
  const title = materialId ? materialTitles.get(materialId) : null;
  const message =
    feedback?.status === "failed"
      ? feedback.message
      : feedback?.status === "submitting"
        ? "正在加入训练队列…"
        : feedback?.status === "queued"
          ? queuedMessage
          : "";
  return (
    <div className="training-queue-action-result">
      <p className="action-feedback-status" role="status">
        {message}
      </p>
      {materialId && title ? (
        <button
          type="button"
          className="quiet-button"
          aria-label={`查看这份材料：${title}`}
          onClick={() => onView(materialId)}
        >
          查看这份材料
        </button>
      ) : null}
    </div>
  );
}

function shortDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "刚刚"
    : new Intl.DateTimeFormat("zh-CN", {
        month: "numeric",
        day: "numeric",
      }).format(date);
}

export function TrainingTaskQueue({
  materials,
  syncedContextCount,
  obsidianConfigurationChecked,
  obsidianConfigured,
  actions,
  importDraft,
  loadState = "ready",
  isRefreshing = false,
  onRefresh,
  systemTask,
  systemPending = false,
  onConfigureObsidian,
  onOpenSystemTask,
  onOpenMaterial,
}: TrainingTaskQueueProps) {
  const [goal, setGoal] = useState("");
  const [kinds, setKinds] = useState<PersonalizedMaterialGenerationInput["kinds"]>([]);
  const {
    disclosure: [importOpen, setImportOpen],
    title: [importTitle, setImportTitle],
    content: [importContent, setImportContent],
    goal: [importGoal, setImportGoal],
    fileFeedback: [fileFeedback, setFileFeedback],
    filePending: [isFilePending, setIsFilePending],
    errors: [importErrors, setImportErrors],
    fileReadSequenceRef,
    titleWasEnteredRef,
    draftRevisionRef,
  } = importDraft;
  const [hasRetried, setHasRetried] = useState(false);
  const importTitleRef = useRef<HTMLInputElement>(null);
  const importBodyRef = useRef<HTMLTextAreaElement>(null);
  const [highlightedMaterial, setHighlightedMaterial] = useState<string | null>(null);
  const highlightTimeout = useRef<number | undefined>(undefined);
  const generationPending =
    actions.feedback.generate?.status === "submitting" ||
    actions.feedback.import?.status === "submitting";
  const materialTitles = new Map(materials.map((material) => [material.material_id, material.title]));
  const announcedCards = new Set(
    Object.values(actions.feedback).flatMap((feedback) =>
      feedback?.status === "queued" ? [feedback.materialId] : [],
    ),
  );
  useEffect(() => () => window.clearTimeout(highlightTimeout.current), []);

  async function readArticleFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const request = ++fileReadSequenceRef.current;
    draftRevisionRef.current += 1;
    setIsFilePending(false);
    if (!/\.(txt|md)$/i.test(file.name)) {
      setFileFeedback("请选择 .txt 或 .md 文本文件，也可以直接粘贴正文。");
      return;
    }
    if (file.size > IMPORT_BODY_LIMIT * 4) {
      setFileFeedback("文件内容过长。请截取最多 30,000 个字符后再导入。");
      return;
    }
    setIsFilePending(true);
    setFileFeedback(`正在读取 ${file.name}…`);
    try {
      const content = await file.text();
      if (request !== fileReadSequenceRef.current) return;
      if (!content.trim() || content.length > IMPORT_BODY_LIMIT) {
        setFileFeedback(content.trim() ? "正文超过 30,000 个字符，已保留当前正文。" : "所选文件没有正文，已保留当前正文。");
        return;
      }
      setImportContent(content);
      if (!titleWasEnteredRef.current) setImportTitle(file.name.replace(/\.(txt|md)$/i, "").slice(0, 160));
      setImportErrors({});
      setFileFeedback(`已读取 ${file.name}，提交前可以编辑标题与正文。`);
    } catch {
      if (request === fileReadSequenceRef.current) {
        setFileFeedback("无法读取此文件。请重新选择，或直接粘贴正文。");
      }
    } finally {
      if (request === fileReadSequenceRef.current) setIsFilePending(false);
    }
  }

  async function submitImportedArticle() {
    if (generationPending || isFilePending) return;
    const title = importTitle.trim();
    const titleError = title ? undefined : "请填写文章标题。";
    const contentError = importBodyError(importContent) ?? undefined;
    setImportErrors({ title: titleError, content: contentError });
    if (titleError || contentError) {
      (titleError ? importTitleRef.current : importBodyRef.current)?.focus();
      return;
    }
    const revision = draftRevisionRef.current;
    const imported = await actions.importArticle({ title, content: importContent, goal: importGoal.trim() || DEFAULT_IMPORT_GOAL });
    if (!imported || draftRevisionRef.current !== revision) return;
    titleWasEnteredRef.current = false;
    setImportTitle("");
    setImportContent("");
    setImportGoal("");
    setFileFeedback("");
  }

  function viewMaterial(materialId: string) {
    const card = document.getElementById(materialCardId(materialId));
    if (!card) return;
    card.focus({ preventScroll: true });
    card.scrollIntoView({ block: "nearest", behavior: "instant" });
    setHighlightedMaterial(materialId);
    window.clearTimeout(highlightTimeout.current);
    highlightTimeout.current = window.setTimeout(() => setHighlightedMaterial(null), 1800);
  }
  const toggleKind = (kind: PersonalizedMaterialGenerationInput["kinds"][number]) => {
    setKinds((current) =>
      current.includes(kind) ? current.filter((item) => item !== kind) : [...current, kind],
    );
  };
  return (
    <section className="training-queue" aria-labelledby="training-queue-title">
      <header className="training-queue-heading">
        <div>
          <h2 id="training-queue-title">阅读材料</h2>
          <p>选一篇推荐文章，生成新材料，或导入想读的英文文章。</p>
        </div>
        <div className="training-queue-generate">
          <button
            type="button"
            className="quiet-button training-queue-icon-action"
            aria-disabled={generationPending}
            onClick={() => {
              if (!generationPending) actions.generate({ goal: goal.trim() || "巩固阅读理解", kinds });
            }}
          >
            <Plus size={16} weight="bold" aria-hidden="true" />
            <span>由 AI 生成阅读材料</span>
          </button>
          <MaterialActionResult
            feedback={actions.feedback.generate}
            queuedMessage="生成请求已加入训练队列。"
            materialTitles={materialTitles}
            onView={viewMaterial}
          />
        </div>
      </header>

      <details className="personalized-generation-options">
        <summary className="training-queue-icon-action">
          <CaretRight size={14} weight="bold" aria-hidden="true" />
          <span>定制本次材料</span>
        </summary>
        <label>
          <span>想练习的内容（可选）</span>
          <input
            value={goal}
            maxLength={240}
            onChange={(event) => setGoal(event.target.value)}
            placeholder="例如：巩固让步结构，并练习主旨判断"
          />
        </label>
        {syncedContextCount > 0 ? (
          <fieldset>
            <legend>优先参考的笔记类型</legend>
            {(
              [
                ["vocabulary", "词汇"],
                ["grammar", "语法"],
                ["reading_skill", "阅读"],
                ["writing_expression", "写作句式"],
              ] as const
            ).map(([kind, label]) => (
              <label key={kind}>
                <input
                  type="checkbox"
                  checked={kinds.includes(kind)}
                  onChange={() => toggleKind(kind)}
                />
                {label}
              </label>
            ))}
          </fieldset>
        ) : null}
      </details>

      <details
        className="personalized-generation-options imported-article-options"
        open={importOpen}
        onToggle={(event) => setImportOpen(event.currentTarget.open)}
      >
        <summary className="training-queue-icon-action">
          <CaretRight size={14} weight="bold" aria-hidden="true" />
          <span>导入已有文章</span>
        </summary>
        <p>用你的英文原文生成练习题和标注。材料通过质量审核后即可训练。</p>
        <label>
          <span>选择文本文件（可选）</span>
          <input
            type="file"
            accept=".txt,.md,text/plain,text/markdown"
            onChange={(event) => void readArticleFile(event)}
          />
        </label>
        <p className="action-feedback-status" role="status">{fileFeedback}</p>
        <label>
          <span>文章标题</span>
          <input
            ref={importTitleRef}
            value={importTitle}
            maxLength={160}
            aria-required="true"
            aria-invalid={Boolean(importErrors.title)}
            aria-describedby={importErrors.title ? "article-title-error" : undefined}
            onChange={(event) => {
              draftRevisionRef.current += 1;
              titleWasEnteredRef.current = Boolean(event.target.value.trim());
              setImportTitle(event.target.value);
              setImportErrors((current) => ({ ...current, title: undefined }));
            }}
            placeholder="输入文章标题"
          />
        </label>
        {importErrors.title ? <p id="article-title-error" className="import-field-error" role="alert">{importErrors.title}</p> : null}
        <label>
          <span>文章正文</span>
          <textarea
            ref={importBodyRef}
            value={importContent}
            maxLength={IMPORT_BODY_LIMIT}
            rows={8}
            aria-required="true"
            aria-invalid={Boolean(importErrors.content)}
            aria-describedby={importErrors.content ? "article-body-help article-body-error" : "article-body-help"}
            onChange={(event) => {
              draftRevisionRef.current += 1;
              setImportContent(event.target.value);
              setImportErrors((current) => ({ ...current, content: undefined }));
              if (isFilePending) {
                fileReadSequenceRef.current += 1;
                setIsFilePending(false);
                setFileFeedback("已保留你手动编辑的正文。");
              }
            }}
            placeholder="粘贴英文文章"
          />
        </label>
        <p id="article-body-help">用空行分成 3–6 段，每段最多 5,000 字符。</p>
        {importErrors.content ? <p id="article-body-error" className="import-field-error" role="alert">{importErrors.content}</p> : null}
        <label>
          <span>想练习的内容（可选）</span>
          <input
            value={importGoal}
            maxLength={240}
            placeholder="例如：练习找出段落之间的联系"
            onChange={(event) => {
              draftRevisionRef.current += 1;
              setImportGoal(event.target.value);
            }}
          />
        </label>
        <button
          type="button"
          className="quiet-button training-queue-icon-action"
          aria-disabled={generationPending || isFilePending}
          onClick={() => void submitImportedArticle()}
        >
          <Plus size={16} weight="bold" aria-hidden="true" />
          <span>导入并加入训练队列</span>
        </button>
        <MaterialActionResult
          feedback={actions.feedback.import}
          queuedMessage="文章已加入训练队列。"
          materialTitles={materialTitles}
          onView={viewMaterial}
        />
      </details>

      {obsidianConfigurationChecked && !obsidianConfigured ? (
        <button
          type="button"
          className="quiet-button training-queue-icon-action training-queue-obsidian"
          onClick={onConfigureObsidian}
        >
          <GearSix size={16} aria-hidden="true" />
          <span>去配置 Obsidian</span>
        </button>
      ) : null}

      <div className="training-queue-list">
        <article className="training-queue-item system-task">
          <div className="training-queue-icon">
            <BookOpenText size={22} weight="duotone" />
          </div>
          <div>
            <span className="training-task-status">{systemTask.statusLabel}</span>
            <h3>{systemTask.title}</h3>
            <p>{systemTask.description}</p>
          </div>
          <button type="button" className="primary-button" aria-disabled={systemPending} onClick={() => {
            if (!systemPending) onOpenSystemTask();
          }}>
            {systemTask.actionLabel}
          </button>
        </article>

        {materials.map((material) => {
          const cardId = materialCardId(material.material_id);
          const failed = material.status === "generation_failed" || material.status === "rejected";
          const retryFeedback = actions.feedback[`retry:${material.material_id}`];
          const availableAction = material.training_eligible || failed;
          const actionPending = retryFeedback?.status === "submitting";
          return (
            <article
              className={`training-queue-item personalized-task status-${material.status}`}
              key={material.material_id}
              id={cardId}
              aria-labelledby={`${cardId}-title`}
              tabIndex={-1}
              data-feedback-highlight={highlightedMaterial === material.material_id || undefined}
            >
              <div className="training-queue-icon" aria-hidden="true">
                {material.status === "completed" ? (
                  <CheckCircle size={22} weight="fill" />
                ) : ["requested", "generating", "validating", "in_progress"].includes(
                    material.status,
                  ) ? (
                  <Clock size={22} weight="duotone" />
                ) : (
                  <Sparkle size={22} weight="duotone" />
                )}
              </div>
              <div>
                <span
                  className="training-task-status"
                  aria-live={announcedCards.has(material.material_id) ? "polite" : undefined}
                >
                  {
                    (material.source_kind === "imported" ? IMPORTED_STATUS_LABEL : STATUS_LABEL)[
                      material.status
                    ]
                  }
                </span>
                <h3 id={`${cardId}-title`}>{material.title}</h3>
                <p>
                  {material.source_kind === "imported"
                    ? "导入原文 · AI 生成训练内容"
                    : "AI 生成原文与训练内容"}{" "}
                  {material.paragraphs.length ? ` · ${material.paragraphs.length} 段` : ""}
                  {material.source_context_count > 0
                    ? ` · 参考 ${material.source_context_count} 篇笔记`
                    : ""}{" "}
                  · {shortDate(material.created_at)}
                </p>
                {material.failure_reason && failed ? (
                  <p className="training-task-failure-reason">
                    <strong>未通过原因：</strong>
                    {material.failure_reason}
                  </p>
                ) : null}
                {failed || retryFeedback ? (
                  <MaterialActionResult
                    feedback={retryFeedback}
                    queuedMessage="已重新加入训练队列。"
                    materialTitles={materialTitles}
                    onView={viewMaterial}
                  />
                ) : null}
              </div>
              <button
                type="button"
                className="quiet-button"
                aria-disabled={!availableAction || actionPending || (!failed && systemPending)}
                tabIndex={availableAction ? undefined : -1}
                onClick={() => {
                  if (!availableAction || actionPending || (!failed && systemPending)) return;
                  if (failed) actions.retry(material);
                  else onOpenMaterial(material);
                }}
              >
                {materialActionLabel(material, failed)}
              </button>
            </article>
          );
        })}
      </div>

      {loadState === "failed" || hasRetried ? (
        <div className="training-queue-empty">
          <p role="status">{isRefreshing ? "正在读取个性化材料…" : loadState === "failed" ? "暂时无法读取最新材料。你可以先读推荐文章。" : "材料列表已更新。"}</p>
          {onRefresh ? <button type="button" className="quiet-button" aria-disabled={isRefreshing} onClick={() => {
            if (isRefreshing) return;
            setHasRetried(true);
            onRefresh();
          }}>{loadState === "failed" ? "重试读取材料" : "刷新材料列表"}</button> : null}
        </div>
      ) : null}
      {loadState === "loading" && materials.length === 0 ? (
        <div className="training-queue-empty" role="status">正在读取个性化材料…</div>
      ) : loadState === "ready" && materials.length === 0 ? (
        <div className="training-queue-empty">
          <Sparkle size={24} weight="duotone" />
          <div>
            <strong>队列里还没有个性化材料</strong>
            <p>生成或导入的文章会保存在这里。</p>
          </div>
        </div>
      ) : null}
    </section>
  );
}
