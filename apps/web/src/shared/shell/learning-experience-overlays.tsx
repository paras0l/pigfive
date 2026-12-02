"use client";

import { X } from "@phosphor-icons/react";
import { type CSSProperties, useId, useRef, useState } from "react";

import type { LearnerUsage } from "../api/api";
import type { LearnerWorkspaceView } from "../api/contracts";
import { recommendationFor } from "../../features/progress/learning-experience-display";
import { AssessmentReadingChanges } from "../../features/learner-assessment/progress";
import { dismissModalFrom, Modal } from "../ui/modal";

export function CompletionPanel({
  workspace,
  isPending,
  onContinue,
  onHome,
  onReview,
}: {
  workspace: LearnerWorkspaceView;
  isPending: boolean;
  onContinue: () => void;
  onHome: () => void;
  onReview?: () => void;
}) {
  const completedTasks = workspace.run.task_refs.filter(
    (task) => task.completed && !task.ended_early,
  );
  const supportedTasks = completedTasks.filter((task) => (task.highest_hint_level ?? 0) > 0).length;
  return (
    <main className="reading-completion" aria-labelledby="reading-completion-title">
      <h1 id="reading-completion-title">本次阅读已结束</h1>
      <p>{completedTasks.length > 0 ? `本次完整作答 ${completedTasks.length} 项。` : "已保存阅读记录。本次没有完整作答。"}</p>
      {completedTasks.length > 0 ? (
        <div className="completion-evidence" aria-label="本次完成证据">
          <span>
            {supportedTasks > 0 ? `${supportedTasks} 个阅读题使用了提示` : "阅读题未使用提示"}
          </span>
        </div>
      ) : null}
      {onReview ? <AssessmentReadingChanges key={workspace.run.workflow_run_id} runId={workspace.run.workflow_run_id} onReview={onReview} /> : null}
      <section className="completion-next">
        <h2>{recommendationFor(workspace.run.difficulty_rating)}</h2>
      </section>
      <div className="completion-actions">
        <button className="quiet-button" type="button" onClick={onHome} disabled={isPending}>
          返回学习首页
        </button>
        <button
          className="primary-button strong-action"
          type="button"
          onClick={onContinue}
          disabled={isPending}
        >
          {isPending ? "正在打开阅读…" : "阅读下一篇"}
        </button>
      </div>
    </main>
  );
}

export function ThemeArtbook({ label, onClose }: { label: string; onClose: () => void }) {
  const chapters = [
    {
      id: "guide",
      title: "主题序章",
      caption: "使用指南",
      description: "从色彩、留白到角色安全区，了解白昼与月夜共用的典藏规则。",
    },
    {
      id: "concept",
      title: "角色设定",
      caption: "角色概念设定",
      description: "查看海豹伙伴的造型、表情与世界观来源，理解每个陪伴场景的职责。",
    },
    {
      id: "characters",
      title: "陪伴场景",
      caption: "角色动作与道具素材",
      description: "按学习首页、训练、空状态与里程碑整理角色动作和主题道具。",
    },
    {
      id: "components",
      title: "组件工艺",
      caption: "组件装饰资源",
      description: "浏览徽记、按钮、分隔线和状态件，所有模式都保留同一组件语义。",
    },
  ] as const;
  const [activeChapter, setActiveChapter] = useState<(typeof chapters)[number]["id"]>("guide");
  const active = chapters.find((chapter) => chapter.id === activeChapter) ?? chapters[0];

  return (
    <Modal
      className="theme-artbook"
      aria-labelledby="theme-artbook-title"
      onDismiss={onClose}
    >
      <header>
        <div>
          <p>典藏皮肤图鉴</p>
          <h2 id="theme-artbook-title">{label}</h2>
        </div>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭皮肤图鉴"
          onClick={(event) => dismissModalFrom(event.currentTarget)}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <div className="theme-artbook-grid">
        <div className="theme-artbook-chapters" role="group" aria-label="典藏图鉴章节">
          {chapters.map((chapter) => (
            <button
              key={chapter.id}
              type="button"
              aria-pressed={activeChapter === chapter.id}
              aria-controls="theme-artbook-panel"
              onClick={() => setActiveChapter(chapter.id)}
            >
              <span
                className={`theme-artbook-${chapter.id}`}
                role="img"
                aria-label={`${label}${chapter.caption}`}
              />
              <span>
                <strong>{chapter.title}</strong>
                <small>{chapter.caption}</small>
              </span>
            </button>
          ))}
        </div>
        <figure
          id="theme-artbook-panel"
          className={`theme-artbook-stage theme-artbook-${active.id}`}
          aria-label={active.title}
        >
          <span role="img" aria-label={`${label}${active.caption}大图`} />
          <figcaption>
            <strong>{active.title}</strong>
            <p>{active.description}</p>
          </figcaption>
        </figure>
      </div>
    </Modal>
  );
}

const COMPACT_TOKEN_FORMATTER = new Intl.NumberFormat("zh-CN", {
  notation: "compact",
  maximumFractionDigits: 1,
});

function compactTokenCount(value: number): string {
  return COMPACT_TOKEN_FORMATTER.format(value);
}

function usageRemainingStatus(remainingPercent: number): "healthy" | "warning" | "critical" {
  if (remainingPercent <= 5) return "critical";
  if (remainingPercent <= 20) return "warning";
  return "healthy";
}

export function LearnerUsageDrawer({ usage, placement }: {
  usage: LearnerUsage;
  placement: "edge" | "header";
}) {
  const [expanded, setExpanded] = useState(false);
  const panelId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const edge = placement === "edge";
  const remainingPercent = Math.min(100, Math.max(0, usage.remaining_percent));
  const status = usageRemainingStatus(remainingPercent);

  return (
    <div
      className={`learner-usage-drawer learner-usage-drawer--${placement}`}
      data-expanded={expanded}
      onKeyDown={(event) => {
        if (event.key === "Escape" && expanded) {
          event.preventDefault();
          event.stopPropagation();
          setExpanded(false);
          triggerRef.current?.focus();
        }
      }}
    >
      <button
        type="button"
        className="learner-usage-trigger"
        ref={triggerRef}
        style={{ "--usage-remaining": `${remainingPercent}%` } as CSSProperties}
        aria-describedby={`${panelId}-remaining`}
        aria-expanded={expanded}
        aria-controls={panelId}
        onClick={() => setExpanded((current) => !current)}
      >
        <span className="learner-usage-water" aria-hidden="true">
          <svg className="learner-usage-wave" viewBox="0 0 80 8" preserveAspectRatio="none" focusable="false">
            <path d="M0 4 Q10 -2 20 4 T40 4 T60 4 T80 4 V8 H0 Z" />
          </svg>
        </span>
        <span className="learner-usage-trigger-label">{edge ? "词元用量" : "AI 用量"}</span>
      </button>
      <section
        id={panelId}
        className="learner-usage-panel"
        aria-label="AI 用量详情"
        aria-hidden={!expanded}
        hidden={!edge && !expanded}
        data-usage-status={status}
      >
        <div className="learner-usage-meter" data-usage-status={status}>
          <span className="learner-usage-heading" id={`${panelId}-remaining`}>
            <small>剩余使用额度</small>{" "}
            <strong>{remainingPercent.toFixed(1)}%</strong>
          </span>
          <progress max={100} value={remainingPercent} aria-label="剩余使用额度百分比" />
          <span className="learner-usage-detail">
            <small>剩余 {compactTokenCount(usage.remaining_tokens)} 词元</small>
            <small>
              已用 {compactTokenCount(usage.used_tokens)} · ¥{Number(usage.cost_cny).toFixed(4)}
            </small>
          </span>
        </div>
      </section>
      {edge ? <span className="learner-usage-anchor" aria-hidden="true" /> : null}
    </div>
  );
}
