import { TFile, Vault } from "obsidian";
import { SyncSettings, WikiEdition } from "./sync_contracts";
import { sha256 } from "./sync_utils";
import { WIKI_GRAPH, WIKI_LOG, WIKI_ROOT, ensureFolder } from "./wiki_paths";

const SCHEMA = "pigfive-learning-graph/v1";
const HASH = /^[0-9a-f]{64}$/u;
const DERIVED = /^(?:wiki\/(?:Article|Word|Phrase|Clause|Error|Function|communities|weeks)\/[^/]+\.md|raw\/(?:article|error|vocabulary|annotation|capture|note|review)\/[^/]+\.(?:md|json))$/u;

interface WikiManifest {
  schema: string;
  files: Record<string, string>;
  raw_paths: Record<string, string>;
  node_paths: Record<string, string>;
  graph: { nodes: Record<string, { kind: string; label: string }>; edges: unknown[] };
  pending_batches: number;
  failed_batches: number;
}

function isGeneratedPath(path: string): boolean {
  if (path.length > 250 || path.split("/").some((part) => !part || part.startsWith("."))) return false;
  if (/[\\:*?"<>|#[\]\x00-\x1f]/u.test(path)) return false;
  return ["index.md", "schema.md", WIKI_GRAPH].includes(path) || DERIVED.test(path);
}

function manifestFrom(content: string): WikiManifest {
  const manifest = JSON.parse(content) as WikiManifest;
  if (manifest?.schema !== SCHEMA || !manifest.files || !manifest.graph?.nodes ||
      !manifest.node_paths || !manifest.raw_paths || !manifest.files["index.md"] || !manifest.files["schema.md"] ||
      Object.entries(manifest.files).some(([path, hash]) => path === WIKI_GRAPH || !isGeneratedPath(path) || !HASH.test(hash)) ||
      [...Object.values(manifest.node_paths), ...Object.values(manifest.raw_paths)].some((path) => !Object.hasOwn(manifest.files, path))) {
    throw new Error("Wiki 清单无效，请重新生成。");
  }
  return manifest;
}

export async function readManifest(vault: Vault): Promise<WikiManifest> {
  const file = vault.getAbstractFileByPath(`${WIKI_ROOT}/${WIKI_GRAPH}`);
  if (!(file instanceof TFile)) throw new Error("Wiki 尚未生成，请先同步。");
  return manifestFrom(await vault.read(file));
}

export interface WikiArticle { title: string; path: string }

export async function wikiArticles(vault: Vault): Promise<WikiArticle[]> {
  const manifest = await readManifest(vault);
  return Object.entries(manifest.graph.nodes)
    .filter(([id, node]) => node.kind === "Article" && Object.hasOwn(manifest.node_paths, id))
    .map(([id, node]) => ({ title: node.label, path: `${WIKI_ROOT}/${manifest.node_paths[id]}` }))
    .sort((left, right) => left.title.localeCompare(right.title));
}

export async function knownWikiDigest(vault: Vault, settings: SyncSettings): Promise<string | undefined> {
  if (!settings.wikiPublished || settings.wikiPending) return undefined;
  if (Object.keys(settings.wikiPublished.files).some((path) =>
    !(vault.getAbstractFileByPath(`${WIKI_ROOT}/${path}`) instanceof TFile))) return undefined;
  const file = vault.getAbstractFileByPath(`${WIKI_ROOT}/${WIKI_GRAPH}`);
  if (file instanceof TFile && await sha256(await vault.read(file)) === settings.wikiPublished.files[WIKI_GRAPH]) {
    return settings.wikiPublished.sourceDigest;
  }
  return undefined;
}

export async function publishWiki(
  vault: Vault, edition: WikiEdition, settings: SyncSettings, save: () => Promise<void>,
): Promise<string> {
  if (!edition.files) return "Wiki 已是当前版本";
  const files = edition.files;
  const manifest = manifestFrom(files[WIKI_GRAPH]);
  const hashes: Record<string, string> = {};
  if (Object.keys(files).length !== Object.keys(manifest.files).length + 1) throw new Error("Wiki 文件清单不完整。");
  for (const [path, text] of Object.entries(files)) {
    if (!isGeneratedPath(path)) throw new Error(`Wiki 文件路径无效：${path}`);
    const hash = await sha256(text);
    if (path !== WIKI_GRAPH && hash !== manifest.files[path]) throw new Error(`Wiki 文件校验失败：${path}`);
    hashes[path] = hash;
  }
  const published = settings.wikiPublished?.files ?? {};
  const pending = settings.wikiPending ?? {};
  const paths = [...new Set([...Object.keys(published), ...Object.keys(pending), ...Object.keys(hashes)])];
  const before = new Map<string, { file: TFile; content: string; hash: string }>();
  for (const path of paths) {
    if (!isGeneratedPath(path)) throw new Error(`本机 Wiki 清单路径无效：${path}`);
    const existing = vault.getAbstractFileByPath(`${WIKI_ROOT}/${path}`);
    if (!existing) continue;
    if (!(existing instanceof TFile)) throw new Error(`Wiki 文件路径已被目录占用：${path}`);
    const content = await vault.read(existing);
    const hash = await sha256(content);
    if (hash !== hashes[path] && hash !== published[path] && !pending[path]?.includes(hash)) {
      throw new Error(`Wiki 生成页有本机修改。请先把修改另存为原始笔记：${path}`);
    }
    before.set(path, { file: existing, content, hash });
  }

  // Keep the observed and intended digests so an interrupted publication can resume safely.
  settings.wikiPending = Object.fromEntries(paths.map((path) => [path, [before.get(path)?.hash, hashes[path]]
    .filter((hash): hash is string => hash !== undefined)]));
  await save();
  const replace = async (path: string): Promise<void> => {
    const previous = before.get(path);
    const target = `${WIKI_ROOT}/${path}`;
    if (previous) {
      if (previous.hash !== hashes[path]) {
        await vault.process(previous.file, (current) => {
          if (current !== previous.content || previous.file.path !== target) throw new Error(`写入期间 Wiki 文件已修改：${path}`);
          return files[path];
        });
      }
    } else {
      await ensureFolder(vault, target.substring(0, target.lastIndexOf("/")));
      await vault.create(target, files[path]);
    }
  };
  for (const path of Object.keys(files)) {
    if (path !== "index.md" && path !== WIKI_GRAPH) await replace(path);
  }
  for (const [path, previous] of before) {
    if (Object.hasOwn(hashes, path)) continue;
    if (previous.file.path !== `${WIKI_ROOT}/${path}` || await vault.read(previous.file) !== previous.content) {
      throw new Error(`清理期间 Wiki 文件已修改：${path}`);
    }
    await vault.trash(previous.file, false);
  }
  await appendLog(vault, hashes[WIKI_GRAPH], Object.keys(manifest.raw_paths).length, Object.keys(manifest.node_paths).length);
  await replace("index.md");
  await replace(WIKI_GRAPH);
  settings.wikiPublished = { sourceDigest: edition.source_digest, files: hashes };
  delete settings.wikiPending;
  await save();
  const remaining = manifest.pending_batches + manifest.failed_batches;
  return `Wiki 已更新 · ${Object.keys(manifest.node_paths).length} 个实体${remaining ? ` · ${remaining} 批可继续提取` : ""}`;
}

async function appendLog(vault: Vault, revision: string, records: number, entities: number): Promise<void> {
  const file = vault.getAbstractFileByPath(WIKI_LOG);
  const marker = `<!-- pigfive-wiki:${revision} -->`;
  const entry = `- ${new Date().toLocaleString("zh-CN", { hour12: false })} 更新 Wiki，${records} 条证据，${entities} 个实体。 ${marker}\n`;
  if (file instanceof TFile) {
    await vault.process(file, (current) => current.includes(marker) ? current : `${current.trimEnd()}\n${entry}`);
  } else if (file) {
    throw new Error("Wiki 日志路径已被目录占用。");
  } else {
    await vault.create(WIKI_LOG, `---\npigfive_sync: false\n---\n\n# Wiki 更新日志\n\n${entry}`);
  }
}

export async function lintWiki(vault: Vault): Promise<{ count: number; problems: string[] }> {
  const manifest = await readManifest(vault);
  const problems: string[] = [];
  const missingLink = new Set<string>();
  for (const [path, expected] of Object.entries(manifest.files)) {
    const file = vault.getAbstractFileByPath(`${WIKI_ROOT}/${path}`);
    if (!(file instanceof TFile)) {
      problems.push(`缺少 ${path}`);
      continue;
    }
    const content = await vault.read(file);
    if (await sha256(content) !== expected) problems.push(`生成页已修改 ${path}`);
    if (!path.startsWith("wiki/") && path !== "index.md") continue;
    for (const link of content.matchAll(/\[\[PigFive Wiki\/([^\]|#]+)(?:[^\]]*)\]\]/gu)) {
      if (!vault.getAbstractFileByPath(`${WIKI_ROOT}/${link[1]}.md`)) missingLink.add(link[1]);
    }
  }
  for (const link of missingLink) problems.push(`失效链接 ${link}`);
  return { count: Object.keys(manifest.files).length, problems };
}
