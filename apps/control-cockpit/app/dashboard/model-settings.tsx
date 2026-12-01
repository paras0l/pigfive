"use client";

import { useState } from "react";
import { useFormStatus } from "react-dom";

import { testModelConfig, updateModelConfig } from "../actions";
import { modelProviderLabel } from "./format";
import type { ModelConfig, ModelConfigIssue, ModelProvider } from "./types";

const issueMessages: Record<ModelConfigIssue, string> = {
  api_key_required: "缺少此服务的 API Key。",
  remote_model_calls_disabled: "当前环境已禁用远程模型调用。",
  fixture_disabled: "生产环境需要使用实际模型。",
};

const testMessages = new Map([
  ["api_key_required", "请先在 .env 配置此服务的 API Key。"],
  ["provider_authentication_failed", "服务拒绝了认证。请检查 API Key 和模型权限。"],
  ["provider_model_unavailable", "服务找不到模型。请核对模型 ID。"],
  ["provider_balance_insufficient", "服务账户余额不足。"],
  ["provider_rate_limited", "模型服务正在限流，请稍后重试。"],
  ["provider_timeout", "等待模型响应超时，请稍后重试。"],
  ["provider_transport_error", "无法连接模型服务。请检查网络和服务地址。"],
  ["model_connection_unavailable", "当前配置无法发起模型调用。"],
]);

const noticeMessages = new Map([
  ["model-config-saved", "模型配置已保存，对新的学习请求和后台任务生效。"],
  ["model-config-conflict", "模型配置已更新，请核对当前模型后重试。"],
  ["model-config-error", "保存失败，请检查服务和模型 ID 后重试。"],
  ["model-test-error", "测试请求失败，请刷新后重试。"],
]);

function ModelNotice({ notice, reason, elapsed }: { notice?: string; reason?: string; elapsed?: string }) {
  const duration = elapsed && /^\d{1,6}$/.test(elapsed) ? `（${elapsed} ms）` : "";
  const message = notice === "model-test-success"
    ? `模型连接成功${duration}。`
    : notice === "model-test-failed"
      ? testMessages.get(reason ?? "") ?? "模型调用失败，请核对模型 ID 和服务状态。"
      : noticeMessages.get(notice ?? "");
  if (!message) return null;
  const success = notice === "model-config-saved" || notice === "model-test-success";
  return <p className="control-notice" role={success ? "status" : "alert"}
    data-tone={success ? "success" : "failure"}>{message}</p>;
}

function ModelSubmit({ label, pendingLabel, disabled }: {
  label: string;
  pendingLabel: string;
  disabled?: boolean;
}) {
  const { pending } = useFormStatus();
  return <button type="submit" className="control-button" disabled={disabled || pending}>
    {pending ? pendingLabel : label}
  </button>;
}

export function ModelSettings({ config, activeProvider, remoteCalls, notice, reason, elapsed }: {
  config: ModelConfig;
  activeProvider: string;
  remoteCalls: boolean;
  notice?: string;
  reason?: string;
  elapsed?: string;
}) {
  const [provider, setProvider] = useState(config.provider);
  const option = config.providers.find((item) => item.provider === provider);
  const activeOption = config.providers.find((item) => item.provider === activeProvider);
  const keyOption = provider === "environment" ? activeOption : option;
  const keyName = keyOption?.provider === "deepseek" ? "PIGFIVE_DEEPSEEK_API_KEY" : "PIGFIVE_LONGCAT_API_KEY";
  const canTest = remoteCalls && !config.issue && activeOption?.api_key_configured !== false;
  const hasModelField = option?.default_model != null;

  return (
    <section className="control-panel" aria-labelledby="control-model-title">
      <div className="control-panel-heading"><h2 id="control-model-title">语言模型</h2></div>
      <ModelNotice notice={notice} reason={reason} elapsed={elapsed} />
      {config.issue ? <p className="control-notice" role="alert" data-tone="failure">
        已保存的模型暂不可用。{issueMessages[config.issue]}当前使用环境配置。
      </p> : null}
      <form action={updateModelConfig} className="control-model-form" aria-labelledby="control-model-title">
        <input name="expected_version" type="hidden" value={config.version} />
        <div className="control-inline-form">
          <div>
            <label htmlFor="control-model-provider">模型服务</label>
            <select id="control-model-provider" name="provider" value={provider}
              onChange={(event) => setProvider(event.target.value as ModelProvider)}>
              {config.providers.map((item) => (
                <option key={item.provider} value={item.provider}>{modelProviderLabel(item.provider)}</option>
              ))}
            </select>
          </div>
          {hasModelField ? <div key={provider}>
            <label htmlFor="control-model-id">模型 ID</label>
            <input id="control-model-id" name="model" maxLength={160} autoComplete="off" spellCheck={false}
              defaultValue={provider === config.provider ? config.model ?? "" : ""}
              placeholder={option.default_model ?? undefined} aria-describedby="control-model-default" />
          </div> : null}
          <ModelSubmit label="保存模型" pendingLabel="正在保存…" disabled={!option || !!option.issue} />
        </div>
        {hasModelField ? <p className="control-cell-note" id="control-model-default">
          留空使用 <code>{option.default_model}</code>。
        </p> : null}
        {keyOption?.api_key_configured === true ? <p className="control-cell-note">API Key 已配置。</p> : null}
        {keyOption?.api_key_configured === false ? <p className="control-cell-note">
          请在 <code>.env</code> 填写 <code>{keyName}</code> 后重启 API 和 Worker。
        </p> : null}
        {option?.issue && option.issue !== "api_key_required" ? <p className="control-cell-note">
          {issueMessages[option.issue]}
        </p> : null}
      </form>
      {canTest ? <form action={testModelConfig} className="control-model-test" aria-label="测试当前模型">
        <input name="expected_version" type="hidden" value={config.version} />
        <ModelSubmit label="测试当前模型" pendingLabel="正在测试…" />
      </form> : null}
    </section>
  );
}
