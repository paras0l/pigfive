import { App, FuzzySuggestModal, Notice, Plugin, PluginSettingTab, RequestUrlResponse, Setting, TFile, requestUrl } from "obsidian";
import { migrateLegacyLibrary } from "./legacy_migration";
import { collectEntries, createAssetNote, existingAssets, verifyAssetFile } from "./source_notes";
import { ImportResponse, PendingAssetExport, SyncSettings, WikiEdition } from "./sync_contracts";
import { sha256 } from "./sync_utils";
import { WikiArticle, knownWikiDigest, lintWiki, publishWiki, wikiArticles } from "./wiki_files";
import { CAUSAL_HEADING, INBOX_FOLDER, WIKI_INDEX } from "./wiki_paths";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8105/learner";
const DEFAULT_SETTINGS: SyncSettings = {
  apiBaseUrl: DEFAULT_API_BASE_URL,
  connectionId: "",
  syncSecret: "",
  allowedFolders: INBOX_FOLDER,
  allowedTags: "",
  maxNotes: 80,
  maxExcerptCharacters: 900,
  autoSync: true,
  wikiMigrated: false,
  lastSyncedAt: "",
  lastSyncError: "",
  lastSyncSummary: "",
  sourceHeads: {},
  scopeVersion: 0,
  studyFullHeads: {},
};

type SyncRequest = (segments: string[], body?: object, query?: string) => Promise<RequestUrlResponse>;

const SYNC_FAILURE_MESSAGES = {
  exports: "暂时无法读取待同步的学习资产。请稍后点「立即同步」重试。",
  import: "暂时无法上传笔记。请稍后点「立即同步」重试。",
  ack: "学习资产已保存在本地，PigFive 暂时无法确认。请稍后重新同步。",
  wiki: "Wiki 暂时无法更新。请稍后点「立即同步」重试。",
};
type SyncOperation = keyof typeof SYNC_FAILURE_MESSAGES;

function responseErrorDetail(response: RequestUrlResponse): unknown {
  try {
    return response.json?.detail ?? null;
  } catch {
    return null;
  }
}

function syncResponseError(
  operation: SyncOperation,
  response: RequestUrlResponse,
  detail = responseErrorDetail(response),
): Error {
  const { status } = response;
  const reason = typeof detail === "string" && /^(?:obsidian_|vault_delivery_|wiki_)[a-z_]{1,48}$/u.test(detail)
    ? detail
    : undefined;
  console.warn(`[PigFive Wiki] ${operation} failed (HTTP ${status})`, { reason });

  let message = SYNC_FAILURE_MESSAGES[operation];
  if (status === 409 && detail === "obsidian_asset_owner_conflict") {
    message = "部分笔记属于另一个 PigFive 账号。请在 PigFive Wiki 设置中填回原账号的连接 ID 和同步密钥，再点「立即同步」。";
  } else if (status === 409 && detail === "wiki_sources_changed") {
    message = "生成 Wiki 时同步内容有变化。请点「立即同步」刷新 Wiki。";
  } else if (status === 401 || status === 403) {
    message = "PigFive 无法验证当前连接。请在插件设置中核对连接 ID 和同步密钥。";
  } else if (status === 404 && operation !== "ack") {
    message = "找不到 PigFive 同步服务。请在插件设置中核对 PigFive 地址。";
  }
  return new Error(operation === "wiki" ? `学习记录已同步。${message}` : message);
}

export default class PigfiveWikiPlugin extends Plugin {
  settings: SyncSettings = { ...DEFAULT_SETTINGS };
  private running?: Promise<void>;
  private status!: HTMLElement;

  async onload(): Promise<void> {
    const stored = (await this.loadData()) ?? {};
    delete stored.libraryVersion;
    this.settings = { ...DEFAULT_SETTINGS, ...stored };
    if (/（\d{3}）。$/u.test(this.settings.lastSyncError)) {
      this.settings.lastSyncError = "上次同步未完成。请点「立即同步」查看原因。";
    }
    this.addSettingTab(new WikiSettingsTab(this.app, this));
    this.status = this.addStatusBarItem();
    this.status.setAttribute("role", "status");
    this.status.setAttribute("aria-label", "PigFive Wiki 同步状态");
    this.status.setText("PigFive Wiki");
    this.addRibbonIcon("network", "打开 PigFive Wiki", () => void this.openWiki());
    this.addCommand({ id: "open-wiki", name: "打开 Wiki", callback: () => this.openWiki() });
    this.addCommand({ id: "sync-learning-context", name: "同步学习记录并更新 Wiki", callback: () => this.sync(true) });
    this.addCommand({ id: "enrich-wiki", name: "用本地模型补充 Wiki", callback: () => this.sync(true, true) });
    this.addCommand({ id: "query-causal", name: "查询文章因果表达", callback: () => this.queryCausal() });
    this.addCommand({ id: "lint-wiki", name: "检查 Wiki 文件和链接", callback: () => this.checkWiki() });
    this.addCommand({ id: "preview-learning-context", name: "查看同步范围", callback: () => this.preview() });
    this.registerObsidianProtocolHandler("pigfive-wiki", (params) => {
      if (params.asset && /^asset_[a-zA-Z0-9_-]{1,122}$/u.test(params.asset)) {
        void this.openAsset(params.asset);
      } else {
        void this.openWiki();
      }
    });
    this.app.workspace.onLayoutReady(() => {
      if (this.settings.autoSync) void this.sync(false);
    });
    this.registerInterval(window.setInterval(() => {
      if (this.settings.autoSync && !this.running) void this.sync(false);
    }, 60_000));
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
  }

  private async prepare(): Promise<void> {
    if (this.settings.wikiMigrated) return;
    await migrateLegacyLibrary(this.app, this.settings);
    await this.saveSettings();
  }

  async sync(showNotice: boolean, enrich = false): Promise<void> {
    if (this.running) {
      if (showNotice) new Notice("PigFive Wiki 正在同步。");
      await this.running;
      if (enrich) await this.sync(showNotice, true);
      return;
    }
    const running = this.syncOnce(showNotice, enrich);
    this.running = running;
    try {
      await running;
    } finally {
      this.running = undefined;
    }
  }

  private async syncOnce(showNotice: boolean, enrich: boolean): Promise<void> {
    try {
      await this.prepare();
      if (!this.settings.connectionId || !this.settings.syncSecret) {
        if (showNotice) new Notice("请在 PigFive Wiki 设置中填写连接凭据。");
        return;
      }
      const request = this.syncRequest();
      const delivery = await this.pullAssets(request);
      const imported = await this.importNotes(request);
      const response = await request(["wiki"], {
        known_source_digest: enrich ? undefined : await knownWikiDigest(this.app.vault, this.settings),
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        enrich,
      });
      if (response.status !== 200) throw syncResponseError("wiki", response);
      const wiki = await publishWiki(this.app.vault, response.json as WikiEdition, this.settings, () => this.saveSettings());
      const summary = `接收 ${delivery.completed} 条资产 · 同步 ${imported} 篇笔记 · ${wiki}`;
      this.settings.lastSyncedAt = new Date().toISOString();
      this.settings.lastSyncSummary = summary;
      this.settings.lastSyncError = delivery.error;
      this.status.setText(delivery.error ? "PigFive Wiki · 资产待同步" : "PigFive Wiki · 已同步");
      if (showNotice) new Notice(delivery.error ? `${summary}\n${delivery.error}` : summary);
    } catch (error) {
      const message = error instanceof Error ? error.message : "PigFive Wiki 同步失败。";
      this.settings.lastSyncError = message;
      this.status.setText("PigFive Wiki · 同步需检查");
      if (showNotice) new Notice(message);
    }
    this.status.title = this.settings.lastSyncError || this.settings.lastSyncSummary;
    await this.saveSettings();
  }

  private syncRequest(): SyncRequest {
    const { apiBaseUrl, connectionId, syncSecret } = this.settings;
    let base: URL;
    try {
      base = new URL(apiBaseUrl.trim());
    } catch {
      throw new Error("PigFive 地址格式有误。请在插件设置中填入配对向导提供的地址。");
    }
    const local = ["127.0.0.1", "localhost", "[::1]"].includes(base.hostname);
    if ((base.protocol !== "https:" && !(local && base.protocol === "http:")) ||
        base.username || base.password || base.search || base.hash) {
      throw new Error("PigFive 地址须使用 HTTPS。本机地址支持 HTTP。");
    }
    const prefix = `${base.origin}${base.pathname.replace(/\/+$/u, "")}/v1/obsidian-sync/${encodeURIComponent(connectionId)}`;
    return async (segments, body, query = "") => {
      try {
        return await requestUrl({
          url: `${prefix}/${segments.map(encodeURIComponent).join("/")}${query}`,
          method: body ? "POST" : "GET",
          headers: { Authorization: `Bearer ${syncSecret}`, ...(body ? { "Content-Type": "application/json" } : {}) },
          body: body ? JSON.stringify(body) : undefined,
          throw: false,
        });
      } catch {
        const operation = segments.at(-1);
        console.warn(`[PigFive Wiki] ${operation} request failed before an HTTP response`);
        const message = "无法连接 PigFive。请检查网络和插件设置中的 PigFive 地址，再试一次。";
        throw new Error(operation === "wiki" ? `学习记录已同步。${message}` : message);
      }
    };
  }

  private async importNotes(request: SyncRequest): Promise<number> {
    for (let attempt = 0; attempt < 3; attempt++) {
      const entries = await collectEntries(this.app, this.settings);
      const response = await request(["import"], {
        schema_version: "learning-context/v1",
        scope_version: this.settings.scopeVersion,
        vault_name: this.app.vault.getName(),
        wiki_managed: true,
        entries,
      });
      if (response.status !== 200) {
        const detail = responseErrorDetail(response);
        if (response.status === 409 && detail && typeof detail === "object") {
          if ("study_body_required" in detail && typeof detail.study_body_required === "string") {
            console.info("[PigFive Wiki] import HTTP 409 (study_body_required), retrying");
            delete this.settings.studyFullHeads[detail.study_body_required];
            continue;
          }
          if ("scope_version" in detail && typeof detail.scope_version === "number") {
            console.info("[PigFive Wiki] import HTTP 409 (scope_version), retrying");
            this.settings.scopeVersion = detail.scope_version;
            continue;
          }
        }
        throw syncResponseError("import", response, detail);
      }
      const result = response.json as ImportResponse;
      if (typeof result.scope_version === "number") this.settings.scopeVersion = result.scope_version;
      this.settings.sourceHeads = { ...this.settings.sourceHeads, ...result.source_heads };
      for (const entry of entries) {
        if (result.source_heads[entry.document_id] !== entry.content_hash) continue;
        if (entry.study_full && entry.study_body !== undefined) this.settings.studyFullHeads[entry.document_id] = entry.content_hash;
        if (!entry.study_full) delete this.settings.studyFullHeads[entry.document_id];
      }
      if (result.conflicts.length) {
        const conflict = result.conflicts[0];
        const description = conflict.reason === "source_bound_to_another_vault" ? "已绑定其他 Vault" : "与服务器版本冲突";
        throw new Error(`有 ${result.conflicts.length} 篇笔记需要核对，${conflict.source_key} ${description}。`);
      }
      return result.imported;
    }
    throw new Error("本轮未能完成同步，请稍后点「立即同步」重试。");
  }

  private async pullAssets(request: SyncRequest): Promise<{ completed: number; error: string }> {
    const response = await request(["exports"], undefined, "?wiki_managed=true");
    if (response.status !== 200) throw syncResponseError("exports", response);
    const deliveries = (response.json as PendingAssetExport[]).filter((item) => item.operation === "CREATE");
    if (!deliveries.length) return { completed: 0, error: "" };
    const assets = await existingAssets(this.app, this.settings);
    let completed = 0;
    let error = "";
    for (const item of deliveries) {
      try {
        const file = assets.get(item.asset_id) ?? await createAssetNote(this.app, item);
        assets.set(item.asset_id, file);
        const content = await this.app.vault.read(file);
        if (!verifyAssetFile(content, item.asset_id)) throw new Error(`笔记资产标识不匹配：${file.path}。`);
        const ack = await request(["exports", item.asset_id, "ack"], {
          source_key: file.path,
          content_hash: await sha256(content),
          modified_at: new Date(file.stat.mtime).toISOString(),
          vault_name: this.app.vault.getName(),
          export_id: item.export_id,
          delivery_generation: item.delivery_generation,
        });
        if (ack.status < 200 || ack.status >= 300) throw syncResponseError("ack", ack);
        completed++;
      } catch (reason) {
        error ||= reason instanceof Error ? reason.message : "有学习资产等待重试。";
      }
    }
    return { completed, error };
  }

  async openWiki(): Promise<void> {
    try {
      if (!this.app.vault.getAbstractFileByPath(WIKI_INDEX)) await this.sync(true);
      const file = this.app.vault.getAbstractFileByPath(WIKI_INDEX);
      if (file instanceof TFile) await this.app.workspace.getLeaf(false).openFile(file);
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法打开 Wiki。");
    }
  }

  private async openAsset(assetId: string): Promise<void> {
    try {
      await this.sync(false);
      const file = (await existingAssets(this.app, this.settings)).get(assetId);
      if (file) await this.app.workspace.getLeaf(false).openFile(file);
      else new Notice(this.settings.lastSyncError || "这条学习资产正在等待同步。");
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法打开学习资产。");
    }
  }

  private async queryCausal(): Promise<void> {
    try {
      const articles = await wikiArticles(this.app.vault);
      if (!articles.length) {
        new Notice("Wiki 暂无阅读文章。");
        return;
      }
      new ArticlePicker(this.app, articles).open();
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法读取文章目录。");
    }
  }

  private async checkWiki(): Promise<void> {
    try {
      if (this.running) await this.running;
      const { count, problems } = await lintWiki(this.app.vault);
      new Notice(problems.length ? `Wiki 检查发现 ${problems.length} 项\n${problems.slice(0, 5).join("\n")}` : `已检查 ${count} 个 Wiki 文件，文件和链接正常。`, 9000);
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法检查 Wiki。");
    }
  }

  private async preview(): Promise<void> {
    try {
      if (this.running) await this.running;
      const notes = await collectEntries(this.app, this.settings);
      const full = notes.filter((note) => note.study_full).length;
      new Notice(`当前范围有 ${notes.length} 篇笔记，其中 ${full} 篇允许共享正文。`);
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法查看同步范围。");
    }
  }
}

class ArticlePicker extends FuzzySuggestModal<WikiArticle> {
  constructor(app: App, private readonly articles: WikiArticle[]) {
    super(app);
    this.setPlaceholder("搜索文章标题");
    this.inputEl.setAttribute("aria-label", "搜索文章标题以查看因果表达");
  }

  getItems(): WikiArticle[] { return this.articles; }
  getItemText(item: WikiArticle): string { return item.title; }
  onChooseItem(item: WikiArticle): void {
    void this.app.workspace.openLinkText(`${item.path}#${CAUSAL_HEADING}`, "");
  }
}

class WikiSettingsTab extends PluginSettingTab {
  constructor(app: App, private readonly plugin: PigfiveWikiPlugin) { super(app, plugin); }

  display(): void {
    const { containerEl, plugin } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "PigFive Wiki" });
    new Setting(containerEl).setName("学习 Wiki").setDesc("从索引进入 Schema、原文证据、词条和阅读查询。")
      .addButton((button) => button.setButtonText("打开 Wiki").onClick(() => plugin.openWiki()));
    new Setting(containerEl).setName("自动同步").setDesc("启动后及每分钟同步学习记录，来源变化时更新 Wiki。")
      .addToggle((toggle) => toggle.setValue(plugin.settings.autoSync).onChange(async (value) => {
        plugin.settings.autoSync = value;
        await plugin.saveSettings();
      }));
    new Setting(containerEl).setName("最近同步").setDesc(plugin.settings.lastSyncError || plugin.settings.lastSyncSummary || "尚未完成同步")
      .addButton((button) => button.setButtonText("立即同步").onClick(async () => {
        await plugin.sync(true);
        this.display();
      }));
    this.textSetting("允许的文件夹", "allowedFolders", "使用逗号分隔。笔记默认共享摘录，单篇可设置 pigfive_study_full 为 true。");
    this.textSetting("允许的标签", "allowedTags", "可选，使用逗号分隔。");
    this.textSetting("PigFive 地址", "apiBaseUrl", "填写配对向导提供的学习端地址。");
    this.textSetting("连接 ID", "connectionId");
    this.textSetting("同步密钥", "syncSecret");
  }

  private textSetting(name: string, key: "allowedFolders" | "allowedTags" | "apiBaseUrl" | "connectionId" | "syncSecret", description = ""): void {
    new Setting(this.containerEl).setName(name).setDesc(description).addText((text) => {
      text.inputEl.setAttribute("aria-label", name);
      if (key === "syncSecret") text.inputEl.type = "password";
      text.setValue(this.plugin.settings[key]).onChange(async (value) => {
        this.plugin.settings[key] = value;
        await this.plugin.saveSettings();
      });
    });
  }
}
