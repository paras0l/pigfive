"use client";

import { ControlHint, HintButton } from "../../shared/ui/control-hint";
import { dismissModalFrom, Modal, openModalFrom } from "../../shared/ui/modal";

import {
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  ArrowsClockwise,
  ArrowsLeftRight,
  Books,
  CheckCircle,
  CloudArrowUp,
  DownloadSimple,
  GearSix,
  LinkSimple,
  MagnifyingGlass,
  Plus,
  Star,
  WarningCircle,
  X,
} from "@phosphor-icons/react";

import type {
  EvidenceStatus,
  LearningAsset,
  LearningAssetInput,
  LearningAssetKind,
  LearningAssetsState,
} from "./learning-assets-storage";
import {
  type AssetDenoiseComparison,
  createObsidianPluginConnection,
  getAssetDenoiseComparison,
  LearnerApiError,
  type KnowledgeVaultStatus,
  type ObsidianPluginConnection,
  type ObsidianPluginSyncStatus,
} from "../../shared/api/api";
import { Select } from "../../shared/ui/select";
import { copyTextToClipboard } from "../../shared/ui/clipboard";
import type { useLearningAssetDraft } from "./use-material-drafts";
import type { useAssetStarActions } from "./use-asset-star-actions";
import { StudyTopics } from "./study-topics";
import "./learning-assets.css";

const KIND_META: Record<
  LearningAssetKind,
  { label: string; group: "knowledge" | "experience" }
> = {
  vocabulary: {
    label: "生词",
    group: "knowledge",
  },
  grammar: {
    label: "语法",
    group: "knowledge",
  },
  writing_expression: {
    label: "写作句式",
    group: "knowledge",
  },
  reading_skill: {
    label: "阅读技巧",
    group: "experience",
  },
  exam_skill: {
    label: "理解策略",
    group: "experience",
  },
  writing_skill: {
    label: "写作技巧",
    group: "experience",
  },
};

const STATUS_COPY: Record<EvidenceStatus, string> = {
  pending_validation: "待验证",
  developing: "发展中",
  hinted_usable: "提示后可用",
  independently_usable: "独立可用",
  awaiting_delayed_validation: "待延迟验证",
  delayed_stable: "延迟稳定",
  evidence_conflict: "证据冲突",
};

const KINDS = Object.keys(KIND_META) as LearningAssetKind[];
const GROUP_LABELS = { all: "全部资产", knowledge: "知识资产", experience: "经验资产" };
const DENOISE_DECISIONS = {
  KEEP: "保留可复用内容",
  SPLIT: "拆分独立的学习要点",
  NOOP: "暂无可复用内容",
  REVIEW: "需要进一步核对",
};
const DENOISE_REASONS: Record<string, string> = {
  empty_or_ui_boilerplate_removed: "已移除界面文案和空白内容。",
  exact_duplicate_segment_removed: "已合并完全重复的内容。",
  no_reusable_content: "暂未找到可以单独复用的学习要点。",
  agent_support_without_independent_learner_claim: "这段记录仍需要你的独立解释。",
  multiple_reusable_rules_detected: "发现了多个可单独复用的要点。",
  source_evidence_without_reusable_claim: "已保留原文证据，等你补充自己的总结。",
  provenance_preserving_projection: "摘要保留了学习记录的来源。",
};

interface LearningAssetsPanelProps {
  state: LearningAssetsState;
  assetDraft: ReturnType<typeof useLearningAssetDraft>;
  onAdd: (input: LearningAssetInput) => Promise<LearningAsset>;
  starActions: ReturnType<typeof useAssetStarActions>;
  onOpen: (asset: LearningAsset) => void;
  vaultStatus: KnowledgeVaultStatus | null;
  onRefreshVaultStatus: () => Promise<boolean>;
  onRefreshAssets: () => void;
  assetsPending?: boolean;
  assetsLoadFailed?: boolean;
  onOrganizeInbox: () => Promise<void>;
  pluginSyncStatus: ObsidianPluginSyncStatus | null;
  syncPending?: boolean;
  syncLoadFailed?: boolean;
  openVaultSetupInitially?: boolean;
  onVaultSetupClose?: () => void;
}

function dateLabel(value: string | null, empty: string): string {
  if (!value) return empty;
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? empty
    : new Intl.DateTimeFormat("zh-CN", {
        month: "numeric",
        day: "numeric",
      }).format(date);
}

const OBSIDIAN_VAULT_STORAGE_KEY = "pigfive:obsidian-vault-name";
const OBSIDIAN_CREATED_ASSETS_STORAGE_KEY = "pigfive:obsidian-created-assets";

function loadObsidianVaultName(): string {
  if (typeof window === "undefined") return "";
  try {
    return localStorage.getItem(OBSIDIAN_VAULT_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

function obsidianAssetPath(asset: LearningAsset): string {
  const filename = `${asset.title.replace(/[\\/:*?"<>|]/g, "-").slice(0, 80) || "asset"}-${asset.assetId.slice(-10)}.md`;
  return `BinnAgentX/${filename}`;
}

function obsidianCreateUri(asset: LearningAsset, vaultName: string): string {
  const tags = ["binnagent", asset.kind, ...asset.tags].map((tag) => `  - ${tag}`).join("\n");
  const content = [
    "---",
    'binnagent_schema: "asset/v1"',
    `binnagent_asset_id: "${asset.assetId}"`,
    `binnagent_kind: "${asset.kind}"`,
    "tags:",
    tags,
    "---",
    "",
    `# ${asset.title}`,
    "",
    "## 最初语境",
    "",
    "",
    "## 我的理解",
    "",
    "",
    "## 可迁移规则",
    "",
    "",
    "## 新语境验证",
    "",
  ].join("\n");
  return `obsidian://new?vault=${encodeURIComponent(vaultName)}&file=${encodeURIComponent(obsidianAssetPath(asset))}&content=${encodeURIComponent(content)}`;
}

function openOrCreateObsidianAsset(asset: LearningAsset, vaultName: string): void {
  const key = `${vaultName}:${asset.assetId}`;
  let created: Record<string, string> = {};
  try {
    created = JSON.parse(
      localStorage.getItem(OBSIDIAN_CREATED_ASSETS_STORAGE_KEY) ?? "{}",
    ) as Record<string, string>;
  } catch {
    // The deterministic Obsidian file path remains idempotent even without local storage.
  }
  const path = created[key] ?? obsidianAssetPath(asset);
  if (created[key]) {
    window.location.assign(
      `obsidian://open?vault=${encodeURIComponent(vaultName)}&file=${encodeURIComponent(path)}`,
    );
    return;
  }
  created[key] = path;
  try {
    localStorage.setItem(OBSIDIAN_CREATED_ASSETS_STORAGE_KEY, JSON.stringify(created));
  } catch {
    // The user can safely re-run the deterministic create URI if storage is unavailable.
  }
  window.location.assign(obsidianCreateUri(asset, vaultName));
}

function recreateObsidianAsset(asset: LearningAsset, vaultName: string): void {
  const key = `${vaultName}:${asset.assetId}`;
  try {
    const created = JSON.parse(
      localStorage.getItem(OBSIDIAN_CREATED_ASSETS_STORAGE_KEY) ?? "{}",
    ) as Record<string, string>;
    delete created[key];
    localStorage.setItem(OBSIDIAN_CREATED_ASSETS_STORAGE_KEY, JSON.stringify(created));
  } catch {
    // The deterministic path still makes the following create request safe.
  }
  window.location.assign(obsidianCreateUri(asset, vaultName));
}

function ObsidianSetupDialog({
  status,
  vaultName,
  fromTrigger,
  onClose,
  onSaveVault,
  onRefresh,
}: {
  status: KnowledgeVaultStatus | null;
  vaultName: string;
  fromTrigger: boolean;
  onClose: () => void;
  onSaveVault: (vaultName: string) => void;
  onRefresh: () => Promise<boolean>;
}) {
  const [draftVaultName, setDraftVaultName] = useState(vaultName);
  const [pluginConnection, setPluginConnection] = useState<ObsidianPluginConnection | null>(null);
  const [isCheckingSync, setIsCheckingSync] = useState(false);
  const [isCreatingConnection, setIsCreatingConnection] = useState(false);
  const [vaultFeedback, setVaultFeedback] = useState("");
  const [connectionFeedback, setConnectionFeedback] = useState("");
  const canSaveVault = Boolean(draftVaultName.trim());
  const pluginApiBaseUrl =
    typeof window === "undefined" ? "/api/learner" : `${window.location.origin}/api/learner`;

  const saveAndOpenVault = () => {
    const normalized = draftVaultName.trim();
    if (!normalized) return;
    onSaveVault(normalized);
    setVaultFeedback(`已保存「${normalized}」。请在 Obsidian 中确认打开的是这个库。`);
    window.location.assign(`obsidian://open?vault=${encodeURIComponent(normalized)}`);
  };

  const createPluginConnection = async () => {
    if (isCreatingConnection || pluginConnection) return;
    setIsCreatingConnection(true);
    setConnectionFeedback("");
    try {
      setPluginConnection(await createObsidianPluginConnection());
      setConnectionFeedback("连接凭据已生成。请在 Obsidian 插件设置中填写下方三项。");
    } catch (reason) {
      setConnectionFeedback(reason instanceof LearnerApiError ? reason.message : "暂时无法生成连接凭据，请重试。");
    } finally {
      setIsCreatingConnection(false);
    }
  };

  const checkVaultSync = async () => {
    if (isCheckingSync) return;
    setIsCheckingSync(true);
    try {
      setVaultFeedback(await onRefresh() ? "已更新同步状态。" : "无法读取同步状态，请重试。");
    } finally {
      setIsCheckingSync(false);
    }
  };
  const credentials = pluginConnection
    ? `PigFive 地址: ${pluginApiBaseUrl}\n连接 ID: ${pluginConnection.connection_id}\n同步密钥: ${pluginConnection.sync_secret}`
    : null;
  return (
    <Modal
      className="vault-setup-dialog"
      aria-labelledby="vault-setup-title"
      fromTrigger={fromTrigger}
      dismissOnBackdrop
      onDismiss={onClose}
    >
      <header>
        <div>
          <p className="step-label">本机 Obsidian</p>
          <h2 id="vault-setup-title">连接你的知识库</h2>
        </div>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭 Obsidian 配置"
          onClick={(event) => dismissModalFrom(event.currentTarget)}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>

      <div className={vaultName ? "vault-connection connected" : "vault-connection"}>
        <CheckCircle size={19} weight={vaultName ? "fill" : "regular"} aria-hidden="true" />
        <span>
          <strong>{vaultName ? `已选择「${vaultName}」` : "尚未选择 Vault"}</strong>
          <small>
            {vaultName
              ? status?.connected ? "增强同步已连接" : "可通过 Obsidian 桌面端打开笔记"
              : "先填写本机 Obsidian 中显示的 Vault 名称"}
          </small>
        </span>
        <button type="button" aria-disabled={isCheckingSync} onClick={() => void checkVaultSync()}>
          {isCheckingSync ? "正在检查…" : "检查增强同步"}
        </button>
      </div>

      <ol className="vault-setup-steps">
        <li>
          <span aria-hidden="true">1</span>
          <div>
            <strong>安装并连接同步插件（可选）</strong>
            <p>适用于 Obsidian 桌面版 1.6.0 及以上。</p>
            <a
              className="primary-button strong-action vault-plugin-download"
              href="/downloads/pigfive-learning-sync.zip"
              download
            >
              <DownloadSimple size={16} aria-hidden="true" /> 下载 Obsidian 插件（ZIP）
            </a>
            <ol className="vault-plugin-install-steps">
              <li>在目标 Vault 的「设置 → 第三方插件」中，按提示关闭受限模式。</li>
              <li>
                点击「已安装插件」旁的文件夹图标。解压 ZIP 后，将整个 <code>pigfive-learning-sync</code> 文件夹放进去。
              </li>
              <li>刷新插件列表并启用 <strong>pigfive Learning Sync</strong>。</li>
            </ol>
            <p>生成连接凭据后，在插件设置中逐项填写 PigFive 地址、连接 ID 和同步密钥。</p>
            {credentials ? (
              <>
                <pre><code>{credentials}</code></pre>
                <button type="button" className="quiet-button" onClick={async () => {
                  const copied = await copyTextToClipboard(credentials);
                  setConnectionFeedback(copied ? "已复制连接信息。" : "无法复制，请选中上方的连接信息，逐项填入插件设置。");
                }}>复制连接信息</button>
              </>
            ) : (
              <button type="button" className="quiet-button" aria-disabled={isCreatingConnection} onClick={() => void createPluginConnection()}>
                {isCreatingConnection ? "正在生成连接凭据…" : "生成插件连接凭据"}
              </button>
            )}
            <p role="status">{connectionFeedback}</p>
          </div>
        </li>
        <li>
          <span aria-hidden="true">2</span>
          <div>
            <strong>打开 Obsidian 桌面端</strong>
            <p>
              确认你想使用的 Vault 已经打开。浏览器会调用 Obsidian
              的本机链接协议，不会读取你的文件或要求终端权限。
            </p>
          </div>
        </li>
        <li>
          <span aria-hidden="true">3</span>
          <div>
            <strong>选择 Vault</strong>
            <p>
              输入 Obsidian 侧边栏或 Vault
              切换器中显示的名称。该选择只保存在当前浏览器，用于生成打开笔记的本机链接。
            </p>
            <div className="vault-setup-fields">
              <label className="pigfive-floating-field">
                <span className="floating-label">Vault 名称</span>
                <input
                  value={draftVaultName}
                  onChange={(event) => setDraftVaultName(event.target.value)}
                  placeholder="例如：我的英语知识库"
                />
              </label>
              <button
                type="button"
                className="quiet-button"
                disabled={!canSaveVault}
                onClick={saveAndOpenVault}
              >
                保存名称并打开
              </button>
            </div>
            <p role="status">{vaultFeedback}</p>
          </div>
        </li>
        <li>
          <span aria-hidden="true">4</span>
          <div>
            <strong>确认并开始积累</strong>
            <p>
              Obsidian 打开正确 Vault 后，回到这里关闭弹窗。每条资产的“在 Obsidian 中创建”会在该
              Vault 的 <code>BinnAgentX/</code> 文件夹建立笔记骨架；正文随后完全由你在 Obsidian
              中管理。
            </p>
          </div>
        </li>
      </ol>

      <footer>
        <CheckCircle size={17} />
        <span>选择 Vault 后即可从资产卡片打开笔记。连接插件后还可以同步学习上下文。</span>
      </footer>
    </Modal>
  );
}

export function LearningAssetsPanel({
  state,
  assetDraft,
  onAdd,
  starActions,
  onOpen,
  vaultStatus,
  onRefreshVaultStatus,
  onRefreshAssets,
  assetsPending = false,
  assetsLoadFailed = false,
  onOrganizeInbox,
  pluginSyncStatus,
  syncPending = false,
  syncLoadFailed = false,
  openVaultSetupInitially = false,
  onVaultSetupClose,
}: LearningAssetsPanelProps) {
  const [group, setGroup] = useState<"all" | "knowledge" | "experience">("all");
  const [kind, setKind] = useState<LearningAssetKind | "all">("all");
  const [query, setQuery] = useState("");
  const [starredOnly, setStarredOnly] = useState(false);
  const {
    disclosure: [showAddForm, setShowAddForm],
    tags: [tagInput, setTagInput],
    pending: [isAdding, setIsAdding],
    error: [addError, setAddError],
    createdTitle: [createdAssetTitle, setCreatedAssetTitle],
    fields: [draft, setDraft],
    submittingRef,
  } = assetDraft;
  const [hasRetriedList, setHasRetriedList] = useState(false);
  const addTriggerRef = useRef<HTMLButtonElement>(null);
  const addTitleRef = useRef<HTMLInputElement>(null);
  const focusAddTitle = useRef(false);
  const libraryTitleRef = useRef<HTMLHeadingElement>(null);
  const [showVaultSetup, setShowVaultSetup] = useState(openVaultSetupInitially);
  const vaultSetupTriggerRef = useRef<HTMLButtonElement>(null);
  const organizerTriggerRef = useRef<HTMLButtonElement>(null);
  const [isOrganizingInbox, setIsOrganizingInbox] = useState(false);
  const [organizerResult, setOrganizerResult] = useState<"queued" | { error: string } | null>(null);
  const [comparisonAsset, setComparisonAsset] = useState<LearningAsset | null>(null);
  const [comparison, setComparison] = useState<AssetDenoiseComparison | null>(null);
  const [comparisonError, setComparisonError] = useState("");
  const comparisonRequest = useRef(0);
  const [obsidianVaultName, setObsidianVaultName] = useState(loadObsidianVaultName);
  const [confirmedStaleHeartbeat, setConfirmedStaleHeartbeat] = useState<string | null>();
  const deferredQuery = useDeferredValue(query.trim().toLocaleLowerCase());
  const hasFilters = group !== "all" || kind !== "all" || Boolean(query.trim()) || starredOnly;
  const showInitialAssetsState = state.items.length === 0 && (assetsPending || assetsLoadFailed);
  const showSyncReadIssue = syncLoadFailed && !pluginSyncStatus;

  useEffect(() => {
    if (showAddForm && focusAddTitle.current) {
      focusAddTitle.current = false;
      addTitleRef.current?.focus();
    }
  }, [showAddForm]);

  const filteredItems = useMemo(
    () =>
      state.items.filter((item) => {
        const meta = KIND_META[item.kind];
        if (group !== "all" && meta.group !== group) return false;
        if (kind !== "all" && item.kind !== kind) return false;
        if (starredOnly && !item.starred) return false;
        if (!deferredQuery) return true;
        return [item.title, item.tags.join(" "), item.sourceTitle ?? "", meta.label]
          .join(" ")
          .toLocaleLowerCase()
          .includes(deferredQuery);
      }),
    [deferredQuery, group, kind, starredOnly, state.items],
  );
  const independentCount = state.items.filter(
    (item) =>
      item.evidenceStatus === "independently_usable" || item.evidenceStatus === "delayed_stable",
  ).length;
  const syncAttentionCount = state.items.filter((item) => item.syncStatus !== "synced").length;
  const pluginConnectionState =
    pluginSyncStatus?.connection_state ??
    (pluginSyncStatus?.last_synced_at
      ? "active"
      : pluginSyncStatus?.paired
        ? "waiting"
        : "unpaired");
  const staleHeartbeat = pluginSyncStatus?.last_synced_at ?? null;
  const needsVaultConfirmation = pluginConnectionState === "stale" && staleHeartbeat !== confirmedStaleHeartbeat;
  const effectiveVaultName = needsVaultConfirmation ? "" : obsidianVaultName;
  const canOrganizeInbox = pluginConnectionState === "active" || pluginConnectionState === "waiting";

  const clearFilters = () => {
    setGroup("all");
    setKind("all");
    setQuery("");
    setStarredOnly(false);
  };

  const openAddForm = () => {
    if (!showAddForm) focusAddTitle.current = true;
    setShowAddForm(true);
    setCreatedAssetTitle("");
    if (showAddForm) addTitleRef.current?.focus();
  };

  const addAsset = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submittingRef.current || assetsPending) return;
    const title = draft.title.trim();
    const tags = tagInput.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean);
    if (!title || tags.length > 12) {
      setAddError(!title ? "请输入资产标题。" : "最多可添加 12 个标签，请删除多余的标签。");
      return;
    }
    submittingRef.current = true;
    setIsAdding(true);
    setAddError("");
    try {
      const asset = await onAdd({ ...draft, title, tags });
      setDraft((current) => ({ ...current, title: "", sourceTitle: "" }));
      setTagInput("");
      clearFilters();
      setShowAddForm(false);
      setCreatedAssetTitle(asset.title);
      libraryTitleRef.current?.focus();
    } catch (reason) {
      setAddError(reason instanceof LearnerApiError ? reason.message : "暂时无法创建索引。已保留你填写的内容，可以重试。");
    } finally {
      submittingRef.current = false;
      setIsAdding(false);
    }
  };

  const saveObsidianVaultName = (value: string) => {
    setObsidianVaultName(value);
    if (pluginConnectionState === "stale") setConfirmedStaleHeartbeat(staleHeartbeat);
    try {
      localStorage.setItem(OBSIDIAN_VAULT_STORAGE_KEY, value);
    } catch {
      // The current tab can still use the selected Vault when storage is unavailable.
    }
  };

  const organizeInbox = async () => {
    if (isOrganizingInbox || !canOrganizeInbox) return;
    setIsOrganizingInbox(true);
    setOrganizerResult(null);
    try {
      await onOrganizeInbox();
      setOrganizerResult("queued");
    } catch (reason) {
      setOrganizerResult({
        error: reason instanceof LearnerApiError ? reason.message : "暂时无法提交整理任务，请重试。",
      });
    } finally {
      setIsOrganizingInbox(false);
    }
  };

  const dismissOrganizerResult = () => {
    setOrganizerResult(null);
    (organizerTriggerRef.current ?? vaultSetupTriggerRef.current)?.focus({ preventScroll: true });
  };

  const openDenoiseComparison = async (asset: LearningAsset) => {
    const request = ++comparisonRequest.current;
    setComparisonAsset(asset);
    setComparison(null);
    setComparisonError("");
    try {
      const result = await getAssetDenoiseComparison(asset.assetId);
      if (request === comparisonRequest.current) setComparison(result);
    } catch (reason) {
      if (request !== comparisonRequest.current) return;
      setComparisonError(reason instanceof LearnerApiError && reason.status === 404
        ? "这条资产暂无整理副本。稍后可以再查看。"
        : "暂时无法读取内容对照，请重试。");
    }
  };

  const closeComparison = () => {
    comparisonRequest.current += 1;
    setComparisonAsset(null);
  };

  return (
    <main className="assets-shell">
      <header className="assets-heading" data-ui-anchor="workspace-header">
        <div>
          <h1 className="learning-page-title">学习资产</h1>
        </div>
        <div className="assets-heading-actions">
          <button
            ref={addTriggerRef}
            type="button"
            className="primary-button strong-action"
            aria-expanded={showAddForm}
            aria-controls={showAddForm ? "asset-add-form" : undefined}
            onClick={openAddForm}
          >
            <Plus size={16} weight="bold" /> 新增资产
          </button>
          <div className="assets-maintenance-actions">
            <button
              type="button"
              className="quiet-button"
              aria-disabled={assetsPending || isAdding}
              onClick={() => {
                if (!assetsPending && !isAdding) onRefreshAssets();
              }}
            >
              <CloudArrowUp size={16} /> {assetsPending ? "正在读取…" : "刷新资产与同步"}
            </button>
            <button
              ref={vaultSetupTriggerRef}
              type="button"
              className="quiet-button"
              aria-haspopup="dialog"
              onClick={(event) => openModalFrom(event.currentTarget, () => setShowVaultSetup(true))}
            >
              <GearSix size={16} /> 配置 Obsidian
            </button>
            {canOrganizeInbox ? (
              <button
                ref={organizerTriggerRef}
                type="button"
                className="quiet-button"
                aria-disabled={isOrganizingInbox}
                onClick={() => void organizeInbox()}
              >
                <ArrowsClockwise size={16} />
                {isOrganizingInbox ? "正在提交…" : "整理 Obsidian 收件箱"}
              </button>
            ) : null}
          </div>
        </div>
      </header>
      <div className={organizerResult ? "asset-organizer-guide" : undefined}>
        <div className="asset-organizer-heading" role="status">
          {organizerResult === "queued" ? (
            <>
              <CheckCircle size={22} weight="fill" aria-hidden="true" />
              <div>
                <strong>整理任务已提交</strong>
                <p>保持 Obsidian 打开，插件通常会在 60 秒内自动整理。</p>
              </div>
            </>
          ) : organizerResult ? <p>{organizerResult.error}</p> : null}
        </div>
        {organizerResult ? (
          <button
            type="button"
            data-ui-anchor="notice-close"
            aria-label="关闭收件箱整理提示"
            onClick={dismissOrganizerResult}
          >
            <X size={18} aria-hidden="true" />
          </button>
        ) : null}
        {organizerResult === "queued" ? (
          <div className="asset-organizer-steps">
            <p>想立即完成：</p>
            <ol>
              <li>
                在 Obsidian 中按 <kbd>⌘ P</kbd>（Windows/Linux 按 <kbd>Ctrl P</kbd>）。
              </li>
              <li>
                搜索并运行 <code>Sync approved learning context</code>。
              </li>
            </ol>
            <small>看到“整理 N 条 Inbox 笔记”即表示完成。</small>
          </div>
        ) : null}
      </div>

      <StudyTopics />

      <section className="assets-summary" aria-label="学习资产总览" data-ui-anchor="summary">
        <div
          className="assets-summary-group assets-summary-metrics"
          role="group"
          aria-label="资产统计"
        >
          <article id="asset-index-count" tabIndex={0} aria-labelledby="asset-index-label asset-index-value" aria-describedby="asset-index-count-hint">
            <Books size={20} aria-hidden="true" />
            <span id="asset-index-label">累计资产</span>
            <strong id="asset-index-value">{showInitialAssetsState ? "—" : state.items.length}</strong>
            <ControlHint id="asset-index-count-hint" htmlFor="asset-index-count">按笔记索引计数，包含训练中保存的笔记。</ControlHint>
            <i
              className="asset-summary-theme-decor"
              data-theme-slot="card-corner-decor"
              aria-hidden="true"
            />
          </article>
          <article id="asset-independent-count" tabIndex={0} aria-labelledby="asset-independent-label asset-independent-value" aria-describedby="asset-independent-count-hint">
            <CheckCircle size={20} aria-hidden="true" />
            <span id="asset-independent-label">独立可用</span>
            <strong id="asset-independent-value">{showInitialAssetsState ? "—" : independentCount}</strong>
            <ControlHint id="asset-independent-count-hint" htmlFor="asset-independent-count">来自真实训练证据。</ControlHint>
            <i
              className="asset-summary-theme-decor"
              data-theme-slot="card-corner-decor"
              aria-hidden="true"
            />
          </article>
          <article id="asset-sync-count" tabIndex={0} aria-labelledby="asset-sync-label asset-sync-value" aria-describedby="asset-sync-count-hint">
            <WarningCircle size={20} aria-hidden="true" />
            <span id="asset-sync-label">待同步</span>
            <strong id="asset-sync-value">{showInitialAssetsState ? "—" : syncAttentionCount}</strong>
            <ControlHint id="asset-sync-count-hint" htmlFor="asset-sync-count">等待同步的资产不会阻断训练记录。</ControlHint>
            <i
              className="asset-summary-theme-decor"
              data-theme-slot="card-corner-decor"
              aria-hidden="true"
            />
          </article>
        </div>
        <div className="asset-sync-overview" role="group" aria-label="同步连接">
          <header className="asset-sync-heading">
            <span>
              <ArrowsClockwise size={18} />
              <span>
                <strong>Obsidian 同步</strong>
                <small>本机知识库连接</small>
              </span>
            </span>
            <em data-state={pluginConnectionState === "active" ? "ready" : "attention"}>
              {showSyncReadIssue ? "读取失败" : syncPending && !pluginSyncStatus ? "正在检查" : pluginConnectionState === "active"
                ? "连接正常"
                : pluginConnectionState === "stale"
                  ? "连接已失效"
                  : pluginConnectionState === "waiting"
                    ? "等待同步"
                    : "尚未配对"}
            </em>
          </header>
          <div className="asset-sync-items">
            <button
              type="button"
              className="asset-vault-status"
              aria-haspopup="dialog"
              onClick={(event) => openModalFrom(event.currentTarget, () => setShowVaultSetup(true))}
            >
              <LinkSimple size={16} />
              <span>
                <small>当前 Vault</small>
                <strong>
                  {effectiveVaultName ||
                    (pluginConnectionState === "stale" ? "重新选择" : "点击选择")}
                </strong>
              </span>
            </button>
            <article>
              <CloudArrowUp size={16} />
              <span>
                <small>插件状态</small>
                <strong>
                  {showSyncReadIssue ? "状态未知" : syncPending && !pluginSyncStatus ? "正在读取" : pluginConnectionState === "active"
                    ? "已同步"
                    : pluginConnectionState === "stale"
                      ? "已断开"
                      : pluginConnectionState === "waiting"
                        ? "待同步"
                        : "未配对"}
                </strong>
              </span>
              {pluginSyncStatus ? <small>
                {pluginConnectionState === "active" && pluginSyncStatus.last_synced_at
                  ? `${pluginSyncStatus.synced_context_count} 条 · ${dateLabel(pluginSyncStatus.last_synced_at, "时间未知")}`
                  : pluginConnectionState === "stale"
                    ? "请重新连接本机插件"
                    : pluginConnectionState === "waiting"
                      ? "请在插件中同步一次"
                      : "可在 Obsidian 配置中连接插件"}
              </small> : null}
            </article>
          </div>
          {syncLoadFailed ? <p className="asset-sync-read-issue" role="status">
            同步状态暂时无法读取。可用上方的“刷新资产与同步”重试。
          </p> : null}
          <i
            className="asset-summary-theme-decor"
            data-theme-slot="card-corner-decor"
            aria-hidden="true"
          />
        </div>
      </section>

      <div className="assets-layout">
        <aside className="asset-categories" aria-label="资产分类" data-ui-anchor="context-panel">
          <div className="asset-group-tabs" role="group" aria-label="资产分组">
            {(["all", "knowledge", "experience"] as const).map((value) => (
              <button
                type="button"
                key={value}
                className={group === value ? "selected" : ""}
                aria-pressed={group === value}
                onClick={() => {
                  if (group === value) return;
                  setGroup(value);
                  setKind("all");
                }}
              >
                {value === "all" ? "全部" : GROUP_LABELS[value]}
              </button>
            ))}
          </div>
          <div className="asset-kind-list" role="group" aria-label="资产类型">
            {KINDS.filter((value) => group === "all" || KIND_META[value].group === group).map(
              (value) => (
                <button
                  type="button"
                  key={value}
                  className={kind === value ? "selected" : ""}
                  aria-pressed={kind === value}
                  onClick={() => setKind(kind === value ? "all" : value)}
                >
                  <span>
                    <strong>{KIND_META[value].label}</strong>
                  </span>
                  <em>{showInitialAssetsState ? "—" : state.items.filter((item) => item.kind === value).length}</em>
                </button>
              ),
            )}
          </div>
        </aside>

        <section className="asset-library" aria-labelledby="asset-library-title">
          <div className="asset-toolbar" data-ui-anchor="toolbar">
            <div>
              <h2 id="asset-library-title" ref={libraryTitleRef} tabIndex={-1}>
                {kind === "all" ? GROUP_LABELS[group] : KIND_META[kind].label}
              </h2>
              {!showInitialAssetsState ? <p className="asset-results" role="status">{filteredItems.length} 条资产</p> : null}
            </div>
            <label className="asset-search pigfive-floating-field">
              <MagnifyingGlass size={16} aria-hidden="true" />
              <span className="floating-label">搜索学习资产</span>
              <input
                type="search"
                id="asset-library-search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索标题、标签或来源"
              />
            </label>
            <button
              type="button"
              className={starredOnly ? "asset-star-filter selected" : "asset-star-filter"}
              aria-pressed={starredOnly}
              onClick={() => setStarredOnly((current) => !current)}
            >
              <Star size={16} weight={starredOnly ? "fill" : "regular"} /> 只看重点
            </button>
          </div>
          <p className="asset-created-notice" role="status">{createdAssetTitle ? `已创建「${createdAssetTitle}」。` : ""}</p>

          {showAddForm ? (
            <form
              id="asset-add-form"
              className="asset-add-form"
              data-ui-anchor="composer"
              aria-labelledby="asset-add-title"
              aria-busy={isAdding}
              onSubmit={(event) => void addAsset(event)}
            >
              <header>
                <div>
                  <h3 id="asset-add-title">新增学习资产</h3>
                </div>
                <button
                  type="button"
                  aria-label="关闭新增资产"
                  disabled={isAdding}
                  onClick={() => {
                    setShowAddForm(false);
                    addTriggerRef.current?.focus();
                  }}
                >
                  <X size={17} />
                </button>
              </header>
              <fieldset className="asset-form-grid" disabled={isAdding}>
                <div className="asset-form-field">
                  <span>分类</span>
                  <Select
                    aria-label="资产分类"
                    value={draft.kind}
                    onChange={(event) =>
                      setDraft((current) => ({
                        ...current,
                        kind: event.target.value as LearningAssetKind,
                      }))
                    }
                  >
                    {KINDS.map((value) => (
                      <option value={value} key={value}>
                        {KIND_META[value].label}
                      </option>
                    ))}
                  </Select>
                </div>
                <label className="pigfive-floating-field">
                  <span className="floating-label">标题</span>
                  <input
                    ref={addTitleRef}
                    required
                    maxLength={240}
                    value={draft.title}
                    onChange={(event) =>
                      setDraft((current) => ({
                        ...current,
                        title: event.target.value,
                      }))
                    }
                    placeholder="例如：转折后优先找作者判断"
                  />
                </label>
                <label className="pigfive-floating-field">
                  <span className="floating-label">索引标签</span>
                  <input
                    value={tagInput}
                    onChange={(event) => setTagInput(event.target.value)}
                    placeholder="可选，用逗号分隔"
                  />
                </label>
                <label className="pigfive-floating-field">
                  <span className="floating-label">来源</span>
                  <input
                    value={draft.sourceTitle ?? ""}
                    maxLength={240}
                    onChange={(event) =>
                      setDraft((current) => ({
                        ...current,
                        sourceTitle: event.target.value,
                      }))
                    }
                    placeholder="可选：文章或训练名称"
                  />
                </label>
              </fieldset>
              {addError ? <p className="asset-add-error" role="alert">{addError}</p> : null}
              <footer>
                <HintButton hint="创建后可以在 Obsidian 中补充笔记正文。" type="submit" className="primary-button" disabled={isAdding || assetsPending}>
                  {isAdding ? "正在创建…" : assetsPending ? "等待列表读取…" : "创建索引"}
                </HintButton>
              </footer>
            </form>
          ) : null}

          {assetsLoadFailed || hasRetriedList ? (
            <div className="asset-read-notice">
              <p role="status">{assetsPending ? "正在读取资产…" : assetsLoadFailed
                ? state.items.length ? "暂时无法读取最新资产，下方显示上次读取的内容。" : "资产暂时无法读取"
                : "资产列表已更新。"}</p>
              <button type="button" className="quiet-button" aria-disabled={assetsPending || isAdding} onClick={() => {
                if (assetsPending || isAdding) return;
                setHasRetriedList(true);
                onRefreshAssets();
              }}>{assetsLoadFailed ? "重新读取资产" : "刷新资产列表"}</button>
            </div>
          ) : showInitialAssetsState ? <div className="asset-empty" data-ui-anchor="empty-state">
            <h3 role="status">正在读取资产…</h3>
          </div> : null}
          {showInitialAssetsState ? null : filteredItems.length ? (
            <div className="asset-list">
              {filteredItems.map((item) => (
                <article className="asset-card" key={item.assetId} data-ui-anchor="card">
                  <header>
                    <span>{KIND_META[item.kind].label}</span>
                    <button
                      type="button"
                      aria-label={
                        item.starred ? `取消重点：${item.title}` : `标记重点：${item.title}`
                      }
                      aria-disabled={starActions.status[item.assetId]?.pending === true}
                      data-starred={item.starred || undefined}
                      onClick={() => void starActions.toggle(item)}
                    >
                      <Star size={18} weight={item.starred ? "fill" : "regular"} />
                    </button>
                  </header>
                  <h3>{item.title}</h3>
                  <p className="asset-star-notice" role="status">{starActions.status[item.assetId]?.pending
                    ? "正在保存重点标记…"
                    : starActions.status[item.assetId]?.notice}</p>
                  <p>
                    {item.tags.length
                      ? item.tags.map((tag) => `#${tag}`).join(" · ")
                      : "尚未添加索引标签"}
                  </p>
                  <div className="asset-mastery">
                    <span>证据状态：{STATUS_COPY[item.evidenceStatus]}</span>
                    <small>
                      {item.sourceTitle ? `来自《${item.sourceTitle}》 · ` : ""}
                      证据 {item.evidenceCount} 条 · 最近验证{" "}
                      {dateLabel(item.lastVerifiedAt, "暂无")}
                    </small>
                  </div>
                  <footer>
                    {["annotation", "intervention", "task"].includes(item.sourceType) ? (
                      <button
                        type="button"
                        aria-haspopup="dialog"
                        onClick={(event) => openModalFrom(event.currentTarget, () => void openDenoiseComparison(item))}
                      >
                        <ArrowsLeftRight size={15} /> 查看内容对照
                      </button>
                    ) : null}
                    {item.syncStatus === "synced" ? (
                      <button type="button" onClick={() => onOpen(item)}>
                        <LinkSimple size={15} /> 在 Obsidian 中打开
                      </button>
                    ) : effectiveVaultName ? (
                      <button
                        type="button"
                        onClick={() => openOrCreateObsidianAsset(item, effectiveVaultName)}
                      >
                        <LinkSimple size={15} /> 在 Obsidian 中创建
                      </button>
                    ) : (
                      <button
                        type="button"
                        aria-haspopup="dialog"
                        onClick={(event) => openModalFrom(event.currentTarget, () => setShowVaultSetup(true))}
                      >
                        <GearSix size={15} /> 选择 Obsidian Vault
                      </button>
                    )}
                    {effectiveVaultName ? (
                      <button
                        type="button"
                        className="asset-recreate-button"
                        onClick={() => recreateObsidianAsset(item, effectiveVaultName)}
                      >
                        笔记已删除？重新创建
                      </button>
                    ) : null}
                    {item.syncStatus !== "synced" ? (
                      <span>
                        <WarningCircle size={15} />{" "}
                        {effectiveVaultName ? "等待你在本机创建" : "请先选择 Vault"}
                      </span>
                    ) : null}
                  </footer>
                </article>
              ))}
            </div>
          ) : (
            <div className="asset-empty" data-ui-anchor="empty-state">
              <Books size={34} aria-hidden="true" />
              <h3>
                {hasFilters ? "没有符合筛选的资产" : "还没有学习资产"}
              </h3>
              {hasFilters ? (
                <button type="button" className="quiet-button" onClick={() => {
                  clearFilters();
                  libraryTitleRef.current?.focus();
                }}>清除筛选</button>
              ) : (
                <button type="button" className="quiet-button" onClick={openAddForm}>创建第一条索引</button>
              )}
            </div>
          )}
        </section>
      </div>
      {showVaultSetup ? (
        <ObsidianSetupDialog
          status={vaultStatus}
          vaultName={effectiveVaultName}
          fromTrigger={!openVaultSetupInitially}
          onClose={() => {
            setShowVaultSetup(false);
            onVaultSetupClose?.();
          }}
          onSaveVault={saveObsidianVaultName}
          onRefresh={onRefreshVaultStatus}
        />
      ) : null}
      {comparisonAsset ? (
        <Modal
          className="asset-comparison-dialog"
          aria-labelledby="asset-comparison-title"
          dismissOnBackdrop
          onDismiss={closeComparison}
        >
          <header>
            <div>
              <p className="step-label">内容整理前后对照</p>
              <h2 id="asset-comparison-title">{comparisonAsset.title}</h2>
            </div>
            <button
              type="button"
              data-ui-anchor="modal-close"
              aria-label="关闭内容对照"
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          {comparisonError ? (
            <div className="asset-comparison-error">
              <p role="status">{comparisonError}</p>
              <button type="button" className="quiet-button" onClick={() => void openDenoiseComparison(comparisonAsset)}>重新读取</button>
            </div>
          ) : !comparison ? <p role="status">正在读取内容对照…</p> : null}
          {comparison ? (
            <>
              <div className="asset-comparison-summary">
                <span>{comparison.decision ? DENOISE_DECISIONS[comparison.decision] : "摘要正在生成"}</span>
                {comparison.status === "ready" ? <span>
                  {comparison.before_character_count} 字符 → {comparison.after_character_count} 字符
                </span> : null}
              </div>
              <div className="asset-comparison-columns">
                <article>
                  <h3>整理前的学习记录</h3>
                  <pre>{comparison.raw_content}</pre>
                </article>
                <article>
                  <h3>整理后的笔记摘要</h3>
                  <pre>{comparison.denoised_content ?? "摘要正在生成，稍后可以再查看。"}</pre>
                </article>
              </div>
              {comparison.status === "ready" ? <footer>
                <span>
                  保留 {comparison.retained_segment_ids.length} 段 · 移除 {comparison.removed_segment_ids.length} 段
                </span>
                {comparison.reason_codes.map((reason) => DENOISE_REASONS[reason] ? <small key={reason}>{DENOISE_REASONS[reason]}</small> : null)}
              </footer> : (
                <footer>
                  <button type="button" className="quiet-button" onClick={() => void openDenoiseComparison(comparisonAsset)}>
                    重新读取摘要
                  </button>
                </footer>
              )}
            </>
          ) : null}
        </Modal>
      ) : null}
    </main>
  );
}
