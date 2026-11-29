import { App, Notice, Plugin, PluginSettingTab, Setting, TFile, requestUrl } from "obsidian";
import {
  ATTACHMENT_FOLDER,
  BIDIRECTIONAL_VOCABULARY_TEMPLATE,
  CURRENT_LIBRARY_VERSION,
  DASHBOARD_MIGRATIONS,
  INBOX_FOLDER,
  LEARNING_TEMPLATES,
  LEGACY_VOCABULARY_TEMPLATE,
  LIBRARY_FOLDERS,
  LIBRARY_NOTES,
  LIBRARY_ROOT,
  REVIEW_STYLE_SNIPPET,
  REVIEW_STYLE_SNIPPET_NAME,
  SIMPLE_VOCABULARY_TEMPLATE,
  TEMPLATE_FOLDER,
  VOCABULARY_TEMPLATE,
} from "./library_assets";
import {
  ImportResponse,
  LearningContextEntry,
  OrganizationPlan,
  PendingAssetExport,
  SyncSettings,
} from "./sync_contracts";
import {
  arrayStrings,
  inferKind,
  isAllowed,
  pathMatchesScope,
  safeFilename,
  sha256,
  splitScope,
  summarize,
  summarizeOrganization,
  uniqueStrings,
  updateManagedDashboardLinks,
  yamlString,
} from "./sync_utils";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8105/learner";

const DEFAULT_SETTINGS: SyncSettings = {
  apiBaseUrl: DEFAULT_API_BASE_URL,
  connectionId: "",
  syncSecret: "",
  allowedFolders: LIBRARY_ROOT,
  allowedTags: "",
  maxNotes: 80,
  maxExcerptCharacters: 900,
  autoSync: true,
  libraryVersion: 0,
  lastSyncedAt: "",
  lastSyncError: "",
  lastSyncSummary: "",
  sourceHeads: {},
  scopeVersion: 0,
  studyFullHeads: {},
};

export default class PigfiveLearningSyncPlugin extends Plugin {
  settings: SyncSettings = DEFAULT_SETTINGS;
  private syncInProgress = false;

  async onload(): Promise<void> {
    await this.loadSettings();
    this.addSettingTab(new PigfiveSettingTab(this.app, this));
    this.addCommand({
      id: "preview-learning-context",
      name: "Preview learning context",
      callback: () => this.preview(),
    });
    this.addCommand({
      id: "sync-learning-context",
      name: "Sync approved learning context",
      callback: () => this.sync(),
    });
    this.addCommand({
      id: "install-learning-templates",
      name: "Initialize the learning library",
      callback: () => this.initializeLearningLibrary(),
    });
    this.app.workspace.onLayoutReady(() => {
      void this.handleLayoutReady();
    });
    this.registerInterval(
      window.setInterval(() => {
        if (this.settings.autoSync) void this.sync(false);
      }, 60_000),
    );
  }

  async loadSettings(): Promise<void> {
    this.settings = { ...DEFAULT_SETTINGS, ...(await this.loadData()) };
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
  }

  private async handleLayoutReady(): Promise<void> {
    if (this.settings.libraryVersion < CURRENT_LIBRARY_VERSION) {
      try {
        await this.initializeLearningLibrary(false);
      } catch (error) {
        const message = error instanceof Error ? error.message : "未知错误";
        new Notice(`学习库初始化失败：${message}`);
      }
    }
    if (this.settings.autoSync) await this.sync(false);
  }

  private async collectEntriesAsync(
    fullContentSourceKeys: Set<string> = new Set(),
  ): Promise<LearningContextEntry[]> {
    const folders = splitScope(this.settings.allowedFolders);
    const tags = splitScope(this.settings.allowedTags).map((tag) => tag.replace(/^#/, ""));
    if (!folders.length && !tags.length) return [];
    const files = this.app.vault
      .getMarkdownFiles()
      .filter((file) => isAllowed(file, folders, tags, this.app));
    if (files.length > this.settings.maxNotes)
      throw new Error(
        `匹配到 ${files.length} 篇笔记，请缩小范围（上限 ${this.settings.maxNotes}）`,
      );
    return Promise.all(
      files.map(async (file) => {
        const cache = this.app.metadataCache.getFileCache(file);
        const frontmatter = cache?.frontmatter ?? {};
        const tags = uniqueStrings([
          ...arrayStrings(frontmatter.tags),
          ...(cache?.tags ?? []).map((tag) => tag.tag.replace(/^#/, "")),
        ]);
        const content = await this.app.vault.read(file);
        const contentHash = await sha256(content);
        const assetId =
          typeof frontmatter.binnagent_asset_id === "string"
            ? frontmatter.binnagent_asset_id
            : undefined;
        const documentId =
          typeof frontmatter.binnagent_document_id === "string"
            ? frontmatter.binnagent_document_id
            : (assetId ??
              `obsidian_${(await sha256(`${this.app.vault.getName()}:${file.stat.ctime}`)).slice(0, 40)}`);
        const includeStudyBody = frontmatter.binnagent_study_full === true;
        if (includeStudyBody && [...content].length > 50_000)
          throw new Error(`专题笔记超过 50,000 字符，请拆分：${file.path}`);
        const parentPath = file.path.slice(0, file.path.lastIndexOf("/") + 1);
        const scopePrefix =
          folders.find((folder) => pathMatchesScope(file.path, folder)) ??
          (parentPath || file.path);
        return {
          source_key: file.path,
          document_id: documentId,
          content_hash: contentHash,
          ...(this.settings.sourceHeads[documentId]
            ? { base_content_hash: this.settings.sourceHeads[documentId] }
            : {}),
          asset_id: assetId,
          title: String(frontmatter.title ?? file.basename),
          kind: inferKind(frontmatter.binnagent_kind, tags),
          tags,
          excerpt: summarize(content, this.settings.maxExcerptCharacters) || file.basename,
          study_excerpt: content.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/u, "").slice(0, this.settings.maxExcerptCharacters),
          study_full: includeStudyBody,
          ...(includeStudyBody && this.settings.studyFullHeads[documentId] !== contentHash
            ? { study_body: content } : {}),
          modified_at: new Date(file.stat.mtime).toISOString(),
          ...(fullContentSourceKeys.has(file.path)
            ? {
                authorized_content: {
                  scope_prefix: scopePrefix,
                  content,
                  content_hash: contentHash,
                },
              }
            : {}),
        };
      }),
    );
  }

  private async preview(): Promise<void> {
    try {
      const entries = await this.collectEntriesAsync();
      new Notice(
        `将同步 ${entries.length} 条学习上下文：${
          entries
            .slice(0, 4)
            .map((entry) => entry.title)
            .join("、") || "无"
        }`,
      );
    } catch (error) {
      new Notice(error instanceof Error ? error.message : "无法预览同步范围");
    }
  }

  async initializeLearningLibrary(showNotice = true): Promise<void> {
    let installed = 0;
    if (!this.app.vault.getAbstractFileByPath(LIBRARY_ROOT)) {
      await this.app.vault.createFolder(LIBRARY_ROOT);
      installed += 1;
    }
    for (const name of LIBRARY_FOLDERS) {
      const folder = `${LIBRARY_ROOT}/${name}`;
      if (!this.app.vault.getAbstractFileByPath(folder)) {
        await this.app.vault.createFolder(folder);
        installed += 1;
      }
    }
    installed += await this.migrateManagedDashboards();
    await this.rewriteManagedDashboardLinks();
    installed += await this.migrateManagedVocabularyTemplate();
    for (const [name, content] of Object.entries(LEARNING_TEMPLATES)) {
      if (!this.app.vault.getAbstractFileByPath(`${TEMPLATE_FOLDER}/${name}`)) {
        await this.app.vault.create(`${TEMPLATE_FOLDER}/${name}`, content);
        installed += 1;
      }
    }
    for (const [path, content] of Object.entries(LIBRARY_NOTES)) {
      if (!this.app.vault.getAbstractFileByPath(path)) {
        await this.app.vault.create(path, content);
        installed += 1;
      }
    }
    installed += await this.migrateSpacedRepetitionGuide();
    await this.configureObsidianFolders();
    installed += await this.installReviewStyleSnippet();
    this.settings.libraryVersion = CURRENT_LIBRARY_VERSION;
    await this.saveSettings();
    if (showNotice) {
      new Notice(
        installed
          ? `学习库已初始化（补齐或更新 ${installed} 项）`
          : "学习库已就绪",
      );
    }
  }

  private async migrateSpacedRepetitionGuide(): Promise<number> {
    const path = `${LIBRARY_ROOT}/Spaced Repetition 使用指南.md`;
    const file = this.app.vault.getAbstractFileByPath(path);
    if (!(file instanceof TFile)) return 0;
    const content = await this.app.vault.read(file);
    const legacyIntroduction =
      "BinnAgentX Learning Sync 负责把学习材料整理到这个 Vault；社区插件 **Spaced Repetition** 负责判断哪些闪卡今天需要复习。BinnAgentX 不会替你安装社区插件，下面的设置只需完成一次。";
    const legacyInstallation = `1. 打开 Obsidian 的 **设置 → 第三方插件（Community plugins）**。
2. 如果仍处于受限模式，按 Obsidian 提示关闭受限模式。
3. 点击“浏览”，搜索 **Spaced Repetition**，安装并启用它。
4. 初次使用不需要修改算法或分隔符设置，保留默认值即可。`;
    if (!content.includes(legacyIntroduction) || !content.includes(legacyInstallation)) return 0;
    const updated = content
      .replace(
        legacyIntroduction,
        "BinnAgentX Learning Sync 负责把学习材料整理到这个 Vault；社区插件 **Spaced Repetition** 负责判断哪些闪卡今天需要复习。BinnAgentX 不会自动下载、安装或启用任何第三方社区插件。",
      )
      .replace(
        legacyInstallation,
        `1. 打开 Obsidian 的 **设置 → 第三方插件（Community plugins）**。
2. 如果仍处于受限模式，按 Obsidian 提示关闭受限模式。
3. 点击“浏览”，搜索 **Spaced Repetition**，核对发布者与权限后由你手动安装并启用。
4. 初次使用不需要修改算法或分隔符设置，保留默认值即可。`,
      );
    await this.app.vault.modify(file, updated);
    return 1;
  }

  private async migrateManagedDashboards(): Promise<number> {
    let migrated = 0;
    for (const [legacyPath, targetPath] of DASHBOARD_MIGRATIONS) {
      const legacy = this.app.vault.getAbstractFileByPath(legacyPath);
      if (!(legacy instanceof TFile) || this.app.vault.getAbstractFileByPath(targetPath)) continue;
      await this.app.vault.rename(legacy, targetPath);
      migrated += 1;
    }
    return migrated;
  }

  private async migrateManagedVocabularyTemplate(): Promise<number> {
    const path = `${TEMPLATE_FOLDER}/词汇.md`;
    const file = this.app.vault.getAbstractFileByPath(path);
    if (!(file instanceof TFile)) return 0;
    const content = await this.app.vault.read(file);
    if (
      content !== LEGACY_VOCABULARY_TEMPLATE &&
      content !== BIDIRECTIONAL_VOCABULARY_TEMPLATE &&
      content !== SIMPLE_VOCABULARY_TEMPLATE
    )
      return 0;
    await this.app.vault.modify(file, VOCABULARY_TEMPLATE);
    return 1;
  }

  private async rewriteManagedDashboardLinks(): Promise<void> {
    const files = this.app.vault
      .getMarkdownFiles()
      .filter(
        (file) => file.path === `${LIBRARY_ROOT}.md` || file.path.startsWith(`${LIBRARY_ROOT}/`),
      );
    for (const file of files) {
      const content = await this.app.vault.read(file);
      const updated = updateManagedDashboardLinks(content, file.path);
      if (updated !== content) await this.app.vault.modify(file, updated);
    }
  }

  private async configureObsidianFolders(): Promise<void> {
    const configurableVault = this.app.vault as typeof this.app.vault & {
      setConfig?: (key: string, value: unknown) => void;
    };
    if (typeof configurableVault.setConfig === "function") {
      configurableVault.setConfig("attachmentFolderPath", ATTACHMENT_FOLDER);
    } else {
      await this.mergeConfigFile(`${this.app.vault.configDir}/app.json`, {
        attachmentFolderPath: ATTACHMENT_FOLDER,
      });
    }
    await this.mergeConfigFile(`${this.app.vault.configDir}/templates.json`, {
      folder: TEMPLATE_FOLDER,
    });
  }

  private async installReviewStyleSnippet(): Promise<number> {
    const adapter = this.app.vault.adapter;
    const snippetFolder = `${this.app.vault.configDir}/snippets`;
    const snippetPath = `${snippetFolder}/${REVIEW_STYLE_SNIPPET_NAME}.css`;
    let changed = 0;
    if (!(await adapter.exists(snippetFolder))) {
      await adapter.mkdir(snippetFolder);
    }
    if (!(await adapter.exists(snippetPath))) {
      await adapter.write(snippetPath, REVIEW_STYLE_SNIPPET);
      changed += 1;
    }

    const appearancePath = `${this.app.vault.configDir}/appearance.json`;
    let appearance: Record<string, unknown> = {};
    if (await adapter.exists(appearancePath)) {
      const raw = await adapter.read(appearancePath);
      try {
        const parsed: unknown = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          appearance = parsed as Record<string, unknown>;
        }
      } catch {
        throw new Error(`无法启用 BinnAgentX 闪卡样式：${appearancePath} 不是有效的 JSON`);
      }
    }
    const enabled = arrayStrings(appearance.enabledCssSnippets);
    if (!enabled.includes(REVIEW_STYLE_SNIPPET_NAME)) {
      await adapter.write(
        appearancePath,
        `${JSON.stringify(
          {
            ...appearance,
            enabledCssSnippets: [...enabled, REVIEW_STYLE_SNIPPET_NAME],
          },
          null,
          2,
        )}\n`,
      );
      changed += 1;
    }
    return changed;
  }

  private async mergeConfigFile(path: string, patch: Record<string, unknown>): Promise<void> {
    const adapter = this.app.vault.adapter;
    let current: Record<string, unknown> = {};
    if (await adapter.exists(path)) {
      const raw = await adapter.read(path);
      try {
        const parsed: unknown = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          current = parsed as Record<string, unknown>;
        }
      } catch {
        throw new Error(`无法更新 Obsidian 配置：${path} 不是有效的 JSON`);
      }
    }
    const updated = { ...current, ...patch };
    if (JSON.stringify(updated) !== JSON.stringify(current)) {
      await adapter.write(path, `${JSON.stringify(updated, null, 2)}\n`);
    }
  }

  private async sync(showNotice = true): Promise<void> {
    if (!this.settings.connectionId || !this.settings.syncSecret) {
      if (showNotice) new Notice("请先在插件设置中填写 pigfive 连接凭据");
      return;
    }
    if (this.syncInProgress) return;
    this.syncInProgress = true;
    try {
      const exported = await this.pullPendingAssets();
      const entries = await this.collectEntriesAsync();
      let result = await this.importEntries(entries);
      const requested = new Set(result.organization?.needs_full_content_source_keys ?? []);
      if (requested.size) {
        const authorizedEntries = await this.collectEntriesAsync(requested);
        const missing = [...requested].filter(
          (sourceKey) =>
            !authorizedEntries.some(
              (entry) => entry.source_key === sourceKey && entry.authorized_content,
            ),
        );
        if (missing.length) throw new Error(`无法读取服务器请求的授权原文：${missing.join("、")}`);
        result = await this.importEntries(authorizedEntries);
      }
      const organized = await this.applyOrganizationPlan(result.organization);
      const organizationSummary = summarizeOrganization(result.organization, organized);
      const syncSummary =
        `接收 ${exported} 条资产，上传 ${entries.length} 条学习上下文；` + organizationSummary;
      this.settings.lastSyncedAt = new Date().toISOString();
      this.settings.lastSyncError = "";
      this.settings.lastSyncSummary = syncSummary;
      await this.saveSettings();
      if (showNotice) new Notice(`双向同步完成：${syncSummary}`);
    } catch (error) {
      const message = error instanceof Error ? error.message : "同步失败";
      this.settings.lastSyncError = message;
      await this.saveSettings();
      if (showNotice) new Notice(message);
    } finally {
      this.syncInProgress = false;
    }
  }

  private syncUrl(...segments: string[]): string {
    const errorMessage = "请填写有效的 pigfive HTTP 或 HTTPS 地址";
    let base: URL;
    try {
      base = new URL(this.settings.apiBaseUrl.trim());
    } catch {
      throw new Error(errorMessage);
    }
    if (
      !["http:", "https:"].includes(base.protocol) ||
      base.username ||
      base.password ||
      base.search ||
      base.hash
    ) {
      throw new Error(errorMessage);
    }
    const path = [this.settings.connectionId, ...segments].map(encodeURIComponent).join("/");
    return `${base.origin}${base.pathname.replace(/\/+$/, "")}/v1/obsidian-sync/${path}`;
  }

  private async importEntries(entries: LearningContextEntry[]): Promise<ImportResponse> {
    const response = await requestUrl({
      url: this.syncUrl("import"),
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.settings.syncSecret}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        schema_version: "learning-context/v1",
        scope_version: this.settings.scopeVersion,
        vault_name: this.app.vault.getName(),
        entries,
      }),
      throw: false,
    });
    if (response.status === 409 && typeof response.json?.detail?.study_body_required === "string") {
      delete this.settings.studyFullHeads[response.json.detail.study_body_required];
      throw new Error("笔记正文版本需要重新同步。");
    }
    if (response.status === 409 && typeof response.json?.detail?.scope_version === "number") {
      this.settings.scopeVersion = response.json.detail.scope_version;
      throw new Error("同步范围版本已更新，下次同步会重新读取本机范围。");
    }
    if (response.status < 200 || response.status >= 300)
      throw new Error(`pigfive 拒绝同步（${response.status}）`);
    const result = response.json as ImportResponse;
    if (typeof result.scope_version === "number") this.settings.scopeVersion = result.scope_version;
    this.settings.sourceHeads = { ...this.settings.sourceHeads, ...result.source_heads };
    for (const entry of entries) {
      if (result.source_heads[entry.document_id] !== entry.content_hash) continue;
      if (entry.study_full && entry.study_body !== undefined)
        this.settings.studyFullHeads[entry.document_id] = entry.content_hash;
      if (!entry.study_full) delete this.settings.studyFullHeads[entry.document_id];
    }
    if (result.conflicts.length) {
      throw new Error(
        `检测到 ${result.conflicts.length} 条来源修订冲突，已保留服务器当前版本：${result.conflicts
          .slice(0, 3)
          .map((item) => item.source_key)
          .join("、")}`,
      );
    }
    return result;
  }

  private async applyOrganizationPlan(plan: OrganizationPlan | null): Promise<number> {
    if (plan?.status !== "planned" || !plan.actions.length) return 0;
    const allowedTargets = new Set([
      `${LIBRARY_ROOT}/01-Vocabulary`,
      `${LIBRARY_ROOT}/02-Grammar`,
      `${LIBRARY_ROOT}/03-Reading`,
      `${LIBRARY_ROOT}/04-Writing`,
    ]);
    const completed: string[] = [];
    const completedSourceKeys: Record<string, string> = {};
    for (const action of plan.actions) {
      if (!action.source_key.startsWith(`${INBOX_FOLDER}/`)) continue;
      if (!allowedTargets.has(action.target_folder)) continue;
      const fileName = action.source_key.slice(action.source_key.lastIndexOf("/") + 1);
      const extensionIndex = fileName.lastIndexOf(".");
      const baseName = extensionIndex > 0 ? fileName.slice(0, extensionIndex) : fileName;
      const extension = extensionIndex > 0 ? fileName.slice(extensionIndex + 1) : "md";
      const basePath = `${action.target_folder}/${fileName}`;
      const retryPath = `${action.target_folder}/${baseName}-${action.action_id.slice(0, 6)}.${extension}`;
      const source = this.app.vault.getAbstractFileByPath(action.source_key);
      if (!(source instanceof TFile)) {
        if (
          this.app.vault.getAbstractFileByPath(basePath) instanceof TFile ||
          this.app.vault.getAbstractFileByPath(retryPath) instanceof TFile
        ) {
          completed.push(action.action_id);
          completedSourceKeys[action.action_id] =
            this.app.vault.getAbstractFileByPath(basePath) instanceof TFile ? basePath : retryPath;
        }
        continue;
      }
      const targetPath = this.app.vault.getAbstractFileByPath(basePath) ? retryPath : basePath;
      if (this.app.vault.getAbstractFileByPath(targetPath)) continue;
      await this.app.vault.rename(source, targetPath);
      completed.push(action.action_id);
      completedSourceKeys[action.action_id] = targetPath;
    }
    if (completed.length !== plan.actions.length) {
      throw new Error("Inbox 整理未全部完成；未移动的笔记会保留在原处，下次同步重试");
    }
    const response = await requestUrl({
      url: this.syncUrl("organizer-runs", plan.run_id, "ack"),
      method: "POST",
      headers: {
        Authorization: `Bearer ${this.settings.syncSecret}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        completed_action_ids: completed,
        completed_source_keys: completedSourceKeys,
      }),
      throw: false,
    });
    if (response.status < 200 || response.status >= 300)
      throw new Error(`Inbox 整理回执失败（${response.status}）`);
    return completed.length;
  }

  private async pullPendingAssets(): Promise<number> {
    const headers = { Authorization: `Bearer ${this.settings.syncSecret}` };
    const response = await requestUrl({
      url: this.syncUrl("exports"),
      method: "GET",
      headers,
      throw: false,
    });
    if (response.status < 200 || response.status >= 300)
      throw new Error(
        `无法读取待同步资产（${response.status}）${
          response.status === 404
            ? "；请检查 pigfive 地址，远程站点通常以 /api/learner 结尾"
            : ""
        }`,
      );
    const exports = response.json as PendingAssetExport[];
    let completed = 0;
    for (const item of exports) {
      const file =
        item.operation === "APPEND_PATCH"
          ? await this.applyAssetPatch(item)
          : await this.createAssetNote(item);
      const content = await this.app.vault.read(file);
      const digest = await sha256(content);
      const ack = await requestUrl({
        url: this.syncUrl("exports", item.asset_id, "ack"),
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({
          source_key: file.path,
          content_hash: digest,
          modified_at: new Date(file.stat.mtime).toISOString(),
          vault_name: this.app.vault.getName(),
          export_id: item.export_id,
          delivery_generation: item.delivery_generation,
        }),
        throw: false,
      });
      if (ack.status < 200 || ack.status >= 300)
        throw new Error(`资产同步回执失败（${ack.status}）`);
      completed += 1;
    }
    return completed;
  }

  private async applyAssetPatch(item: PendingAssetExport): Promise<TFile> {
    const file = this.findAssetFile(item);
    if (!(file instanceof TFile)) {
      throw new Error(`无法定位待更新资产：${item.asset_id}`);
    }
    const content = await this.app.vault.read(file);
    const currentHash = await sha256(content);
    const marker = item.knowledge_proposal_id
      ? `<!-- knowledge_proposal:${item.knowledge_proposal_id} -->`
      : "";
    if (marker && content.includes(marker)) return file;
    if (item.expected_content_hash && currentHash !== item.expected_content_hash) {
      throw new Error(`资产已在 Obsidian 中修改，拒绝覆盖：${file.path}`);
    }
    if (!item.patch_content) throw new Error(`资产补丁为空：${item.export_id}`);
    await this.app.vault.modify(file, `${content.trimEnd()}${item.patch_content}`);
    return file;
  }

  private findAssetFile(item: PendingAssetExport): TFile | null {
    if (item.source_key) {
      const exact = this.app.vault.getAbstractFileByPath(item.source_key);
      if (exact instanceof TFile) return exact;
    }
    for (const file of this.app.vault.getMarkdownFiles()) {
      const frontmatter = this.app.metadataCache.getFileCache(file)?.frontmatter;
      if (frontmatter?.binnagent_asset_id === item.asset_id) return file;
    }
    return null;
  }

  private async createAssetNote(item: PendingAssetExport): Promise<TFile> {
    if (!this.app.vault.getAbstractFileByPath(LIBRARY_ROOT)) {
      await this.app.vault.createFolder(LIBRARY_ROOT);
    }
    if (!this.app.vault.getAbstractFileByPath(INBOX_FOLDER)) {
      await this.app.vault.createFolder(INBOX_FOLDER);
    }
    const folder = INBOX_FOLDER;
    const filename = `${safeFilename(item.title)}-${item.asset_id.slice(-10)}.md`;
    const path = `${folder}/${filename}`;
    const existing = this.app.vault.getAbstractFileByPath(path);
    if (existing instanceof TFile) return existing;
    const tags = uniqueStrings(["binnagent", item.kind, ...item.tags]);
    const frontmatter = [
      "---",
      'binnagent_schema: "asset/v1"',
      `binnagent_asset_id: "${yamlString(item.asset_id)}"`,
      `binnagent_kind: "${yamlString(item.kind)}"`,
      `binnagent_source_type: "${yamlString(item.source_type)}"`,
      "inbox_status: unprocessed",
      `title: "${yamlString(item.title)}"`,
      ...(item.source_task_id
        ? [`binnagent_source_task_id: "${yamlString(item.source_task_id)}"`]
        : []),
      "tags:",
      ...tags.map((tag) => `  - ${tag}`),
      "---",
      "",
      `# ${item.title}`,
      "",
    ];
    const body = item.initial_content?.trim()
      ? ["## 学习现场", "", item.initial_content.trim(), "", "## 我的理解", ""]
      : ["## 最初语境", "", "## 我的理解", "", "## 可迁移规则", "", "## 新语境验证", ""];
    return await this.app.vault.create(path, [...frontmatter, ...body].join("\n"));
  }
}

class PigfiveSettingTab extends PluginSettingTab {
  constructor(
    app: App,
    private readonly plugin: PigfiveLearningSyncPlugin,
  ) {
    super(app, plugin);
  }
  display(): void {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: "pigfive 学习资产同步" });
    containerEl.createEl("p", {
      text: "仅同步你明确允许的范围。登录触发的整理只会把 00-Inbox 笔记移动到 BinnAgentX 的词汇、语法、阅读或写作目录；不会删除、改写或移出托管目录。",
    });
    new Setting(containerEl)
      .setName("初始化学习库")
      .setDesc(
        "创建 00–06 目录、Dashboard、模板与指南；第三方社区插件须由你在 Obsidian 中手动安装，不会覆盖你的笔记修改。",
      )
      .addButton((button) =>
        button.setButtonText("检查并补齐").onClick(async () => {
          await this.plugin.initializeLearningLibrary();
        }),
      );
    new Setting(containerEl)
      .setName("自动双向同步")
      .setDesc("Obsidian 启动后及每 60 秒同步一次已授权范围；可随时关闭并改用手动命令。")
      .addToggle((toggle) =>
        toggle.setValue(this.plugin.settings.autoSync).onChange(async (value) => {
          this.plugin.settings.autoSync = value;
          await this.plugin.saveSettings();
        }),
      );
    new Setting(containerEl)
      .setName("最近同步")
      .setDesc(
        this.plugin.settings.lastSyncError
          ? `失败：${this.plugin.settings.lastSyncError}`
          : this.plugin.settings.lastSyncedAt
            ? `${this.plugin.settings.lastSyncedAt}；${this.plugin.settings.lastSyncSummary || "同步完成"}`
            : "尚未完成同步",
      );
    new Setting(containerEl)
      .setName("允许的文件夹")
      .setDesc("逗号分隔。普通笔记使用摘录；长笔记可在属性中设置 binnagent_study_full 为 true，使正文参与选题和专题整理。")
      .addText((text) =>
        text.setValue(this.plugin.settings.allowedFolders).onChange(async (value) => {
          this.plugin.settings.allowedFolders = value;
          await this.plugin.saveSettings();
        }),
      );
    new Setting(containerEl)
      .setName("允许的标签")
      .setDesc("可选，逗号分隔，例如 binnagent-vocabulary, grammar")
      .addText((text) =>
        text.setValue(this.plugin.settings.allowedTags).onChange(async (value) => {
          this.plugin.settings.allowedTags = value;
          await this.plugin.saveSettings();
        }),
      );
    new Setting(containerEl)
      .setName("pigfive 地址")
      .setDesc(
        `本机默认 ${DEFAULT_API_BASE_URL}。远程站点请使用连接凭据旁的地址。`,
      )
      .addText((text) =>
        text.setValue(this.plugin.settings.apiBaseUrl).onChange(async (value) => {
          this.plugin.settings.apiBaseUrl = value;
          await this.plugin.saveSettings();
        }),
      );
    new Setting(containerEl).setName("连接 ID").addText((text) =>
      text.setValue(this.plugin.settings.connectionId).onChange(async (value) => {
        this.plugin.settings.connectionId = value;
        await this.plugin.saveSettings();
      }),
    );
    new Setting(containerEl)
      .setName("同步密钥")
      .setDesc("由 pigfive 连接向导生成，保存在本机 Obsidian 插件设置中。")
      .addText((text) =>
        text.setValue(this.plugin.settings.syncSecret).onChange(async (value) => {
          this.plugin.settings.syncSecret = value;
          await this.plugin.saveSettings();
        }),
      );
  }
}
