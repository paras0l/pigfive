import { App, TFile } from "obsidian";
import { fallbackDocumentId, legacyArchivePath, noteFields, upgradedTag } from "./legacy_migration";
import { LearningContextEntry, PendingAssetExport, SyncSettings } from "./sync_contracts";
import { arrayStrings, frontmatter, inferKind, markdownBody, pathMatchesScope, safeFilename, sha256, splitScope, summarize, truncate, uniqueTags } from "./sync_utils";
import { INBOX_FOLDER, WIKI_ROOT, ensureFolder } from "./wiki_paths";

const MAX_BODY_CHARACTERS = 50_000;

interface SourceNote {
  file: TFile;
  content: string;
  fields: Record<string, unknown>;
  tags: string[];
  approved: boolean;
  assetId?: string;
}

async function sourceNotes(app: App, settings: SyncSettings, includeInbox: boolean): Promise<SourceNote[]> {
  const folders = splitScope(settings.allowedFolders);
  const requestedTags = new Set(splitScope(settings.allowedTags).map((tag) => upgradedTag(tag.replace(/^#/, ""))));
  const notes: SourceNote[] = [];
  for (const file of app.vault.getMarkdownFiles()) {
    const inInbox = pathMatchesScope(file.path, INBOX_FOLDER);
    if ((!inInbox && pathMatchesScope(file.path, WIKI_ROOT)) || legacyArchivePath(file.path)) continue;
    const inFolder = folders.some((folder) => pathMatchesScope(file.path, folder));
    if (!(inFolder || requestedTags.size || (includeInbox && inInbox))) continue;
    const cache = app.metadataCache.getFileCache(file);
    const inline = uniqueTags((cache?.tags ?? []).map(({ tag }) => tag)).map(upgradedTag);
    const indexed = uniqueTags([...arrayStrings(cache?.frontmatter?.tags), ...inline]).map(upgradedTag);
    if (!(inFolder || (includeInbox && inInbox) || indexed.some((tag) => requestedTags.has(tag)))) continue;
    const content = await app.vault.read(file);
    const fields = noteFields(frontmatter(content));
    const tags = [...new Set(uniqueTags([...arrayStrings(fields.tags), ...inline]).map(upgradedTag))];
    const approved = fields.pigfive_sync !== false && (inFolder || tags.some((tag) => requestedTags.has(tag)));
    if (!approved && !(includeInbox && inInbox)) continue;
    const assetId = typeof fields.pigfive_asset_id === "string" ? fields.pigfive_asset_id : undefined;
    notes.push({ file, content, fields, tags, approved, assetId });
  }
  return notes;
}

export async function collectEntries(app: App, settings: SyncSettings): Promise<LearningContextEntry[]> {
  const notes = await sourceNotes(app, settings, false);
  const limit = Math.min(settings.maxNotes, 80);
  if (notes.length > limit) throw new Error(`同步范围有 ${notes.length} 篇笔记，上限为 ${limit} 篇。`);
  const excerptLimit = Math.min(Math.max(settings.maxExcerptCharacters, 1), 1200);
  const documents = new Map<string, string>();
  const assets = new Set<string>();
  const entries: LearningContextEntry[] = [];
  for (const { file, content, fields, tags, assetId } of notes) {
    const title = truncate(String(fields.title ?? file.basename).trim(), 240) || truncate(file.basename, 240);
    const documentId = typeof fields.pigfive_document_id === "string" ? fields.pigfive_document_id
      : assetId ?? await fallbackDocumentId(app, file);
    if (documents.has(documentId) || (assetId && assets.has(assetId))) {
      throw new Error(`同步范围内有重复的笔记标识：${file.path}。`);
    }
    documents.set(documentId, file.path);
    if (assetId) assets.add(assetId);
    const hash = await sha256(content);
    const studyFull = fields.pigfive_study_full === true;
    if (studyFull && Array.from(content).length > MAX_BODY_CHARACTERS) {
      throw new Error(`已授权正文超过 50,000 字符：${file.path}。`);
    }
    entries.push({
      source_key: file.path,
      document_id: documentId,
      base_content_hash: settings.sourceHeads[documentId],
      content_hash: hash,
      asset_id: assetId,
      title,
      kind: inferKind(fields.pigfive_kind, tags),
      tags: tags.slice(0, 24),
      excerpt: summarize(content, excerptLimit) || title,
      study_excerpt: truncate(markdownBody(content), excerptLimit),
      study_full: studyFull,
      study_body: studyFull && settings.studyFullHeads[documentId] !== hash ? content : undefined,
      modified_at: new Date(file.stat.mtime).toISOString(),
    });
  }
  return entries;
}

export async function existingAssets(app: App, settings: SyncSettings): Promise<Map<string, TFile>> {
  const assets = new Map<string, TFile>();
  for (const { file, assetId } of await sourceNotes(app, settings, true)) {
    if (!assetId) continue;
    if (assets.has(assetId)) throw new Error(`有多篇笔记使用同一个学习资产标识：${file.path}。`);
    assets.set(assetId, file);
  }
  return assets;
}

export async function createAssetNote(app: App, item: PendingAssetExport): Promise<TFile> {
  await ensureFolder(app.vault, INBOX_FOLDER);
  const filename = `${safeFilename(item.title)}-${item.asset_id.slice(-10)}.md`;
  const path = `${INBOX_FOLDER}/${filename}`;
  if (app.vault.getAbstractFileByPath(path)) throw new Error(`同步笔记的路径已被占用：${path}。`);
  const quote = JSON.stringify;
  const tags = uniqueTags(["pigfive", item.kind, ...item.tags.map(upgradedTag)]);
  const content = [
    "---",
    'pigfive_schema: "asset/v1"',
    `pigfive_asset_id: ${quote(item.asset_id)}`,
    `pigfive_kind: ${quote(item.kind)}`,
    `pigfive_source_type: ${quote(item.source_type)}`,
    `title: ${quote(item.title)}`,
    ...(item.source_task_id ? [`pigfive_source_task_id: ${quote(item.source_task_id)}`] : []),
    "tags:",
    ...tags.map((tag) => `  - ${quote(tag)}`),
    "---",
    "",
    `# ${item.title}`,
    "",
    ...(item.initial_content?.trim() ? [item.initial_content, ""] : []),
    "## 我的学习记录",
    "",
  ].join("\n");
  return app.vault.create(path, content);
}

export function verifyAssetFile(content: string, expected: string): boolean {
  return noteFields(frontmatter(content)).pigfive_asset_id === expected;
}
