import type { LearnerWorkspaceView } from "../../shared/api/contracts";

export const TRAINING_STAGE_LABELS: Record<LearnerWorkspaceView["run"]["stage"], string> = {
  matched_reading: "文章阅读",
  wrap_up: "阅读回顾",
  completed: "已完成",
};

export function recommendationFor(rating: string | null): string {
  if (rating === "too_hard") return "下一次降低综合负荷，继续练清证据关系。";
  if (rating === "too_easy") return "下一次增加一个挑战维度，检查理解能否迁移。";
  return "下一次保持当前负荷，用新材料再次确认。";
}

export function difficultyLabel(rating: string | null): string | null {
  if (rating === "too_hard") return "偏困难";
  if (rating === "too_easy") return "偏简单";
  if (rating === "matched") return "刚刚好";
  return null;
}

export function formatSessionDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间待确认";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}
