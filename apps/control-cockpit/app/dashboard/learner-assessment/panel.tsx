import { randomUUID } from "node:crypto";

import { formatTimestamp } from "../format";
import { metrics, metricValue, type AssessmentPilot, type MetricKey } from "./types";
import "./pilot.css";

const metricKeys = Object.keys(metrics) as MetricKey[];
const kindLabels = { baseline: "基线", target: "目标", sample: "观测" } as const;
const managePilotPath = "/api/assessment-pilot";

export function AssessmentPilotView({ data, notice }: { data: AssessmentPilot; notice?: string }) {
  const saved = notice === "saved";
  const message = saved ? "已保存。涉及历史证据的变更由后台重新计算。"
    : notice === "conflict" ? "设置刚刚发生了变化。请核对当前值后重试。"
      : notice === "invalid" ? "未能保存。请核对输入、数值和日期范围后重试。" : null;
  const windowFields = <input type="hidden" name="days" value={data.days} />;
  return (
    <div className="control-pilot">
      <section className="control-panel" aria-labelledby="pilot-heading">
        <div className="control-panel-heading"><h2 id="pilot-heading">篇章逻辑试点</h2>
          <span className="control-badge" data-tone={data.enabled ? "success" : "neutral"}>{data.enabled ? "进行中" : "已暂停"}</span>
        </div>
        <p className="control-panel-description">目录 {data.catalog_version} · 评估规则 v{data.rule_version}</p>
        {message ? <p className="control-notice" role={saved ? "status" : "alert"} data-tone={saved ? "success" : "failure"}>{message}</p> : null}
        <div className="control-pilot-toolbar">
          <search><form method="get" action="/" aria-label="筛选指标范围">
            <input name="view" type="hidden" value="assessment" />
            <label htmlFor="pilot-days">统计区间</label>
            <select id="pilot-days" name="days" defaultValue={data.days}>
              <option value="7">最近 7 天</option><option value="30">最近 30 天</option><option value="90">最近 90 天</option>
            </select>
            <button type="submit" className="control-button">查看</button>
          </form></search>
          <form action={managePilotPath} method="post" aria-label="试点开关">
            {windowFields}
            <input type="hidden" name="operation" value="settings" />
            <input type="hidden" name="expected_version" value={data.version} />
            <input type="hidden" name="enabled" value={String(!data.enabled)} />
            <button type="submit" className="control-button">{data.enabled ? "暂停接收新试点" : "启用试点"}</button>
          </form>
        </div>
        <p className="control-panel-description control-pilot-period">{formatTimestamp(data.since)} 至 {formatTimestamp(data.as_of)}</p>
      </section>
      <dl className="control-kpis">
        {[
          ["参与学习者", data.participants], ["阅读作答", data.reading_answers], ["短测作答", data.short_answers],
          ["待复测", data.due], ["待处理事件", data.pending_events], ["未完成的诊断题", data.diagnostic_open_items],
        ].map(([label, count]) => <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}
      </dl>
      <section className="control-panel" aria-labelledby="pilot-metrics">
        <div className="control-panel-heading"><h2 id="pilot-metrics">指标与基线</h2></div>
        <div className="control-table-scroll" role="region" tabIndex={0} aria-labelledby="pilot-metrics">
          <table className="control-table">
            <thead><tr><th scope="col">指标</th><th scope="col">本期</th><th scope="col">最近基线</th><th scope="col">目标</th><th scope="col">口径</th></tr></thead>
            <tbody>{metricKeys.map((key) => {
              const measurement = data.measurements[key];
              const history = data.observations.filter((entry) => entry.metric === key);
              const manual = !measurement.denominator ? history.find((entry) => entry.kind === "sample") : undefined;
              const value = manual ?? measurement;
              return <tr key={key}>
                <th scope="row">{metrics[key].title}</th>
                <td>{metricValue(key, value)}{value.denominator ? <small className="control-pilot-detail">{manual ? "最近人工记录 · " : ""}{value.numerator?.toFixed(key === "diagnosis_seconds" ? 1 : 0)} / {value.denominator}</small> : null}</td>
                <td>{metricValue(key, history.find((entry) => entry.kind === "baseline"))}</td>
                <td>{metricValue(key, history.find((entry) => entry.kind === "target"))}</td>
                <td>{metrics[key].definition}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
        <p className="control-pilot-footnote">平均更新耗时 {data.mean_projection_seconds == null ? "待采集" : `${data.mean_projection_seconds.toFixed(2)} 秒`}</p>
      </section>
      <section className="control-panel" aria-labelledby="pilot-points">
        <div className="control-panel-heading"><h2 id="pilot-points">各知识点取证</h2></div>
        <div className="control-table-scroll" role="region" tabIndex={0} aria-labelledby="pilot-points">
          <table className="control-table">
            <thead><tr><th scope="col">知识点</th><th scope="col">阅读证据</th><th scope="col">短测证据</th></tr></thead>
            <tbody>{data.points.map((point) => <tr key={point.id}><th scope="row">{point.title}</th><td>{point.reading}</td><td>{point.quiz}</td></tr>)}</tbody>
          </table>
        </div>
      </section>
      <section className="control-panel" aria-labelledby="pilot-observations">
        <div className="control-panel-heading"><h2 id="pilot-observations">记录基线、目标和观测</h2></div>
        <form className="control-pilot-form" action={managePilotPath} method="post" aria-labelledby="pilot-observations">
          {windowFields}
          <input type="hidden" name="operation" value="observation" />
          <input type="hidden" name="request_id" value={randomUUID()} />
          <label>指标 <select required name="metric">{metricKeys.map((key) => <option value={key} key={key}>{metrics[key].title}</option>)}</select></label>
          <label>记录类型 <select required name="kind"><option value="sample">观测</option><option value="baseline">基线</option><option value="target">目标</option></select></label>
          <label>开始日期 <input type="date" name="period_from" required defaultValue={data.since.slice(0, 10)} /></label>
          <label>结束日期 <input type="date" name="period_through" required defaultValue={data.as_of.slice(0, 10)} /></label>
          <label>分子或总耗时 <input aria-describedby="pilot-value-help" type="number" name="numerator" min="0" max="1000000000000" step="any" /></label>
          <label>分母或样本数 <input aria-describedby="pilot-value-help" type="number" name="denominator" min="1" max="1000000000" /></label>
          <p id="pilot-value-help" className="control-pilot-wide">数值需要成对填写。只有定性观察时可同时留空。</p>
          <label className="control-pilot-wide">样本、依据或决策 <textarea name="note" maxLength={1500} rows={3} required /></label>
          <button type="submit" className="control-button">保存记录</button>
        </form>
        {data.observations.length ? <ol className="control-pilot-observations">
          {data.observations.map((entry) => <li key={entry.observation_id}>
            <strong>{metrics[entry.metric].title} · {kindLabels[entry.kind]} · {metricValue(entry.metric, entry)}</strong>
            <span>{entry.period_from} 至 {entry.period_through}</span><p>{entry.note}</p>
          </li>)}
        </ol> : null}
      </section>
      <section className="control-panel" aria-labelledby="pilot-items">
        <div className="control-panel-heading"><h2 id="pilot-items">题目证据管理</h2></div>
        <p className="control-panel-description">停用的问题会从指标和知识点结论中排除。重新启用后按原记录回放。</p>
        <div className="control-pilot-item-list">
          {data.items.map((item) => <details key={item.id}>
            <summary>{item.title} · {item.enabled ? "有效" : "已停用"}</summary>
            <form action={managePilotPath} method="post" aria-label={`管理 ${item.title}`}>
              {windowFields}
              <input type="hidden" name="operation" value="item" />
              <input type="hidden" name="item_id" value={item.id} />
              <input type="hidden" name="enabled" value={String(!item.enabled)} />
              <label>{item.enabled ? "停用原因" : "恢复原因"} <input name="reason" required maxLength={800} /></label>
              <button type="submit" className="control-button">{item.enabled ? "停用题目证据" : "恢复题目证据"}</button>
            </form>
          </details>)}
        </div>
      </section>
    </div>
  );
}
