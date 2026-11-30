"use client";

import {
  ArrowBendUpLeft, ArrowsClockwise, Article, BookmarkSimple, CaretRight, Check, CircleNotch,
  Clock, Hourglass, ListChecks, Minus, Pause, Play, Queue, Question, ShieldCheck, Target,
  TextAa, WarningCircle, X,
} from "@phosphor-icons/react";
import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";

import {
  getMaterialGenerationProgress,
  LearnerApiError,
  type MaterialGenerationProgress,
  type MaterialProgressStep,
} from "../../shared/api/api";
import { ControlHint } from "../../shared/ui/control-hint";
import { dismissModalFrom, Modal, openModalFrom } from "../../shared/ui/modal";
import { PREPARING_MATERIAL_STATUSES } from "./use-training-material-queue";

const STEP_STATUS: Record<MaterialProgressStep["state"], string> = {
  waiting: "等待开始",
  blocked: "等待前序",
  running: "进行中",
  revising: "返修中",
  completed: "已完成",
  reused: "已沿用",
  retrying: "等待重试",
  review: "等待复核",
  failed: "失败",
  rejected: "未通过",
  interrupted: "执行中断",
  skipped: "未执行",
  unknown: "状态待确认",
};

const STEP_ICONS = {
  blocked: Hourglass,
  revising: ArrowsClockwise,
  completed: Check,
  reused: ArrowBendUpLeft,
  retrying: Clock,
  review: Clock,
  failed: WarningCircle,
  rejected: WarningCircle,
  interrupted: Pause,
  skipped: Minus,
  unknown: Question,
};

const STAGE_ICONS: Partial<Record<string, typeof Article>> = {
  queue: Queue,
  prepare: Target,
  article: Article,
  question: ListChecks,
  language: TextAa,
  quality: ShieldCheck,
  review: ShieldCheck,
  publish: BookmarkSimple,
};

const ROUTE_POSITIONS = [58, 22, 66, 40, 73, 18, 54, 66];

const STEP_TIME = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

function isActiveStep(step: MaterialProgressStep) {
  return step.state === "running" || step.state === "revising";
}

function ProgressNode({ step, index }: { step: MaterialProgressStep; index: number }) {
  const id = useId();
  const hintId = `${id}-hint`;
  const Icon = step.state === "waiting" || step.state === "running"
    ? STAGE_ICONS[step.id] ?? Clock
    : STEP_ICONS[step.state] ?? Question;
  const status = STEP_STATUS[step.state] ?? STEP_STATUS.unknown;
  const time = step.updated_at ? ` 更新于 ${STEP_TIME.format(new Date(step.updated_at))}。` : "";
  const position = ROUTE_POSITIONS[index % ROUTE_POSITIONS.length];

  return (
    <li
      data-step-state={step.state}
      data-route-turn={index === 4 || index === 5 ? "" : undefined}
      style={{ "--station-position": `${position}%` } as CSSProperties}
    >
      <button
        id={id}
        type="button"
        className="material-progress-node"
        popoverTarget={hintId}
        aria-current={isActiveStep(step) ? "step" : undefined}
      >
        <span className="material-progress-marker" aria-hidden="true">
          <Icon size={19} weight="bold" />
        </span>
        <span className="material-progress-step-copy">
          <span className="material-progress-step-label">{step.label}</span>
          <span className="material-progress-step-status">{status}</span>
        </span>
      </button>
      <ControlHint id={hintId} htmlFor={id} placement="right" trigger="click">
        {`${status}。${step.detail}${time}`}
      </ControlHint>
    </li>
  );
}

function routeConnection(from: DOMRect, to: DOMRect, map: DOMRect) {
  if (from.top < to.bottom && to.top < from.bottom) {
    const movesRight = from.left < to.left;
    const xStart = (movesRight ? from.right : from.left) - map.left;
    const xEnd = (movesRight ? to.left : to.right) - map.left;
    const yStart = from.top + from.height / 2 - map.top;
    const yEnd = to.top + to.height / 2 - map.top;
    const run = (xEnd - xStart) * 0.46;
    const dip = Math.min(Math.abs(xEnd - xStart) / 4, 16);
    return `M ${xStart} ${yStart} C ${xStart + run} ${yStart + dip} ${xEnd - run} ${yEnd + dip} ${xEnd} ${yEnd}`;
  }

  const xStart = from.left + from.width / 2 - map.left;
  const xEnd = to.left + to.width / 2 - map.left;
  const yStart = from.bottom - map.top;
  const yEnd = to.top - map.top;
  const rise = (yEnd - yStart) * 0.64;
  const sweep = Math.abs(xEnd - xStart) < 12 ? 16 : 0;
  return `M ${xStart} ${yStart} C ${xStart + sweep} ${yStart + rise} ${xEnd + sweep} ${yEnd - rise} ${xEnd} ${yEnd}`;
}

function ProgressRoute({ steps }: { steps: MaterialProgressStep[] }) {
  const mapRef = useRef<HTMLDivElement>(null);
  const trailRef = useRef<SVGSVGElement>(null);
  const stepOrder = JSON.stringify(steps.map((step) => step.id));

  useLayoutEffect(() => {
    const map = mapRef.current;
    const trail = trailRef.current;
    if (!map || !trail) return;
    const stops = Array.from(map.querySelectorAll(".material-progress-node"));
    const paths = trail.querySelectorAll("path");
    const drawConnections = () => {
      const bounds = map.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      const stations = stops.map((stop) => stop.getBoundingClientRect());
      trail.setAttribute("viewBox", `0 0 ${bounds.width} ${bounds.height}`);
      paths.forEach((path, index) => {
        const from = stations[index];
        const to = stations[index + 1];
        if (from && to) path.setAttribute("d", routeConnection(from, to, bounds));
      });
    };
    drawConnections();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(drawConnections);
    observer.observe(map);
    stops.forEach((stop) => observer.observe(stop));
    return () => observer.disconnect();
  }, [stepOrder]);

  return (
    <div className="material-progress-map" ref={mapRef}>
      <svg className="material-progress-trail" ref={trailRef} aria-hidden="true">
        {steps.slice(1).map((step, index) => (
          <path key={`${steps[index]?.id}-${step.id}`} data-trail-state={step.state} />
        ))}
      </svg>
      <ol className="material-progress-route" role="list" aria-label="工作流步骤">
        {steps.map((step, index) => <ProgressNode key={step.id} step={step} index={index} />)}
      </ol>
    </div>
  );
}

export function MaterialProgressButton({ running, unavailable, label, onClick, dialogId }: {
  running: boolean;
  unavailable: boolean;
  label: string;
  onClick: () => void;
  dialogId?: string;
}) {
  const animated = running && !unavailable;
  const Icon = unavailable ? WarningCircle : animated ? CircleNotch : Clock;
  return (
    <button
      type="button"
      className="quiet-button material-progress-trigger"
      data-running={animated}
      aria-haspopup="dialog"
      aria-controls={dialogId}
      onClick={(event) => openModalFrom(event.currentTarget, onClick)}
    >
      <span className="material-progress-trigger-icon" aria-hidden="true"><Icon size={17} weight="bold" /></span>
      <span>{unavailable ? "重试查看进度" : label}</span>
      <CaretRight size={13} aria-hidden="true" />
    </button>
  );
}

export function MaterialProgressDrawer({ id, materialId, title, imported, onUnavailableChange, onDismiss }: {
  id: string;
  materialId: string;
  title: string;
  imported: boolean;
  onUnavailableChange: (materialId: string, unavailable: boolean) => void;
  onDismiss: () => void;
}) {
  const [progress, setProgress] = useState<MaterialGenerationProgress | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [motionPaused, setMotionPaused] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function poll() {
      try {
        const next = await getMaterialGenerationProgress(materialId, signal);
        if (signal.aborted) return;
        setProgress(next);
        setLoadError(null);
        onUnavailableChange(materialId, false);
        if (!PREPARING_MATERIAL_STATUSES.has(next.status)) return;
      } catch (error) {
        if (signal.aborted) return;
        if (error instanceof LearnerApiError && error.status === 404) {
          setProgress(null);
          setLoadError("这份材料的进度已不可用。");
          onUnavailableChange(materialId, true);
          return;
        }
        setLoadError("暂时无法刷新进度，正在重试。");
      }
      timer = window.setTimeout(poll, 2000);
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [materialId, onUnavailableChange]);

  const name = imported ? "材料处理进度" : "材料生成进度";
  const hasActiveStep = progress?.steps.some(isActiveStep);
  const issueStep = progress?.steps.find((step) => ["failed", "rejected", "retrying"].includes(step.state));
  const issueMessage = progress?.generation_issue?.message ?? issueStep?.detail;
  const showIssueStep = issueStep && !["queue", "workflow"].includes(issueStep.id) && progress?.status !== "rejected";
  return (
    <Modal
      id={id}
      className="material-progress-drawer"
      data-motion-paused={motionPaused || undefined}
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-material`}
      initialFocus='[data-ui-anchor="modal-close"]'
      fromTrigger={false}
      dismissOnBackdrop
      onDismiss={onDismiss}
    >
      <header className="material-progress-header">
        <div>
          <h1 id={`${id}-title`}>{name}</h1>
          <p id={`${id}-material`}>{title}</p>
        </div>
        <div className="material-progress-header-actions">
          {hasActiveStep ? (
            <button
              type="button"
              className="material-progress-motion-control"
              aria-label={motionPaused ? "恢复路线动效" : "暂停路线动效"}
              onClick={() => setMotionPaused((paused) => !paused)}
            >
              {motionPaused ? <Play size={16} aria-hidden="true" /> : <Pause size={16} aria-hidden="true" />}
            </button>
          ) : null}
          <button
            type="button"
            aria-label="关闭进度"
            data-ui-anchor="modal-close"
            onClick={(event) => dismissModalFrom(event.currentTarget)}
          >
            <X size={20} aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="material-progress-body">
        <p
          className={loadError || issueMessage ? "material-progress-feedback" : "sr-only"}
          data-step-failure={(!loadError && (issueStep?.state === "failed" || issueStep?.state === "rejected")) || undefined}
          role="status"
          aria-atomic="true"
        >
          {loadError ?? (issueMessage ? (
            <>
              {showIssueStep ? (
                <>
                  <span>{issueStep.state === "failed" ? "失败步骤" : "待重试步骤"} <strong>{issueStep.label}</strong></span>
                  {"。"}
                </>
              ) : null}
              <span>{issueMessage}</span>
            </>
          ) : null)}
        </p>
        {!progress && !loadError ? (
          <p className="material-progress-feedback">正在读取步骤…</p>
        ) : null}
        {progress ? <ProgressRoute steps={progress.steps} /> : null}
      </div>
    </Modal>
  );
}
