import type { KeyboardEvent } from "react";

import { LearnerApiError } from "../../shared/api/api";
import type {
  AnnotationAnalysisView,
  AnnotationKind,
  LearnerTaskView,
  LearnerWorkspaceView,
} from "../../shared/api/contracts";
import { READING_STAGES } from "../progress/training-stages";
import type { LearnerPreferences } from "../account/experience-storage";
import type { LearningAssetInput } from "../materials/learning-assets-storage";
import type { SelectionScale } from "./annotation-selection";

export const SELECTION_SCALE_LABELS: Record<SelectionScale, string> = {
  word: "单词",
  phrase: "短语",
  sentence: "句子",
  paragraph: "段落",
};

export const ANALYZABLE_ANNOTATION_KINDS = new Set<AnnotationKind>([
  "vocabulary",
  "grammar",
  "uncertain",
]);

export const UNCERTAINTY_REASONS = [
  ["词义", "我不确定这个词或词组在这里的意思。"],
  ["长句", "我还没理清这个长句的主干和修饰关系。"],
  ["指代", "我不确定代词或指代对象。"],
  ["逻辑", "我不确定前后句是什么逻辑关系。"],
  ["背景", "我缺少理解这句话所需的背景。"],
] as const;

export const ANALYSIS_FOCUS_LABELS: Record<AnnotationAnalysisView["focus"], string> = {
  vocabulary: "词义与搭配",
  syntax: "句法结构",
  reference: "指代关系",
  logic: "上下文逻辑",
  context: "语境背景",
  mixed: "综合卡点",
};

export interface SelectionAnchor {
  left: number;
  top: number;
  above?: number;
}

export type WorkspaceTab = "task" | "annotations" | "temporary" | "notes";

export const GRAMMAR_STEP_LABELS = {
  correct_form: "找出并改正语法错误",
  identify_span: "定位原句中的语法结构",
  relation_choice: "选择原句表达的关系",
  reconstruct: "还原原句中的语法结构",
} as const;

export interface LearningWorkspaceProps {
  workspace: LearnerWorkspaceView;
  onWorkspaceChange: (workspace: LearnerWorkspaceView) => void;
  onTaskChange: (task: LearnerTaskView) => void;
  onError: (message: string | null) => void;
  preferences: LearnerPreferences;
  onTemporaryTaskComplete: () => void;
  onLearningAssetCapture: (input: LearningAssetInput) => void;
}

export type ActiveWorkspace = Omit<LearnerWorkspaceView, "task" | "material"> & {
  task: LearnerTaskView;
  material: NonNullable<LearnerWorkspaceView["material"]>;
};

export interface ActiveTaskWorkspaceProps extends Omit<LearningWorkspaceProps, "workspace"> {
  workspace: ActiveWorkspace;
  onSaveLearningAsset: (input: LearningAssetInput) => Promise<unknown>;
}

export function deriveWorkspaceTaskContext({
  workspace,
  task,
}: {
  workspace: ActiveWorkspace;
  task: LearnerTaskView;
}) {
  const stageOrder = READING_STAGES;
  const latestAttempt = task.attempts.at(-1);
  const latestIntervention = task.interventions.at(-1);
  const hasUnansweredIntervention = Boolean(
    latestAttempt &&
    latestIntervention &&
    latestAttempt.attempt_version_id === latestIntervention.input_attempt_version_id,
  );
  const linkedRevision = latestIntervention
    ? task.revisions.find(
        (revision) => revision.intervention_id === latestIntervention.intervention_id,
      )
    : undefined;

  return {
    stageOrder,
    stageIndex: stageOrder.findIndex((stage) => stage === workspace.run.stage),
    hasAttempt: task.attempts.length > 0,
    latestAttempt,
    latestIntervention,
    hasUnansweredIntervention,
    linkedRevision,
    needsRevisionLink: Boolean(
      latestAttempt &&
      latestIntervention &&
      latestAttempt.attempt_version_id !== latestIntervention.input_attempt_version_id &&
      !linkedRevision,
    ),
    interventionLabel: `H${latestIntervention?.hint_level ?? Math.max(task.highest_hint_level, 1)}`,
  };
}

export function messageFor(error: unknown): string {
  return error instanceof LearnerApiError
    ? error.message
    : "当前操作没有完成。输入仍保留在本页和本地草稿中。";
}

export function navigateWorkspaceTabs(event: KeyboardEvent<HTMLDivElement>) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const tabs = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
  const currentIndex = tabs.indexOf(document.activeElement as HTMLButtonElement);
  if (currentIndex < 0 || tabs.length === 0) return;
  event.preventDefault();
  const targetIndex =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? tabs.length - 1
        : event.key === "ArrowRight"
          ? (currentIndex + 1) % tabs.length
          : (currentIndex - 1 + tabs.length) % tabs.length;
  const target = tabs[targetIndex];
  target?.focus({ preventScroll: true });
  target?.click();
}
