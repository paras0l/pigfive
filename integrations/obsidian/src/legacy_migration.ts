import { App, TFile, TFolder } from "obsidian";
import { LearningKind, SyncSettings } from "./sync_contracts";
import { arrayStrings, frontmatter, inferKind, pathMatchesScope, sha256, splitScope } from "./sync_utils";
import { INBOX_FOLDER, ensureFolder } from "./wiki_paths";

const LEGACY_ROOT = "BinnAgentX";
const ARCHIVE_ROOT = "PigFive 旧库存档";
const MIGRATED_INBOX = `${INBOX_FOLDER}/历史笔记`;
const LEGACY_SNIPPET = "binnagentx-spaced-repetition";
const FIELDS = ["schema", "asset_id", "document_id", "kind", "source_type", "source_task_id", "study_full", "sync"];
const LEGACY_GUIDES = new Set(["00-Dashboard", "Dashboard", "使用指南", "Spaced Repetition 使用指南"]);
const LEGACY_EXAMPLES = new Set([
  "00-Inbox/收集箱使用说明.md",
  "01-Vocabulary/resilient.md",
  "01-Vocabulary/Spaced Repetition 闪卡示例.md",
  "02-Grammar/although 与 despite.md",
  "03-Reading/阅读笔记示例.md",
  "04-Writing/写作练习示例.md",
]);
const LEGACY_KINDS: Record<string, LearningKind> = {
  "01-Vocabulary": "vocabulary",
  "02-Grammar": "grammar",
  "03-Reading": "reading_skill",
  "04-Writing": "writing_expression",
};

export function noteFields(fields: Record<string, unknown>): Record<string, unknown> {
  return { ...Object.fromEntries(FIELDS.map((field) => [`pigfive_${field}`, fields[`binnagent_${field}`]])), ...fields };
}

export function upgradedTag(tag: string): string {
  if (tag === "binnagent") return "pigfive";
  return tag.replace(/^binnagent-/u, "pigfive-").replace(/^flashcards\/binnagentx(?=\/|$)/u, "flashcards/pigfive");
}

export function legacyArchivePath(path: string): boolean {
  const root = path.split("/")[0];
  return root === ARCHIVE_ROOT || root.startsWith(`${ARCHIVE_ROOT} `);
}

export async function fallbackDocumentId(app: App, file: TFile): Promise<string> {
  return `obsidian_${(await sha256(`${app.vault.getName()}:${file.stat.ctime}`)).slice(0, 40)}`;
}

export async function migrateLegacyLibrary(app: App, settings: SyncSettings): Promise<void> {
  if (settings.wikiMigrated) return;
  await ensureFolder(app.vault, INBOX_FOLDER);
  let archive = ARCHIVE_ROOT;
  for (let suffix = 2; app.vault.getAbstractFileByPath(archive); suffix++) archive = `${ARCHIVE_ROOT} ${suffix}`;
  const legacy = app.vault.getAbstractFileByPath(LEGACY_ROOT);
  if (legacy instanceof TFolder) {
    const wholeLibrary = splitScope(settings.allowedFolders).includes(LEGACY_ROOT);
    const notes = app.vault.getMarkdownFiles().filter((file) => {
      if (!pathMatchesScope(file.path, LEGACY_ROOT) || LEGACY_GUIDES.has(file.basename)) return false;
      const category = file.path.split("/")[1];
      return !["05-Templates", "Templates", "06-Attachments"].includes(category);
    });
    for (const file of notes) {
      const relative = file.path.slice(LEGACY_ROOT.length + 1);
      const fields = noteFields(frontmatter(await app.vault.read(file)));
      if (LEGACY_EXAMPLES.has(relative) && fields.pigfive_sync === false) continue;
      const documentId = fields.pigfive_document_id ?? fields.pigfive_asset_id ?? await fallbackDocumentId(app, file);
      const kind = inferKind(fields.pigfive_kind, arrayStrings(fields.tags), LEGACY_KINDS[relative.split("/")[0]]);
      let path = `${MIGRATED_INBOX}/${wholeLibrary ? file.name : relative}`;
      if (wholeLibrary && app.vault.getAbstractFileByPath(path)) {
        path = `${MIGRATED_INBOX}/${file.basename}-${(await sha256(relative)).slice(0, 10)}.md`;
      }
      if (app.vault.getAbstractFileByPath(path)) throw new Error(`历史笔记的目标路径已存在：${path}`);
      await ensureFolder(app.vault, path.substring(0, path.lastIndexOf("/")));
      await app.fileManager.processFrontMatter(file, (current) => {
        for (const field of FIELDS) {
          const oldKey = `binnagent_${field}`;
          const newKey = `pigfive_${field}`;
          if (Object.hasOwn(current, oldKey)) {
            current[newKey] ??= current[oldKey];
            delete current[oldKey];
          }
        }
        current.pigfive_document_id ??= documentId;
        current.pigfive_kind = kind;
        if (current.inbox_status === "unprocessed") delete current.inbox_status;
        if (Array.isArray(current.tags)) current.tags = current.tags.map((tag: unknown) =>
          typeof tag === "string" ? upgradedTag(tag) : tag);
        if (typeof current.tags === "string") current.tags = upgradedTag(current.tags);
      });
      await app.fileManager.renameFile(file, path);
    }
    await app.fileManager.renameFile(legacy, archive);
  }
  await removeLegacyPreferences(app);
  const snippet = `${app.vault.configDir}/snippets/${LEGACY_SNIPPET}.css`;
  if (await app.vault.adapter.exists(snippet)) {
    await ensureFolder(app.vault, archive);
    await app.vault.adapter.rename(snippet, `${archive}/${LEGACY_SNIPPET}.css`);
  }
  settings.allowedFolders = splitScope(settings.allowedFolders).map((folder) => {
    if (folder === LEGACY_ROOT) return INBOX_FOLDER;
    if (!pathMatchesScope(folder, LEGACY_ROOT)) return folder;
    return MIGRATED_INBOX + folder.slice(LEGACY_ROOT.length);
  }).join(", ");
  settings.allowedTags = splitScope(settings.allowedTags).map((tag) => upgradedTag(tag.replace(/^#/, ""))).join(", ");
  settings.wikiMigrated = true;
}

async function removeLegacyPreferences(app: App): Promise<void> {
  const update = async (filename: string, change: (settings: Record<string, unknown>) => void) => {
    const path = `${app.vault.configDir}/${filename}`;
    if (!(await app.vault.adapter.exists(path))) return;
    await app.vault.adapter.process(path, (content) => {
      const settings = JSON.parse(content) as Record<string, unknown>;
      const before = JSON.stringify(settings);
      change(settings);
      return before === JSON.stringify(settings) ? content : `${JSON.stringify(settings, null, 2)}\n`;
    });
  };
  await update("templates.json", (settings) => {
    if (settings.folder === `${LEGACY_ROOT}/05-Templates`) delete settings.folder;
  });
  await update("app.json", (settings) => {
    if (settings.attachmentFolderPath === `${LEGACY_ROOT}/06-Attachments`) delete settings.attachmentFolderPath;
  });
  await update("appearance.json", (settings) => {
    if (Array.isArray(settings.enabledCssSnippets)) {
      settings.enabledCssSnippets = settings.enabledCssSnippets.filter((name) => name !== LEGACY_SNIPPET);
    }
  });
}
