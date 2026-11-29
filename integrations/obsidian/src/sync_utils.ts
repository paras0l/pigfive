import { App, TFile } from "obsidian";
import {
  LIBRARY_NOTES,
  LIBRARY_ROOT,
  TEMPLATE_FOLDER,
} from "./library_assets";
import { LearningKind, OrganizationPlan } from "./sync_contracts";

export function summarizeOrganization(plan: OrganizationPlan | null, organized: number): string {
  if (!plan) return "本轮没有排队的 Inbox 整理任务。";
  if (plan.status === "noop") return "Inbox 中没有待整理笔记。";
  if (plan.status === "queued") {
    return (
      `Inbox 有 ${plan.inbox_count} 条待整理笔记，可靠分类 ${plan.classified_count} 条；` +
      "本轮未移动，任务会在下次同步重试。"
    );
  }
  const folderLabels: Record<string, string> = {
    [`${LIBRARY_ROOT}/01-Vocabulary`]: "词汇",
    [`${LIBRARY_ROOT}/02-Grammar`]: "语法",
    [`${LIBRARY_ROOT}/03-Reading`]: "阅读",
    [`${LIBRARY_ROOT}/04-Writing`]: "写作",
  };
  const counts = new Map<string, number>();
  for (const action of plan.actions) {
    const label = folderLabels[action.target_folder] ?? action.target_folder;
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  const destinations = [...counts.entries()]
    .map(([label, count]) => `${label} ${count} 条`)
    .join("、");
  return `整理完成：移动 ${organized} 条 Inbox 笔记（${destinations}）。`;
}

export function splitScope(value: string): string[] {
  return value
    .split(",")
    .map((part) => part.trim().replace(/^\/+|\/+$/g, ""))
    .filter(Boolean);
}

export function arrayStrings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : typeof value === "string"
      ? [value]
      : [];
}

export function uniqueStrings(values: string[]): string[] {
  return [...new Set(values.map((value) => value.replace(/^#/, "").trim()).filter(Boolean))];
}

export function pathMatchesScope(path: string, scope: string): boolean {
  return path === scope || path.startsWith(`${scope}/`);
}

export function isAllowed(file: TFile, folders: string[], tags: string[], app: App): boolean {
  const cache = app.metadataCache.getFileCache(file);
  if (
    file.path.startsWith(`${TEMPLATE_FOLDER}/`) ||
    file.path.startsWith("BinnAgentX/Templates/") ||
    file.basename === "Dashboard" ||
    file.basename === "00-Dashboard" ||
    Object.prototype.hasOwnProperty.call(LIBRARY_NOTES, file.path) ||
    cache?.frontmatter?.binnagent_sync === false
  )
    return false;
  const pathAllowed = folders.some((folder) => pathMatchesScope(file.path, folder));
  const fileTags = uniqueStrings([
    ...(cache?.tags ?? []).map((tag) => tag.tag),
    ...arrayStrings(cache?.frontmatter?.tags),
  ]);
  return pathAllowed || tags.some((tag) => fileTags.includes(tag));
}

const LEARNING_KINDS: LearningKind[] = [
  "vocabulary",
  "grammar",
  "writing_expression",
  "reading_skill",
  "exam_skill",
  "writing_skill",
];

function normalizeKind(value: unknown): LearningKind | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = value.trim().toLowerCase().replaceAll("-", "_");
  return LEARNING_KINDS.find((kind) => kind === normalized);
}

export function inferKind(value: unknown, tags: string[]): LearningKind {
  return normalizeKind(value) ?? tags.map(normalizeKind).find(Boolean) ?? "reading_skill";
}

export function updateManagedDashboardLinks(markdown: string, sourcePath: string): string {
  let updated = markdown
    .replaceAll("BinnAgentX/01-Vocabulary/Dashboard", "BinnAgentX/01-Vocabulary/00-Dashboard")
    .replaceAll("BinnAgentX/02-Grammar/Dashboard", "BinnAgentX/02-Grammar/00-Dashboard")
    .replaceAll("../01-Vocabulary/Dashboard", "../01-Vocabulary/00-Dashboard")
    .replaceAll("../02-Grammar/Dashboard", "../02-Grammar/00-Dashboard")
    .replaceAll("[[01-Vocabulary/Dashboard", "[[01-Vocabulary/00-Dashboard")
    .replaceAll("[[02-Grammar/Dashboard", "[[02-Grammar/00-Dashboard")
    .replaceAll("[[Dashboard|总 Dashboard", "[[00-Dashboard|总 Dashboard")
    .replaceAll(
      'WHERE file.name != "Dashboard" AND !contains(file.path, "/05-Templates/")',
      'WHERE file.name != "00-Dashboard" AND file.name != "Dashboard" AND !contains(file.path, "/05-Templates/")',
    );
  if (
    sourcePath.startsWith(`${LIBRARY_ROOT}/01-Vocabulary/`) ||
    sourcePath.startsWith(`${LIBRARY_ROOT}/02-Grammar/`)
  ) {
    updated = updated.replaceAll("[[Dashboard]]", "[[00-Dashboard]]");
  }
  if (sourcePath.endsWith("/Dashboard.md") || sourcePath.endsWith("/00-Dashboard.md")) {
    updated = updated.replaceAll(
      'WHERE file.name != "Dashboard"',
      'WHERE file.name != "00-Dashboard" AND file.name != "Dashboard"',
    );
  }
  return updated;
}

export function summarize(markdown: string, limit: number): string {
  return markdown
    .replace(/^---[\s\S]*?---\s*/u, "")
    .replace(/```[\s\S]*?```/gu, "")
    .replace(/!?(\[([^\]]*)\]\([^)]*\))/gu, "$2")
    .replace(/[#>*_`]/gu, " ")
    .replace(/\s+/gu, " ")
    .trim()
    .slice(0, limit);
}

export function safeFilename(value: string): string {
  return (
    value
      .replace(/[\\/:*?"<>|]/g, "-")
      .trim()
      .slice(0, 80) || "asset"
  );
}

export function yamlString(value: string): string {
  return value.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

export async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
