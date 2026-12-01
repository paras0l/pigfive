"use client";

import { ControlHint } from "../../shared/ui/control-hint";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { BookOpenText, CaretRight, CheckCircle, Clock, MagnifyingGlass, Plus, Sparkle } from "@phosphor-icons/react";

import type {
  PersonalizedMaterialGenerationInput,
  PersonalizedTrainingMaterial,
} from "../../shared/api/api";
import { AiElapsed } from "../../shared/ui/ai-elapsed";
import { AiSkeleton } from "../../shared/ui/ai-skeleton";
import { ListPagination } from "../../shared/ui/list-pagination";
import { dismissModalFrom, Modal, openModalFrom } from "../../shared/ui/modal";
import { ImportedExerciseList } from "./imported-exercise-list";
import { MaterialProgressButton, MaterialProgressDrawer } from "./material-generation-progress";
import { parseImportedExercises } from "./parse-imported-exercises";
import type { useTrainingMaterialCatalog } from "./use-training-material-catalog";
import {
  PREPARING_MATERIAL_STATUSES,
  type MaterialQueueActions,
  type MaterialQueueFeedback,
} from "./use-training-material-queue";
import { DEFAULT_IMPORT_GOAL, type useArticleImportDraft, type useMaterialGenerationDraft } from "./use-material-drafts";

interface SystemTrainingTask {
  title: string;
  actionLabel: string;
  statusLabel: string;
}

export type MaterialGenerationConnection = "checking" | "unavailable" | "needs-setup" | "connected";

interface TrainingTaskQueueProps {
  requestedMaterialId?: string;
  onRequestedMaterialFocused?: () => void;
  materials: PersonalizedTrainingMaterial[];
  catalog: ReturnType<typeof useTrainingMaterialCatalog>;
  syncedContextCount: number;
  hasImportedVocabulary?: boolean;
  obsidianConnection: MaterialGenerationConnection;
  onRetryObsidianStatus: () => void;
  actions: MaterialQueueActions;
  generationDraft: ReturnType<typeof useMaterialGenerationDraft>;
  importDraft: ReturnType<typeof useArticleImportDraft>;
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
const DEFAULT_GENERATION_GOAL = "巩固阅读理解";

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

function materialTitle(material: PersonalizedTrainingMaterial) {
  if (material.source_kind === "agent_generated") {
    if (material.title === "正在生成个性化阅读") return "个性化阅读材料";
    if (material.title === "正在准备到期复习材料") return "到期复习材料";
  }
  return material.title;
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
  materialTitles?: ReadonlyMap<string, string>;
  onView?: (materialId: string) => void;
}) {
  const materialId = feedback?.status === "queued" ? feedback.materialId : null;
  const title = materialId ? materialTitles?.get(materialId) : null;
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
      {feedback?.status === "submitting" ? <AiSkeleton variant="line" /> : null}
      {materialId && title && onView ? (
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
  catalog,
  syncedContextCount,
  hasImportedVocabulary = false,
  obsidianConnection,
  onRetryObsidianStatus,
  actions,
  generationDraft,
  importDraft,
  onRefresh,
  systemTask,
  systemPending = false,
  onConfigureObsidian,
  onOpenSystemTask,
  onOpenMaterial,
  requestedMaterialId,
  onRequestedMaterialFocused,
}: TrainingTaskQueueProps) {
  const {
    goal: [goal, setGoal],
    kinds: [kinds, setKinds],
  } = generationDraft;
  const [generationDialogOpen, setGenerationDialogOpen] = useState(false);
  const [progressMaterial, setProgressMaterial] = useState<{
    id: string;
    title: string;
    imported: boolean;
  } | null>(null);
  const [unavailableProgress, setUnavailableProgress] = useState<ReadonlySet<string>>(() => new Set());
  const progressDialogId = useId();
  const {
    disclosure: [importOpen, setImportOpen],
    title: [importTitle, setImportTitle],
    content: [importContent, setImportContent],
    exercises: [importExercises, setImportExercises],
    goal: [importGoal, setImportGoal],
    fileFeedback: [fileFeedback, setFileFeedback],
    filePending: [isFilePending, setIsFilePending],
    errors: [importErrors, setImportErrors],
    fileReadSequenceRef,
    titleWasEnteredRef,
    draftRevisionRef,
  } = importDraft;
  const [hasRetried, setHasRetried] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const resultCountRef = useRef<HTMLParagraphElement>(null);
  const pendingFocus = useRef(requestedMaterialId ?? null);
  const importTitleRef = useRef<HTMLInputElement>(null);
  const importBodyRef = useRef<HTMLTextAreaElement>(null);
  const importExercisesRef = useRef<HTMLTextAreaElement>(null);
  const parsedExercises = useMemo(() => parseImportedExercises(importExercises), [importExercises]);
  const [highlightedMaterial, setHighlightedMaterial] = useState<string | null>(null);
  const highlightTimeout = useRef<number | undefined>(undefined);
  const hasSearchInput = searchInput.trim().length > 0;
  const generationPending =
    actions.feedback.generate?.status === "submitting" ||
    actions.feedback.import?.status === "submitting";
  const checkingConnection = !hasImportedVocabulary && obsidianConnection === "checking";
  const retryConnection = !hasImportedVocabulary && obsidianConnection === "unavailable";
  const generationDisabled = generationPending || checkingConnection;
  const needsSetup = !hasImportedVocabulary && obsidianConnection === "needs-setup";
  const connectionActionLabel = checkingConnection
    ? "正在检查 Obsidian 连接…"
    : retryConnection ? "重试检查 Obsidian 连接" : null;
  const materialTitles = new Map(
    [...materials, ...(catalog.result?.items ?? [])].map((material) => [material.material_id, materialTitle(material)]),
  );
  const announcedCards = new Set(
    Object.values(actions.feedback).flatMap((feedback) =>
      feedback?.status === "queued" ? [feedback.materialId] : [],
    ),
  );
  useEffect(() => () => window.clearTimeout(highlightTimeout.current), []);

  function openGenerationDialog() {
    if (generationDisabled) return;
    if (retryConnection) onRetryObsidianStatus();
    else setGenerationDialogOpen(true);
  }

  const handleProgressUnavailableChange = useCallback((materialId: string, unavailable: boolean) => {
    setUnavailableProgress((current) => {
      if (current.has(materialId) === unavailable) return current;
      const next = new Set(current);
      if (unavailable) next.add(materialId);
      else next.delete(materialId);
      return next;
    });
  }, []);

  function dismissProgress(materialId: string) {
    setProgressMaterial(null);
    const card = document.getElementById(materialCardId(materialId));
    const trigger = card?.querySelector<HTMLButtonElement>(".material-progress-trigger");
    (trigger ?? card)?.focus({ preventScroll: true });
  }

  function submitGeneration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (generationDisabled) return;
    if (retryConnection) {
      onRetryObsidianStatus();
      return;
    }
    dismissModalFrom(event.currentTarget, () => {
      if (needsSetup) {
        onConfigureObsidian();
        return;
      }
      actions.generate({
        goal: goal.trim() || DEFAULT_GENERATION_GOAL,
        kinds: syncedContextCount > 0 ? kinds : [],
      });
    });
  }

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
      setImportErrors((current) => ({ exercises: current.exercises }));
      setFileFeedback(`已读取 ${file.name}，提交前可以编辑标题与正文。`);
    } catch {
      if (request === fileReadSequenceRef.current) {
        setFileFeedback("无法读取此文件。请重新选择，或直接粘贴正文。");
      }
    } finally {
      if (request === fileReadSequenceRef.current) setIsFilePending(false);
    }
  }

  async function submitImportedArticle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (generationPending || isFilePending) return;
    const title = importTitle.trim();
    const titleError = title ? undefined : "请填写文章标题。";
    const contentError = importBodyError(importContent) ?? undefined;
    const { exercises, error: exercisesError } = parsedExercises;
    setImportErrors({ title: titleError, content: contentError, exercises: exercisesError });
    if (titleError || contentError || exercisesError) {
      (titleError ? importTitleRef : contentError ? importBodyRef : importExercisesRef).current?.focus();
      return;
    }
    const revision = draftRevisionRef.current;
    const imported = await actions.importArticle({
      title,
      content: importContent,
      goal: importGoal.trim() || DEFAULT_IMPORT_GOAL,
      ...(exercises.length ? { exercises } : {}),
    });
    if (!imported || draftRevisionRef.current !== revision) return;
    titleWasEnteredRef.current = false;
    setImportTitle("");
    setImportContent("");
    setImportExercises("");
    setImportGoal("");
    setFileFeedback("");
  }

  const focusMaterial = useCallback((materialId: string) => {
    const card = document.getElementById(materialCardId(materialId));
    if (!card) return false;
    card.focus({ preventScroll: true });
    card.scrollIntoView?.({ block: "nearest", behavior: "instant" });
    setHighlightedMaterial(materialId);
    window.clearTimeout(highlightTimeout.current);
    highlightTimeout.current = window.setTimeout(() => setHighlightedMaterial(null), 1800);
    return true;
  }, []);

  useEffect(() => {
    const target = pendingFocus.current;
    if (target && catalog.result && focusMaterial(target)) {
      pendingFocus.current = null;
      if (target === requestedMaterialId) onRequestedMaterialFocused?.();
    }
  }, [catalog.result, focusMaterial, onRequestedMaterialFocused, requestedMaterialId]);

  function viewMaterial(materialId: string) {
    if (focusMaterial(materialId)) {
      pendingFocus.current = null;
      return;
    }
    pendingFocus.current = materialId;
    setSearchInput("");
    catalog.locate(materialId);
  }

  function searchMaterials(value: string) {
    pendingFocus.current = null;
    setHasRetried(false);
    catalog.search(value);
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
        </div>
        <div className="training-queue-generate">
          <button
            type="button"
            className="quiet-button training-queue-icon-action"
            aria-disabled={generationDisabled}
            aria-haspopup={connectionActionLabel ? undefined : "dialog"}
            onClick={(event) => openModalFrom(event.currentTarget, openGenerationDialog)}
          >
            <Plus size={16} weight="bold" aria-hidden="true" />
            <span>{connectionActionLabel ?? "由 AI 生成阅读材料"}</span>
          </button>
          <MaterialActionResult
            feedback={actions.feedback.generate}
            queuedMessage="生成请求已加入训练队列。"
            materialTitles={materialTitles}
            onView={viewMaterial}
          />
        </div>
      </header>

      {generationDialogOpen ? (
        <Modal
          className="material-generation-dialog"
          aria-labelledby="material-generation-title"
          aria-describedby={needsSetup ? "material-connection-help" : undefined}
          onDismiss={() => setGenerationDialogOpen(false)}
        >
          <h2 id="material-generation-title">生成阅读材料</h2>
          <form onSubmit={submitGeneration}>
            <div className="material-generation-goal">
              <label className="pigfive-floating-field" htmlFor="material-generation-goal">
                <span className="floating-label">练习目标（可选）</span>
                <input
                  id="material-generation-goal"
                  value={goal}
                  maxLength={240}
                  aria-describedby="material-goal-help"
                  onChange={(event) => setGoal(event.target.value)}
                  placeholder="例如：巩固让步结构，并练习主旨判断"
                />
              </label>
              <ControlHint id="material-goal-help" htmlFor="material-generation-goal">
                {`留空时按「${DEFAULT_GENERATION_GOAL}」生成文章和练习题。`}
              </ControlHint>
            </div>
            {syncedContextCount > 0 ? (
              <fieldset aria-describedby="material-notes-help">
                <legend>{hasImportedVocabulary ? "参考的学习资产类型（可多选）" : "参考的 Obsidian 笔记类型（可多选）"}</legend>
                <div className="material-note-types">
                  {([
                    ["vocabulary", "词汇"], ["grammar", "语法"],
                    ["reading_skill", "阅读"], ["writing_expression", "写作句式"],
                  ] as const).map(([kind, label]) => (
                    <label key={kind}>
                      <input type="checkbox" checked={kinds.includes(kind)} onChange={() => toggleKind(kind)} />
                      {label}
                    </label>
                  ))}
                </div>
                <p id="material-notes-help">默认从所有类型中选材，勾选后只参考所选类型。</p>
              </fieldset>
            ) : hasImportedVocabulary ? <p>最近导入的单词可作为这次选材的候选。</p>
              : !needsSetup ? <p>同步 Obsidian 笔记后，可在这里选择要参考的笔记类型。</p> : null}
            {needsSetup ? <p id="material-connection-help">请先连接 Obsidian 同步插件。返回后可继续使用已填的练习目标。</p> : null}
            <div className="training-queue-dialog-actions">
              <button
                type="button"
                className="quiet-button"
                onClick={(event) => dismissModalFrom(event.currentTarget)}
              >
                取消
              </button>
              <button type="submit" className="primary-button strong-action" aria-disabled={generationDisabled}>
                {connectionActionLabel ?? (needsSetup ? "去配置 Obsidian" : "开始生成")}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}

      <details
        className="personalized-generation-options imported-article-options"
        open={importOpen}
        onToggle={(event) => setImportOpen(event.currentTarget.open)}
      >
        <summary id="article-import-trigger" className="training-queue-icon-action" aria-describedby="article-import-hint">
          <CaretRight size="1em" weight="bold" aria-hidden="true" />
          <span>导入已有文章</span>
        </summary>
        <form aria-labelledby="article-import-trigger" method="post" noValidate onSubmit={submitImportedArticle}>
          <label className="pigfive-floating-field">
            <span className="floating-label">选择文本文件（可选）</span>
            <input
              type="file"
              name="file"
              accept=".txt,.md,text/plain,text/markdown"
              onChange={(event) => void readArticleFile(event)}
            />
          </label>
          <p className="action-feedback-status" role="status">{fileFeedback}</p>
          <label className="pigfive-floating-field">
            <span className="floating-label">文章标题</span>
            <input
              ref={importTitleRef}
              name="title"
              value={importTitle}
              maxLength={160}
              required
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
          <label className="pigfive-floating-field">
            <span className="floating-label">文章正文</span>
            <textarea
              ref={importBodyRef}
              name="content"
              value={importContent}
              maxLength={IMPORT_BODY_LIMIT}
              rows={8}
              required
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
          <label className="pigfive-floating-field" htmlFor="article-exercises">
            <span className="floating-label">习题（可选）</span>
            <textarea
              ref={importExercisesRef}
              id="article-exercises"
              name="exercises"
              value={importExercises}
              rows={6}
              aria-invalid={Boolean(importErrors.exercises)}
              aria-describedby={importErrors.exercises ? "article-exercises-help article-exercises-error" : "article-exercises-help"}
              onChange={(event) => {
                draftRevisionRef.current += 1;
                setImportExercises(event.target.value);
                setImportErrors((current) => ({ ...current, exercises: undefined }));
              }}
              placeholder="1. What is the main idea? A. … B. … C. … D. …"
            />
          </label>
          <p id="article-exercises-help">可一次粘贴多道选择题。支持同行或分行的数字题号及 A.、[A] 等选项标记。</p>
          <p className="action-feedback-status" role="status">
            {parsedExercises.exercises.length ? `已识别 ${parsedExercises.exercises.length} 道习题。` : ""}
          </p>
          {parsedExercises.exercises.length ? (
            <details className="article-exercises-preview">
              <summary>预览排版</summary>
              <ImportedExerciseList exercises={parsedExercises.exercises} />
            </details>
          ) : null}
          {importErrors.exercises ? <p id="article-exercises-error" className="import-field-error" role="alert">{importErrors.exercises}</p> : null}
          <label className="pigfive-floating-field">
            <span className="floating-label">想练习的内容（可选）</span>
            <input
              name="goal"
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
            type="submit"
            className="quiet-button training-queue-icon-action"
            aria-disabled={generationPending || isFilePending}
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
        </form>
      </details>
      <ControlHint id="article-import-hint" htmlFor="article-import-trigger">导入英文原文，可同时粘贴习题。</ControlHint>

      <div className="training-queue-list">
        <article className="training-queue-item system-task">
          <div className="training-queue-icon">
            <BookOpenText size={22} weight="duotone" />
          </div>
          <div>
            <span className="training-task-status">{systemTask.statusLabel}</span>
            <h3>{systemTask.title}</h3>
          </div>
          <button type="button" className="primary-button" aria-disabled={systemPending} onClick={() => {
            if (!systemPending) onOpenSystemTask();
          }}>
            {systemTask.actionLabel}
          </button>
        </article>

        <div className="training-queue-browser">
          <form method="get" role="search" aria-label="阅读材料" className="training-queue-search" onSubmit={(event) => {
            event.preventDefault();
            if (hasSearchInput) searchMaterials(searchInput);
          }}>
            <label className="pigfive-floating-field" htmlFor="training-material-search">
              <MagnifyingGlass size={17} aria-hidden="true" />
              <span className="floating-label">搜索阅读材料</span>
              <input
                id="training-material-search"
                type="search"
                name="q"
                autoComplete="off"
                enterKeyHint="search"
                spellCheck={false}
                maxLength={160}
                value={searchInput}
                placeholder="输入文章标题"
                onChange={(event) => {
                  const value = event.target.value;
                  setSearchInput(value);
                  if (!value.trim() && catalog.query) searchMaterials("");
                }}
              />
            </label>
            {hasSearchInput ? <button type="submit" className="quiet-button">搜索</button> : null}
          </form>
          <p className="training-queue-results" role="status" ref={resultCountRef} tabIndex={-1}>
            {catalog.result ? `共 ${catalog.result.total_items} 篇材料` : ""}
          </p>
        </div>

        {catalog.result?.items.map((material) => {
          const cardId = materialCardId(material.material_id);
          const failed = material.status === "generation_failed" || material.status === "rejected";
          const retrying = material.status === "requested" && Boolean(material.generation_issue?.retry_at);
          const issueMessage = failed || retrying
            ? material.generation_issue?.message ?? material.failure_reason
            : null;
          const preparing = PREPARING_MATERIAL_STATUSES.has(material.status);
          const running = material.status === "generating" || material.status === "validating";
          const imported = material.source_kind === "imported";
          const title = materialTitle(material);
          const retryFeedback = actions.feedback[`retry:${material.material_id}`];
          const currentRetryFeedback = retryFeedback?.status === "queued" && !preparing ? undefined : retryFeedback;
          const availableAction = material.training_eligible || failed;
          const actionPending = retryFeedback?.status === "submitting";
          return (
            <article
              className={`training-queue-item personalized-task status-${material.status}`}
              key={material.material_id}
              id={cardId}
              aria-labelledby={`${cardId}-title`}
              tabIndex={-1}
              data-generation-running={running || undefined}
              data-feedback-highlight={highlightedMaterial === material.material_id || undefined}
            >
              <div className="training-queue-icon" aria-hidden="true">
                {material.status === "completed" ? (
                  <CheckCircle size={22} weight="fill" />
                ) : ["requested", "generating", "validating", "in_progress"].includes(
                    material.status,
                  ) ? (
                  <Clock size={22} weight="duotone" />
                ) : imported ? (
                  <BookOpenText size={22} weight="duotone" />
                ) : (
                  <Sparkle size={22} weight="duotone" />
                )}
              </div>
              <div>
                <span
                  className={running ? "sr-only" : "training-task-status"}
                  aria-live={announcedCards.has(material.material_id) ? "polite" : undefined}
                >
                  {
                    retrying ? "等待自动重试" : (imported ? IMPORTED_STATUS_LABEL : STATUS_LABEL)[material.status]
                  }
                </span>
                <h3 id={`${cardId}-title`}>{title}</h3>
                <p>
                  {imported ? "导入原文" : "AI 生成原文与训练内容"}
                  {material.paragraphs.length ? ` · ${material.paragraphs.length} 段` : ""}
                  {material.imported_exercise_count ? ` · ${material.imported_exercise_count} 道习题` : ""}
                  {material.source_context_count > 0
                    ? ` · 选取 ${material.source_context_count} 条笔记内容`
                    : ""}{" "}
                  · {shortDate(material.created_at)}
                </p>
                <AiElapsed milliseconds={material.generation_elapsed_ms} label="准备耗时" />
                {issueMessage ? (
                  <p id={`${cardId}-issue`} className="training-task-failure-reason">{issueMessage}</p>
                ) : null}
                {failed || currentRetryFeedback ? (
                  <MaterialActionResult
                    feedback={currentRetryFeedback}
                    queuedMessage="已重新加入训练队列。"
                  />
                ) : null}
              </div>
              <div className="training-queue-material-actions">
                {preparing || failed ? (
                  <MaterialProgressButton
                    running={running}
                    unavailable={unavailableProgress.has(material.material_id)}
                    label={failed ? "查看上次进度" : imported ? "查看处理进度" : "查看生成进度"}
                    dialogId={progressMaterial?.id === material.material_id ? progressDialogId : undefined}
                    onClick={() => setProgressMaterial({ id: material.material_id, title, imported })}
                  />
                ) : null}
                {!preparing ? (
                  <button
                    type="button"
                    className="quiet-button"
                    aria-disabled={!availableAction || actionPending || (!failed && systemPending)}
                    aria-describedby={issueMessage ? `${cardId}-issue` : undefined}
                    tabIndex={availableAction ? undefined : -1}
                    onClick={() => {
                      if (!availableAction || actionPending || (!failed && systemPending)) return;
                      if (failed) actions.retry(material);
                      else onOpenMaterial(material);
                    }}
                  >
                    {materialActionLabel(material, failed)}
                  </button>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>

      {progressMaterial ? (
        <MaterialProgressDrawer
          key={progressMaterial.id}
          id={progressDialogId}
          materialId={progressMaterial.id}
          title={materialTitles.get(progressMaterial.id) ?? progressMaterial.title}
          imported={progressMaterial.imported}
          onUnavailableChange={handleProgressUnavailableChange}
          onDismiss={() => dismissProgress(progressMaterial.id)}
        />
      ) : null}

      {catalog.result ? (
        <ListPagination
          label="阅读材料分页"
          page={catalog.result.page}
          totalPages={catalog.result.total_pages}
          onChange={(page) => {
            pendingFocus.current = null;
            resultCountRef.current?.focus();
            catalog.goToPage(page);
          }}
        />
      ) : null}
      {catalog.failed || hasRetried ? (
        <div className="training-queue-empty">
          <p role="status">{catalog.isLoading ? "正在读取个性化材料…" : catalog.failed
            ? (catalog.result ? "暂时无法刷新材料，当前显示上次读取的结果。" : "暂时无法读取材料。")
            : "材料列表已更新。"}</p>
          <button type="button" className="quiet-button" aria-disabled={catalog.isLoading} onClick={() => {
            if (catalog.isLoading) return;
            setHasRetried(true);
            catalog.refresh();
            onRefresh?.();
          }}>{catalog.failed ? "重试读取材料" : "刷新材料列表"}</button>
        </div>
      ) : null}
      {catalog.isLoading && !catalog.result && !catalog.failed && !hasRetried ? (
        <div className="training-queue-empty" aria-busy="true">正在读取个性化材料…</div>
      ) : catalog.result?.total_items === 0 ? (
        <div className="training-queue-empty">
          <Sparkle size={24} weight="duotone" />
          <div>
            <strong>{catalog.query ? "没有符合搜索条件的材料" : "队列里还没有个性化材料"}</strong>
            {!catalog.query ? <p>生成或导入的文章会保存在这里。</p> : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
