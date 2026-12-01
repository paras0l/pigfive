import type { JobKind, SearchParams } from "./types";

const countFormat = new Intl.NumberFormat("zh-CN");
const timestampOptions: Intl.DateTimeFormatOptions = {
  timeZone: "UTC",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
};
const timestampFormat = new Intl.DateTimeFormat("zh-CN", timestampOptions);
const preciseTimestampFormat = new Intl.DateTimeFormat("zh-CN", {
  ...timestampOptions,
  second: "2-digit",
});

export const formatCount = countFormat.format;
export const formatPercent = new Intl.NumberFormat("zh-CN", {
  style: "percent", maximumFractionDigits: 1,
}).format;
export const maxTokenLimit = 2_147_483_647;
export const userSearchMaxLength = 255;
export const userAccountTypes = ["registered", "experience", "guest"] as const;
export const userSessionLabels = { active: "存在有效会话", inactive: "无有效会话" } as const;
export type UserFilters = {
  q?: string;
  account_type?: (typeof userAccountTypes)[number];
  session_status?: keyof typeof userSessionLabels;
};

export function userFilters(values: Record<string, unknown>): UserFilters {
  const filters: UserFilters = {};
  const term = typeof values.q === "string" ? values.q.trim() : "";
  if (term) filters.q = term;
  const type = userAccountTypes.find((value) => value === values.account_type);
  if (type) filters.account_type = type;
  if (values.session_status === "active" || values.session_status === "inactive") {
    filters.session_status = values.session_status;
  }
  return filters;
}

export function isLearnerId(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{1,128}$/.test(value);
}

export function formatTimestamp(value: string, withSeconds = false) {
  const formatter = withSeconds ? preciseTimestampFormat : timestampFormat;
  return formatter.format(new Date(value));
}

export const jobLabels: Record<JobKind, string> = {
  material: "个性化材料",
  assessment: "水平评估",
  obsidian: "Obsidian 整理",
  outbox: "事件投递",
};

export function isJobKind(value: string | undefined): value is JobKind {
  return value !== undefined && Object.hasOwn(jobLabels, value);
}

const statusLabels: Record<string, string> = {
  active: "活跃",
  allowed: "已放行",
  approved: "已通过",
  archived: "已归档",
  awaiting_review: "待复核",
  blocked: "已阻止",
  cancelled: "已取消",
  classified_legacy: "已分类",
  committing: "正在写入",
  completed: "已完成",
  conflict: "冲突",
  consumed: "已使用",
  control: "控制操作",
  dead_letter: "投递失败",
  deferred: "已延后",
  degraded: "已降级",
  denied: "已拒绝",
  denoising: "整理中",
  delivered: "已投递",
  disabled: "已停用",
  dispatching: "投递中",
  draft: "草稿",
  enabled: "已启用",
  error: "错误",
  estimated: "估算",
  experience: "体验账户",
  expired: "已过期",
  extracting: "提取中",
  failed: "失败",
  fallback: "已降级",
  generation_failed: "生成失败",
  generating: "生成中",
  guest: "访客",
  high: "高风险",
  human_effect_unverified: "效果待验证",
  in_progress: "进行中",
  low: "低风险",
  matching: "匹配中",
  moderate: "中风险",
  needs_more_context: "待补充上下文",
  noop: "无需操作",
  pending: "待处理",
  planned: "已规划",
  processed: "已处理",
  processing: "处理中",
  provider: "模型服务计量",
  published: "已发布",
  queued: "排队中",
  ready: "已就绪",
  registered: "注册账户",
  rejected: "未通过",
  requested: "待生成",
  retry_scheduled: "等待重试",
  retry_wait: "等待重试",
  revoked: "已撤销",
  running: "运行中",
  scheduled: "已安排",
  skipped: "已跳过",
  source_capture_required: "等待来源",
  succeeded: "成功",
  success: "成功",
  superseded: "已被替代",
  validating: "校验中",
  validation_scheduled: "等待校验",
};

const successStatuses = new Set([
  "active", "allowed", "approved", "completed", "delivered", "enabled",
  "processed", "published", "ready", "succeeded", "success",
]);
const failureStatuses = new Set([
  "blocked", "conflict", "dead_letter", "denied", "error", "failed", "generation_failed", "high", "rejected",
]);
const pendingStatuses = new Set([
  "awaiting_review", "deferred", "degraded", "fallback", "moderate", "needs_more_context",
  "pending", "planned", "queued", "requested", "retry_scheduled", "retry_wait", "scheduled",
  "source_capture_required", "validation_scheduled",
]);
const runningStatuses = new Set([
  "committing", "denoising", "dispatching", "extracting", "generating", "in_progress", "matching", "processing", "running", "validating",
]);

export function statusLabel(value: string) {
  return Object.hasOwn(statusLabels, value) ? statusLabels[value] : value;
}

export function statusTone(value: string) {
  if (successStatuses.has(value)) return "success";
  if (failureStatuses.has(value)) return "failure";
  if (pendingStatuses.has(value)) return "pending";
  if (runningStatuses.has(value)) return "running";
  return "neutral";
}

export function param(searchParams: SearchParams, key: string) {
  const value = searchParams[key];
  return typeof value === "string" ? value : undefined;
}

export function offsetParam(searchParams: SearchParams) {
  const offset = Number(param(searchParams, "offset"));
  return Number.isSafeInteger(offset) && offset >= 0 ? Math.min(offset, 2_147_483_647) : 0;
}

export function href(query: Record<string, string | number>) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) params.set(key, String(value));
  return `/?${params}`;
}
const modelProviderLabels = new Map([
  ["environment", "跟随环境配置"],
  ["deterministic_fixture", "离线测试模型"],
  ["ollama", "Ollama"],
  ["deepseek", "DeepSeek"],
  ["longcat", "LongCat"],
]);

export function modelProviderLabel(provider: string): string {
  return modelProviderLabels.get(provider) ?? provider;
}
