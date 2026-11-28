import Link from "next/link";

import { changeUserTokenLimit, resetUserTokenUsage } from "../actions";
import { Badge, ConfirmAction, Timestamp } from "./components";
import { formatCount, href, maxTokenLimit, type UserFilters } from "./format";
import type { UserUsage } from "./types";

const usageNotices = new Map<string, { success: boolean; message: string }>([
  ["usage-limit-updated", { success: true, message: "已更新该账户的词元额度。" }],
  ["usage-default-restored", { success: true, message: "已恢复账户类型默认额度。" }],
  ["usage-reset-done", { success: true, message: "已重置该账户的词元用量，历史模型调用记录已保留。" }],
  ["usage-conflict", { success: false, message: "该账户的用量设置已变化，请核对当前数据后重试。" }],
  ["usage-limit-invalid", { success: false, message: `请输入 1 至 ${formatCount(maxTokenLimit)} 之间的整数。` }],
  ["usage-limit-error", { success: false, message: "更新词元额度失败，请刷新后重试。" }],
  ["usage-reset-error", { success: false, message: "重置词元用量失败，请刷新后重试。" }],
]);

export function UserUsageView({ usage, offset, filters, notice }: {
  usage: UserUsage; offset: number; filters: UserFilters; notice?: string;
}) {
  const fields = { ...filters, learner_id: usage.learner_id, offset };
  const expectedLimit = usage.token_limit_override ?? "";
  const feedback = usageNotices.get(notice ?? "");

  return (
    <section className="control-panel" aria-labelledby="control-usage-title">
      <div className="control-panel-heading">
        <h2 id="control-usage-title">词元用量</h2>
        <Link href={href({ view: "users", ...filters, offset })} prefetch={false}>返回账户列表</Link>
      </div>
      <p className="control-usage-account">
        <strong>{usage.nickname || "未命名账户"}</strong>
        <Badge status={usage.account_type} />
        <code>{usage.learner_id}</code>
      </p>
      {feedback ? (
        <p className="control-notice" role={feedback.success ? "status" : "alert"} data-tone={feedback.success ? "success" : "failure"}>
          {feedback.message}
        </p>
      ) : null}
      <dl className="control-kpis control-usage-kpis">
        <div><dt>已用词元</dt><dd>{formatCount(usage.used_tokens)}</dd></div>
        <div><dt>剩余词元</dt><dd>{formatCount(usage.remaining_tokens)}</dd></div>
        <div>
          <dt>当前额度</dt><dd>{formatCount(usage.token_limit)}</dd>
          <dd className="control-kpi-note">{usage.token_limit_override === null ? "账户类型默认" : "单独设置"}</dd>
        </div>
        <div><dt>账户类型默认额度</dt><dd>{formatCount(usage.default_token_limit)}</dd></div>
      </dl>
      <div className="control-usage-settings">
        <div>
          <form key={`limit:${usage.token_limit}`} action={changeUserTokenLimit} className="control-inline-form">
            {Object.entries(fields).map(([name, value]) => <input key={name} type="hidden" name={name} value={value} />)}
            <input type="hidden" name="expected_limit_override" value={expectedLimit} />
            <div className="pigfive-floating-field">
              <label className="floating-label" htmlFor="control-token-limit">新的词元额度</label>
              <input id="control-token-limit" name="token_limit" type="number" inputMode="numeric" placeholder=" " min={1} max={maxTokenLimit} step={1} required defaultValue={usage.token_limit} />
            </div>
            <button type="submit" className="control-button">保存额度</button>
          </form>
          {usage.token_limit_override !== null ? (
            <ConfirmAction
              key={`restore:${usage.token_limit_override}`}
              label="恢复账户类型默认额度"
              description="移除此账户的单独额度设置，按账户类型的默认额度计量。"
              submitLabel="确认恢复默认额度"
              action={changeUserTokenLimit}
              fields={{ ...fields, token_limit: "default", expected_limit_override: expectedLimit }}
            />
          ) : null}
        </div>
        <div>
          <p className="control-usage-reset-at">
            <span>最近重置（UTC）</span>
            {usage.reset_at ? <Timestamp value={usage.reset_at} /> : <span>尚未重置</span>}
          </p>
          <ConfirmAction
            key={usage.reset_at}
            label="重置用量"
            description="从重置时点开始重新计量，历史模型调用记录继续保留。"
            submitLabel="确认重置"
            action={resetUserTokenUsage}
            fields={{ ...fields, expected_reset_at: usage.reset_at ?? "" }}
            danger
          />
        </div>
      </div>
    </section>
  );
}

export function UserUsageUnavailable({ offset, filters, message }: { offset: number; filters: UserFilters; message: string }) {
  return (
    <section className="control-panel" aria-labelledby="control-usage-title">
      <div className="control-panel-heading">
        <h2 id="control-usage-title">词元用量</h2>
        <Link href={href({ view: "users", ...filters, offset })} prefetch={false}>返回账户列表</Link>
      </div>
      <p className="control-notice" role="alert" data-tone="failure">{message}</p>
    </section>
  );
}
