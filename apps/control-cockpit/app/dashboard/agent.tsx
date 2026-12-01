import { updateToolPolicy } from "../actions";
import { Badge, CodeList, ConfirmAction, DataTable, Empty, LangfuseLink, Subnav } from "./components";
import { formatCount, href, modelProviderLabel } from "./format";
import { ModelSettings } from "./model-settings";
import type { AgentCatalog, AgentPrompt, AgentSection, AgentSkill, AgentTool } from "./types";

const sections: AgentSection[] = ["models", "tools", "prompts", "skills"];
const sectionLabels = { models: "语言模型", tools: "Tools", prompts: "Prompts", skills: "Skills" } as const;
const assessmentModes = new Map([
  ["explicit_state_machine", "显式状态机"],
  ["shadow", "影子观测"],
  ["primary_write", "LangGraph 主写入"],
]);

export function AgentView({ catalog, section, notice, reason, elapsed }: {
  catalog: AgentCatalog;
  section: AgentSection;
  notice?: string;
  reason?: string;
  elapsed?: string;
}) {
  const config = [
    {
      label: "当前模型",
      value: <>{modelProviderLabel(catalog.model_adapter)}{catalog.language_model.active_model ? (
        <code className="control-cell-note">{catalog.language_model.active_model}</code>
      ) : null}</>,
    },
    { label: "远程模型调用", value: <Badge status={catalog.remote_model_calls ? "enabled" : "disabled"} /> },
    { label: "水平评估模式", value: assessmentModes.get(catalog.assessment_execution_mode) ?? catalog.assessment_execution_mode },
    {
      label: "Langfuse",
      value: (
        <div className="control-agent-langfuse">
          <Badge status={catalog.langfuse_enabled ? "enabled" : "disabled"} />
          <LangfuseLink links={catalog} />
          {catalog.langfuse_enabled && !catalog.langfuse_dashboard_url && !catalog.langfuse_traces_url ? (
            <span className="control-cell-note">请检查 <code>PIGFIVE_LANGFUSE_EXTERNAL_URL</code>。</span>
          ) : null}
        </div>
      ),
    },
  ];

  return (
    <>
      <dl className="control-agent-config">
        {config.map((entry) => <div key={entry.label}><dt>{entry.label}</dt><dd>{entry.value}</dd></div>)}
      </dl>
      <Subnav label="Agent 目录" items={sections.map((key) => ({
        label: sectionLabels[key],
        href: href({ view: "agent", section: key }),
        current: section === key,
      }))} />
      {section === "models" ? (
        <ModelSettings key={catalog.language_model.version} config={catalog.language_model} activeProvider={catalog.model_adapter}
          remoteCalls={catalog.remote_model_calls} notice={notice} reason={reason} elapsed={elapsed} />
      ) : (
        <section className="control-panel" aria-labelledby="control-agent-title">
          <div className="control-panel-heading">
            <h2 id="control-agent-title">{sectionLabels[section]}</h2>
            <span className="control-panel-note">{formatCount(catalog[section].length)} 项</span>
          </div>
          {section === "tools" ? <Tools tools={catalog.tools} notice={notice} /> : null}
          {section === "prompts" ? <Prompts prompts={catalog.prompts} /> : null}
          {section === "skills" ? <Skills skills={catalog.skills} /> : null}
        </section>
      )}
    </>
  );
}

function Tools({ tools, notice }: { tools: AgentTool[]; notice?: string }) {
  return (
    <>
      {notice === "policy-updated" ? <p className="control-notice" role="status" data-tone="success">工具策略已更新。</p> : null}
      {notice === "policy-error" ? <p className="control-notice" role="alert" data-tone="failure">更新工具策略失败，请刷新后重试。</p> : null}
      {notice === "policy-conflict" ? <p className="control-notice" role="alert" data-tone="failure">工具策略已被修改。请核对当前状态，再确认操作。</p> : null}
      {tools.length === 0 ? <Empty>暂无注册工具。</Empty> : (
        <DataTable label="工具目录" headings={["工具", "风险", "权限范围", "策略状态", "操作"]}>
          {tools.map((tool) => (
            <tr key={tool.name}>
              <th scope="row" className="control-identity">
                <code>{tool.name}</code>
                <span className="control-cell-note">{tool.version} · {tool.kind}</span>
              </th>
              <td><Badge status={tool.risk_level} /></td>
              <td><CodeList items={tool.required_permission_scopes} /></td>
              <td>
                <Badge status={tool.enabled ? "enabled" : "disabled"} />
                <span className="control-cell-note">{tool.policy_version ? `策略版本 ${tool.policy_version}` : "默认策略"}</span>
              </td>
              <td>
                <ConfirmAction
                  key={tool.policy_version}
                  label={tool.enabled ? "停用" : "启用"}
                  description={tool.enabled ? "运行时会阻止此工具的新调用。" : "运行时将按权限策略放行此工具。"}
                  submitLabel={tool.enabled ? "确认停用" : "确认启用"}
                  action={updateToolPolicy}
                  fields={{ tool_name: tool.name, expected_version: tool.policy_version, enabled: String(!tool.enabled) }}
                  danger={tool.enabled}
                />
              </td>
            </tr>
          ))}
        </DataTable>
      )}
    </>
  );
}

function Prompts({ prompts }: { prompts: AgentPrompt[] }) {
  if (prompts.length === 0) return <Empty>暂无提示词条目。</Empty>;
  return (
    <DataTable label="提示词目录" headings={["提示词", "用途", "所属 Agent", "来源", "变量"]}>
      {prompts.map((prompt) => (
        <tr key={prompt.prompt_id}>
          <th scope="row" className="control-identity"><code>{prompt.prompt_id}</code><span className="control-cell-note">{prompt.prompt_version}</span></th>
          <td className="control-cell-wrap">{prompt.purpose}</td>
          <td><code>{prompt.owner}</code></td>
          <td>{prompt.source === "database" ? "数据库" : "代码默认"}</td>
          <td><CodeList items={prompt.variables} /></td>
        </tr>
      ))}
    </DataTable>
  );
}

function Skills({ skills }: { skills: AgentSkill[] }) {
  if (skills.length === 0) return <Empty>暂无学习技能。</Empty>;
  return (
    <div className="control-skill-grid">
      {skills.map((skill) => (
        <article key={`${skill.skill_id}:${skill.version}`} className="control-skill-card">
          <h3>{skill.name}</h3>
          <p className="control-cell-note"><code>{skill.skill_id}</code> · {skill.version}</p>
          <p>{skill.description}</p>
          <dl>
            <div><dt>适用阶段</dt><dd><CodeList items={skill.applicable_stages} /></dd></div>
            <div><dt>允许调用</dt><dd><CodeList items={skill.allowed_tools} /></dd></div>
            <div><dt>证据状态</dt><dd><Badge status={skill.evidence_status} /></dd></div>
          </dl>
        </article>
      ))}
    </div>
  );
}
