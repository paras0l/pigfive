export const metrics = {
  attribution: { title: "目标归因准确性", definition: "人工抽查归因正确的记录数 / 抽查的有效证据数" },
  coverage: { title: "知识覆盖", definition: "期间已测学习者与知识点组合 / 期间参与者 × 目录项数" },
  diagnosis: { title: "诊断确认率", definition: "复现预测错因的题数 / 已完成的候选错因短测题数" },
  diagnosis_seconds: { title: "定位耗时", definition: "有候选错因的已完成短测总耗时 / 已完成组数" },
  transfer: { title: "跨篇独立通过", definition: "相隔至少七天且同档新篇章的独立通过数 / 有效验证机会数" },
  understanding: { title: "知识积累可理解性", definition: "人工观察能指出当次变化、过往证据和下步动作的人次 / 观察人次" },
  projection: { title: "状态更新可靠性", definition: "已投影的有效证据数 / 期间收到的有效证据数" },
} as const;

export type MetricKey = keyof typeof metrics;

interface Measurement {
  numerator: number | null;
  denominator: number | null;
}

export interface Observation extends Measurement {
  observation_id: string;
  metric: MetricKey;
  kind: "baseline" | "target" | "sample";
  period_from: string;
  period_through: string;
  note: string;
}

export interface AssessmentPilot {
  enabled: boolean;
  version: number;
  catalog_version: string;
  rule_version: string;
  days: number;
  since: string;
  as_of: string;
  participants: number;
  reading_answers: number;
  short_answers: number;
  due: number;
  pending_events: number;
  diagnostic_open_items: number;
  mean_projection_seconds: number | null;
  measurements: Record<MetricKey, Measurement>;
  points: { id: string; title: string; reading: number; quiz: number }[];
  items: { id: string; title: string; enabled: boolean }[];
  observations: Observation[];
}

export function metricValue(key: MetricKey, value?: Measurement) {
  if (value?.numerator == null || !value.denominator) return "待采集";
  const result = value.numerator / value.denominator;
  return key === "diagnosis_seconds" ? `${result.toFixed(1)} 秒` : `${(result * 100).toFixed(1)}%`;
}
