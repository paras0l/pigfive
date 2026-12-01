import { testMcpConnection, updateToolPolicy } from "../actions";
import { Badge, ConfirmAction, DataTable, Empty, Timestamp } from "./components";
import { McpTestButton } from "./mcp-test-button";
import type { McpServer } from "./types";

const failureLabels = new Map([
  ["markmap_mcp_not_installed", "找不到 Markmap MCP 入口"],
  ["markmap_mcp_node_missing", "找不到 Node.js"],
  ["markmap_mcp_transport_failed", "连接超时或进程启动失败"],
  ["markmap_mcp_tool_failed", "工具返回转换错误"],
  ["markmap_mcp_preview_invalid", "导图文件无效"],
]);

export function McpView({ servers, notice, reason, elapsed }: {
  servers: McpServer[];
  notice?: string;
  reason?: string;
  elapsed?: string;
}) {
  if (servers.length === 0) return <section className="control-panel"><Empty>暂无已注册的 MCP。</Empty></section>;

  return servers.map((server) => {
    const titleId = `control-mcp-${server.server_id}`;
    return (
      <section key={server.server_id} className="control-panel" aria-labelledby={titleId}>
        <div className="control-panel-heading">
          <h2 id={titleId}>{server.name}</h2>
          <form action={testMcpConnection}>
            <input type="hidden" name="server_id" value={server.server_id} />
            <McpTestButton />
          </form>
        </div>
        <McpNotice notice={notice} reason={reason} elapsed={elapsed} tool={server.tool} />
        <dl className="control-mcp-facts">
          <div><dt>转换工具</dt><dd><code>{server.tool}</code></dd></div>
          <div><dt>传输</dt><dd><code>{server.transport}</code></dd></div>
          <div>
            <dt>本机安装</dt>
            <dd>
              {server.installation_issue
                ? <Badge status="failed">{failureLabels.get(server.installation_issue) ?? "不可用"}</Badge>
                : <Badge status="ready">已安装</Badge>}
            </dd>
          </div>
          <div>
            <dt>精读转换</dt>
            <dd>
              <Badge status={server.enabled ? "enabled" : "disabled"} />
              <span className="control-cell-note">{server.policy_version ? `策略版本 ${server.policy_version}` : "默认策略"}</span>
              <ConfirmAction
                key={server.policy_version}
                label={server.enabled ? "停用精读转换" : "启用精读转换"}
                description={server.enabled ? "之后的精读会继续生成知识笔记。" : "精读生成笔记后会自动调用 Markmap 转换。"}
                submitLabel={server.enabled ? "确认停用" : "确认启用"}
                action={updateToolPolicy}
                fields={{
                  tool_name: server.policy_key,
                  expected_version: server.policy_version,
                  enabled: String(!server.enabled),
                  return_view: "mcp",
                }}
                danger={server.enabled}
              />
            </dd>
          </div>
        </dl>
        <div className="control-panel-heading"><h3>最近精读调用</h3></div>
        {server.recent_invocations.length === 0 ? <Empty>暂无精读转换记录。</Empty> : (
          <DataTable label="最近精读调用" headings={["时间（UTC）", "转换结果"]}>
            {server.recent_invocations.map((invocation) => (
              <tr key={invocation.invocation_id}>
                <td><Timestamp value={invocation.occurred_at} withSeconds /></td>
                <td>{invocation.reason === "succeeded"
                  ? <Badge status="succeeded">转换成功</Badge>
                  : <><Badge status="failed">转换失败</Badge><code className="control-cell-note">{invocation.reason}</code></>}</td>
              </tr>
            ))}
          </DataTable>
        )}
      </section>
    );
  });
}

function McpNotice({ notice, reason, elapsed, tool }: {
  notice?: string;
  reason?: string;
  elapsed?: string;
  tool: string;
}) {
  if (notice === "mcp-test-success" || notice === "mcp-test-failed") {
    const success = notice === "mcp-test-success";
    const duration = elapsed && /^\d{1,6}$/.test(elapsed) ? ` · ${elapsed} 毫秒` : "";
    return (
      <p className="control-notice" role={success ? "status" : "alert"} data-tone={success ? "success" : "failure"}>
        <code>{tool}</code> · {success ? "测试转换成功" : (failureLabels.get(reason ?? "") ?? "测试转换失败")}{duration}
      </p>
    );
  }
  if (notice === "policy-updated") return <p className="control-notice" role="status" data-tone="success">MCP 策略已更新。</p>;
  if (notice === "policy-conflict") return <p className="control-notice" role="alert" data-tone="failure">策略已被修改，请核对当前状态。</p>;
  if (notice === "policy-error") return <p className="control-notice" role="alert" data-tone="failure">更新 MCP 策略失败，请刷新后重试。</p>;
  if (notice === "mcp-test-error") return <p className="control-notice" role="alert" data-tone="failure">连接测试请求未完成，请重试。</p>;
  return null;
}
