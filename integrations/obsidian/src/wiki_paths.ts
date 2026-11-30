import { TFolder, Vault } from "obsidian";

export const WIKI_ROOT = "PigFive Wiki";
export const INBOX_FOLDER = `${WIKI_ROOT}/raw/inbox`;
export const WIKI_INDEX = `${WIKI_ROOT}/index.md`;
export const WIKI_GRAPH = "graph.json";
export const WIKI_LOG = `${WIKI_ROOT}/log.md`;
export const CAUSAL_HEADING = "这篇阅读里有哪些因果表达？";

export async function ensureFolder(vault: Vault, path: string): Promise<void> {
  if (!path) return;
  const existing = vault.getAbstractFileByPath(path);
  if (existing instanceof TFolder) return;
  if (existing) throw new Error(`目录路径已被文件占用：${path}`);
  await ensureFolder(vault, path.substring(0, path.lastIndexOf("/")));
  try {
    await vault.createFolder(path);
  } catch (error) {
    if (!(vault.getAbstractFileByPath(path) instanceof TFolder)) throw error;
  }
}
