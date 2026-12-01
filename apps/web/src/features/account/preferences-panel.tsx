"use client";

import { useId, useLayoutEffect, useState, type CSSProperties, type Dispatch, type SetStateAction } from "react";
import { CaretDown, Check, Copy } from "@phosphor-icons/react";
import { copyTextToClipboard } from "../../shared/ui/clipboard";
import { ControlHint, HintButton } from "../../shared/ui/control-hint";
import { Select } from "../../shared/ui/select";
import type { LearnerPreferences } from "./experience-storage";
import {
  getThemeDefinition,
  THEME_LIST,
  THEME_TIERS,
  type ThemeId,
} from "../../shared/theme/registry";
import { preloadThemeAssets, previewThemePreferences } from "../../shared/theme/runtime";
import { CollectorModeSwitch } from "../../shared/shell/learning-home";

function previewAppearance(preferences: Pick<LearnerPreferences, "skin" | "readingComfort" | "reducedMotion" | "collectorMode">) {
  previewThemePreferences({
    theme: preferences.skin,
    density: preferences.readingComfort,
    motion: preferences.reducedMotion ? "reduced" : "full",
    collectorMode: preferences.collectorMode,
  });
}

export interface PreferencesEditorState {
  changes: Partial<LearnerPreferences>;
  saveStatus: "idle" | "saving" | "saved" | "failed";
}

export function PreferencesPanel({
  preferences,
  inviteCode,
  invitedCount,
  onSave,
  onThemePreview,
  editor,
  setEditor,
}: {
  preferences: LearnerPreferences;
  inviteCode: string;
  invitedCount: number;
  onSave: (changes: Partial<LearnerPreferences>) => Promise<void>;
  onThemePreview: (theme: ThemeId | null) => void;
  editor: PreferencesEditorState;
  setEditor: Dispatch<SetStateAction<PreferencesEditorState>>;
}) {
  const [expandedTierTheme, setExpandedTierTheme] = useState<ThemeId | null>(null);
  const [copyStatus, setCopyStatus] = useState<"idle" | "copied" | "failed">("idle");
  const { changes, saveStatus } = editor;
  const draft = { ...preferences, ...changes };
  const changedEntries = Object.entries(changes).filter(
    ([key, value]) => preferences[key as keyof LearnerPreferences] !== value,
  );
  const changed = changedEntries.length > 0;
  const isSaving = saveStatus === "saving";
  const showCollectorMode = getThemeDefinition(draft.skin).capabilities.includes("day-night-modes");

  const { collectorMode, readingComfort, reducedMotion, skin } = preferences;
  useLayoutEffect(() => {
    return () => {
      previewAppearance({ skin, readingComfort, reducedMotion, collectorMode });
      onThemePreview(null);
    };
  }, [collectorMode, onThemePreview, readingComfort, reducedMotion, skin]);

  const {
    skin: previewSkin,
    readingComfort: previewDensity,
    reducedMotion: previewReducedMotion,
    collectorMode: previewCollectorMode,
  } = draft;
  useLayoutEffect(() => {
    previewAppearance({
      skin: previewSkin,
      readingComfort: previewDensity,
      reducedMotion: previewReducedMotion,
      collectorMode: previewCollectorMode,
    });
    onThemePreview(previewSkin === skin ? null : previewSkin);
  }, [onThemePreview, previewCollectorMode, previewDensity, previewReducedMotion, previewSkin, skin]);

  const update = (patch: Partial<LearnerPreferences>) => {
    setEditor((current) => ({
      changes: Object.fromEntries(Object.entries({ ...current.changes, ...patch }).filter(
        ([key, value]) => preferences[key as keyof LearnerPreferences] !== value,
      )),
      saveStatus: "idle",
    }));
  };

  const restore = () => setEditor({ changes: {}, saveStatus: "idle" });

  const save = async () => {
    if (!changed || isSaving) return;
    setEditor((current) => ({ ...current, saveStatus: "saving" }));
    try {
      await onSave(Object.fromEntries(changedEntries));
      setEditor({ changes: {}, saveStatus: "saved" });
    } catch {
      setEditor((current) => ({ ...current, saveStatus: "failed" }));
    }
  };

  return (
    <main className="insight-shell preferences-shell">
      <header className="insight-heading">
        <div>
          <h1 className="learning-page-title">偏好设置</h1>
        </div>
      </header>
      {inviteCode ? (
        <section className="account-invite-card" aria-labelledby="account-invite-title">
          <div>
            <h2 id="account-invite-title">你的专属邀请码</h2>
            <p>
              已成功邀请{" "}
              <strong className="invited-count">{invitedCount}</strong> 人。
            </p>
          </div>
          <div className="account-invite-copy">
            <div className="account-invite-code">
              <code>{inviteCode}</code>
              <button
                type="button"
                className="quiet-button"
                onClick={async () => {
                  setCopyStatus((await copyTextToClipboard(inviteCode)) ? "copied" : "failed");
                }}
              >
                {copyStatus === "copied" ? (
                  <Check size={17} weight="bold" aria-hidden="true" />
                ) : (
                  <Copy size={17} aria-hidden="true" />
                )}
                复制邀请码
              </button>
            </div>
            <p className="account-copy-result" role="status">
              {copyStatus === "copied" ? "邀请码已复制。" : null}
              {copyStatus === "failed" ? "无法复制，请选中邀请码手动复制。" : null}
            </p>
          </div>
        </section>
      ) : null}
      <form
        className="preferences-form"
        data-ui-anchor="settings-form"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <footer className="preferences-actions" data-ui-anchor="settings-toolbar">
          <p role="status">
            {saveStatus === "saving"
              ? "正在保存偏好…"
              : saveStatus === "failed"
                ? "保存失败，修改仍在。请检查网络后重试。"
                : saveStatus === "saved"
                  ? "偏好已保存到当前账号。"
                  : changed
                    ? "有未保存的修改。"
                    : null}
          </p>
          <div className="preferences-action-buttons">
            {changed ? (
              <button className="quiet-button" type="button" disabled={isSaving} onClick={restore}>
                撤销修改
              </button>
            ) : null}
            <HintButton
              className="primary-button strong-action"
              type="submit"
              hint="保存后，阅读界面与智能辅助设置会随当前学习账号同步。"
              disabled={!changed || isSaving}
            >
              {isSaving ? "正在保存…" : "保存偏好"}
            </HintButton>
          </div>
        </footer>
        <fieldset data-ui-anchor="settings-section" disabled={isSaving}>
          <legend>智能辅助</legend>
          <PreferenceSelect
            label="选中原文时的提示"
            value={draft.assistanceMode}
            options={[
              { value: "ask_first", label: "点击后查看" },
              { value: "proactive", label: "主动展示一条建议" },
              { value: "quiet", label: "只保留标记" },
            ]}
            onChange={(assistanceMode) => update({ assistanceMode })}
          />
          <PreferenceSelect
            label="反馈详细程度"
            value={draft.feedbackDetail}
            options={[
              { value: "concise", label: "一句话" },
              { value: "balanced", label: "关键依据和下一步" },
              { value: "detailed", label: "完整反馈和修改步骤" },
            ]}
            onChange={(feedbackDetail) => update({ feedbackDetail })}
          />
          <PreferenceSelect
            label="反馈语气"
            detail="保存后，新的翻译诊断和相关追问会使用这个语气。"
            value={draft.correctionTone}
            options={[
              { value: "gentle", label: "温和提示" },
              { value: "encouraging", label: "鼓励优先" },
              { value: "guided", label: "提问引导" },
              { value: "direct", label: "直接指出" },
            ]}
            onChange={(correctionTone) => update({ correctionTone })}
          />
          <PreferenceToggle
            label="展示判断依据"
            checked={draft.showDecisionTrace}
            onChange={(showDecisionTrace) => update({ showDecisionTrace })}
          />
          <PreferenceToggle
            label="允许插入短练习"
            detail="训练中可能出现 1–3 分钟的练习，可随时退出。"
            checked={draft.temporaryTasksEnabled}
            onChange={(temporaryTasksEnabled) => update({ temporaryTasksEnabled })}
          />
        </fieldset>
        <fieldset data-ui-anchor="settings-section" disabled={isSaving}>
          <legend>阅读体验</legend>
          <PreferenceSelect
            label="页面留白"
            detail="调整正文行距与信息密度，可即时预览。"
            value={draft.readingComfort}
            options={[
              { value: "compact", label: "紧凑" },
              { value: "comfortable", label: "舒适" },
              { value: "spacious", label: "宽松" },
            ]}
            onChange={(readingComfort) => update({ readingComfort })}
          />
          <PreferenceToggle
            label="减少动态效果"
            checked={draft.reducedMotion}
            onChange={(reducedMotion) => update({ reducedMotion })}
          />
        </fieldset>
        <fieldset data-ui-anchor="settings-section" disabled={isSaving}>
          <legend>界面皮肤</legend>
          <div className="skin-picker" role="radiogroup" aria-label="选择界面皮肤">
            {THEME_LIST.map((theme) => {
              const tier = THEME_TIERS[theme.tier];
              const tierPanelId = `skin-tier-${theme.id}-details`;
              const tierExpanded = expandedTierTheme === theme.id;
              return (
                <div
                  key={theme.id}
                  className="skin-choice"
                  data-ui-anchor="theme-card"
                  onPointerEnter={() => preloadThemeAssets(theme.id)}
                  onFocus={() => preloadThemeAssets(theme.id)}
                  style={
                    {
                      "--preview-canvas": theme.preview.canvas,
                      "--preview-rail": theme.preview.rail,
                      "--preview-accent": theme.preview.accent,
                      "--preview-surface": theme.preview.surface,
                    } as CSSProperties
                  }
                >
                  <input
                    id={`skin-${theme.id}`}
                    type="radio"
                    name="skin"
                    value={theme.id}
                    checked={draft.skin === theme.id}
                    onChange={() => update({ skin: theme.id })}
                  />
                  <label className="skin-choice-main" htmlFor={`skin-${theme.id}`}>
                    <span className="skin-preview" aria-hidden="true">
                      <i className="skin-preview-rail" />
                      <i className="skin-preview-header" />
                      <i className="skin-preview-card" />
                    </span>
                    <span className="skin-choice-copy">
                      <strong>{theme.label}</strong>
                      <small>{theme.description}</small>
                    </span>
                  </label>
                  <button
                    type="button"
                    className="skin-tier"
                    data-tier={theme.tier}
                    aria-expanded={tierExpanded}
                    aria-controls={tierExpanded ? tierPanelId : undefined}
                    aria-label={`${theme.label}的${tier.label}等级说明`}
                    onClick={() => setExpandedTierTheme(tierExpanded ? null : theme.id)}
                  >
                    <span>{tier.label}</span>
                    <CaretDown size={12} weight="bold" aria-hidden="true" />
                  </button>
                  {tierExpanded ? (
                    <section
                      id={tierPanelId}
                      className="skin-tier-panel"
                      data-tier={theme.tier}
                      aria-label={`${tier.label}等级效果`}
                    >
                      <strong>{tier.label}等级效果</strong>
                      <p>{tier.description}</p>
                      <ul>
                        {tier.effects.map((effect) => (
                          <li key={effect}>{effect}</li>
                        ))}
                      </ul>
                    </section>
                  ) : null}
                </div>
              );
            })}
          </div>
          {showCollectorMode ? (
            <div className="collector-mode-setting">
              <span>
                <strong>昼夜模式</strong>
              </span>
              <CollectorModeSwitch
                mode={draft.collectorMode}
                onChange={(collectorMode) => update({ collectorMode })}
              />
            </div>
          ) : null}
        </fieldset>
      </form>
    </main>
  );
}

function PreferenceSelect<Value extends string>({
  label,
  detail,
  value,
  options,
  onChange,
}: {
  label: string;
  detail?: string;
  value: Value;
  options: { value: Value; label: string }[];
  onChange: (value: Value) => void;
}) {
  const id = useId();
  return (
    <div className="setting-row preference-select-row">
      <label htmlFor={id}>
        <strong id={`${id}-label`}>{label}</strong>
      </label>
      <div className="preference-select-control">
        <Select
          id={id}
          role="combobox"
          aria-labelledby={`${id}-label`}
          hint={detail}
          value={value}
          onChange={(event) => onChange(event.target.value as Value)}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>{option.label}</option>
          ))}
        </Select>
      </div>
    </div>
  );
}

function PreferenceToggle({
  label,
  detail,
  checked,
  onChange,
}: {
  label: string;
  detail?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <>
      <label className="setting-row toggle-setting">
        <strong id={`${id}-label`}>{label}</strong>
        <span className="preference-toggle-control" data-ui-anchor="toggle-control">
          <input
            id={id}
            type="checkbox"
            checked={checked}
            aria-labelledby={`${id}-label`}
            aria-describedby={detail ? `${id}-detail` : undefined}
            onChange={(event) => onChange(event.target.checked)}
          />
          <span className="preference-toggle-track" aria-hidden="true">
            <i />
          </span>
        </span>
      </label>
      {detail && <ControlHint id={`${id}-detail`} htmlFor={id}>{detail}</ControlHint>}
    </>
  );
}
