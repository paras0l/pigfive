import { parseYaml } from "obsidian";
import { LearningKind } from "./sync_contracts";

const FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/u;
const LEARNING_KINDS: LearningKind[] = [
  "vocabulary", "grammar", "writing_expression", "reading_skill", "exam_skill", "writing_skill",
];

export function frontmatter(markdown: string): Record<string, unknown> {
  const match = FRONTMATTER.exec(markdown);
  if (!match) return {};
  const fields: unknown = parseYaml(match[1]);
  return fields && typeof fields === "object" && !Array.isArray(fields)
    ? fields as Record<string, unknown>
    : {};
}

export function markdownBody(markdown: string): string {
  return markdown.replace(FRONTMATTER, "");
}

export function splitScope(value: string): string[] {
  return value.split(",").map((part) => part.trim().replace(/^\/+|\/+$/gu, "")).filter(Boolean);
}

export function pathMatchesScope(path: string, scope: string): boolean {
  return path === scope || path.startsWith(`${scope}/`);
}

export function arrayStrings(value: unknown): string[] {
  if (typeof value === "string") return [value];
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

export function uniqueTags(values: string[]): string[] {
  return [...new Set(values.map((value) => value.replace(/^#/, "").trim()).filter(Boolean))];
}

export function inferKind(value: unknown, tags: string[], fallback: LearningKind = "reading_skill"): LearningKind {
  for (const candidate of [value, ...tags]) {
    if (typeof candidate !== "string") continue;
    const kind = LEARNING_KINDS.find((entry) => entry === candidate.trim().toLowerCase().replaceAll("-", "_"));
    if (kind) return kind;
  }
  return fallback;
}

export function truncate(value: string, limit: number): string {
  return Array.from(value).slice(0, limit).join("");
}

export function summarize(markdown: string, limit: number): string {
  return truncate(markdownBody(markdown)
    .replace(/```[\s\S]*?```/gu, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/gu, "$1")
    .replace(/[#>*_`]/gu, " ")
    .replace(/\s+/gu, " ")
    .trim(), limit);
}

export function safeFilename(value: string): string {
  return truncate(value.replace(/[\\/:*?"<>|#[\]^\x00-\x1f]/gu, "-").trim(), 80) || "asset";
}

export async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
