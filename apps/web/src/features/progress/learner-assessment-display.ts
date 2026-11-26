import type {
  AssessmentDimension,
  AssessmentEvidence,
  CurrentLevel,
  LearnerAssessmentStatus,
} from "../../shared/api/api";

export function learnerAssessmentStatusCopy(
  status: LearnerAssessmentStatus,
  hasProjection: boolean,
): { title: string; description: string; tone: "calm" | "notice" | "warning" } {
  const copy: Record<
    LearnerAssessmentStatus,
    { title: string; description: string; tone: "calm" | "notice" | "warning" }
  > = {
    not_started: {
      title: "等待第一批可评分表现",
      description: "继续正常训练即可，不需要单独开始一次评估。",
      tone: "calm",
    },
    queued: {
      title: "新证据已收到",
      description: hasProjection
        ? "正在排队核对，当前画像仍可继续指导训练。"
        : "即将整理第一版画像。",
      tone: "notice",
    },
    running: {
      title: "正在根据新证据更新",
      description: hasProjection
        ? "更新期间继续使用上一次已确认画像。"
        : "正在整理可评分表现，请稍后回来查看。",
      tone: "notice",
    },
    awaiting_review: {
      title: "这次变化正在人工核对",
      description: hasProjection
        ? "核对期间仍使用上一次已确认画像，训练不会被锁住。"
        : "核对完成前不会贸然形成档位。",
      tone: "warning",
    },
    needs_more_evidence: {
      title: "还需要更多表现来确认",
      description: hasProjection
        ? "当前画像保持不变，后续正常训练会补充所需证据。"
        : "证据还不足以形成可靠档位。",
      tone: "notice",
    },
    completed: {
      title: "画像已核对完成",
      description: "当前档位、置信度与变化原因均来自已保存的训练证据。",
      tone: "calm",
    },
    failed: {
      title: "这次更新暂未完成",
      description: hasProjection
        ? "仍使用上一次已确认画像，你可以重新读取最新状态。"
        : "训练记录仍在，可以稍后重新读取。",
      tone: "warning",
    },
    cancelled: {
      title: "这次更新已停止",
      description: hasProjection ? "已确认画像不受影响。" : "继续训练后会按新证据再次整理。",
      tone: "calm",
    },
    superseded: {
      title: "已由更新的证据接续处理",
      description: "较早的一次整理没有覆盖更新内容，请以最新记录为准。",
      tone: "calm",
    },
  };
  return copy[status] ?? copy.not_started;
}

export function dimensionLabel(dimension: string): string {
  return (
    {
      reading_comprehension: "阅读理解",
      vocabulary: "词汇",
      grammar: "语法",
      written_expression: "书面表达",
    }[dimension] ?? "相关能力"
  );
}

export function optionalLevelLabel(level: string | null): string {
  return level && ["foundation", "developing", "independent", "advanced"].includes(level)
    ? adaptationLevelLabel(level as NonNullable<CurrentLevel["overall_level"]>)
    : "尚未形成";
}

export function evidenceTypeLabel(type: string): string {
  return (
    {
      reading_response: "阅读作答",
      grammar_response: "语法运用",
      difficulty_feedback: "难度感受",
      material_feedback: "材料反馈",
      profile_correction: "学习者说明",
    }[type] ?? "训练表现"
  );
}

export function evidenceIndependenceLabel(independence: string): string {
  return (
    {
      independent: "独立完成",
      supported: "使用过帮助",
      not_applicable: "辅助信息",
    }[independence] ?? "完成方式待确认"
  );
}

export function summarizeEvidence(evidence: AssessmentEvidence["evidence_refs"]) {
  const available = evidence.filter((item) => item.availability === "available");
  const unscoredReadingCount = evidence.filter(isUnscoredReading).length;
  const counts = new Map<string, number>();
  for (const item of available)
    counts.set(item.evidence_type, (counts.get(item.evidence_type) ?? 0) + 1);
  return {
    available,
    countsByType: Array.from(counts, ([type, count]) => ({ type, count })),
    unscoredReadingCount,
    otherUnavailableCount: evidence.length - available.length - unscoredReadingCount,
  };
}

export function isUnscoredReading(item: AssessmentEvidence["evidence_refs"][number]): boolean {
  return item.evidence_type === "reading_response" && item.availability === "unavailable";
}

export function nextEvidenceTitle(
  constraint: CurrentLevel["next_evidence_constraint"] | undefined,
  missingDimensions: AssessmentDimension[],
): string {
  const targets = constraint?.target_dimensions?.length
    ? constraint.target_dimensions
    : missingDimensions;
  return targets.length > 0
    ? `优先补充${targets.map(dimensionLabel).join("、")}表现`
    : "用下一篇新材料确认稳定性";
}

export function nextEvidenceSuggestions(
  constraint: CurrentLevel["next_evidence_constraint"] | undefined,
  missingDimensions: AssessmentDimension[],
): string[] {
  if (!constraint && missingDimensions.length === 0) {
    return ["继续完成正常训练，无需另做测试。", "优先观察新材料中的独立表现是否保持稳定。"];
  }
  const suggestions: string[] = [];
  const targets = constraint?.target_dimensions?.length
    ? constraint.target_dimensions
    : missingDimensions;
  if (targets.length > 0)
    suggestions.push(`在后续材料中观察${targets.map(dimensionLabel).join("、")}。`);
  if (constraint?.require_unseen_material)
    suggestions.push("使用没有做过的新材料，避免熟悉度干扰判断。");
  if (constraint?.independence_requirement === "independent")
    suggestions.push("先独立作答，再按需查看帮助。");
  if ((constraint?.minimum_delay_hours ?? 0) > 0) {
    suggestions.push(`至少间隔 ${constraint?.minimum_delay_hours} 小时后再次观察迁移表现。`);
  }
  if (suggestions.length === 0)
    suggestions.push("继续正常训练，系统会从后续可评分表现中补充证据。");
  return suggestions;
}

export function adaptationLevelLabel(level: NonNullable<CurrentLevel["overall_level"]>): string {
  return {
    foundation: "基础建立",
    developing: "发展中",
    independent: "独立运用",
    advanced: "进阶迁移",
  }[level];
}

export function dimensionLevelLabel(
  level: CurrentLevel["dimensions"][keyof CurrentLevel["dimensions"]],
): string {
  return level ? adaptationLevelLabel(level) : "证据不足";
}

export function confidenceLabel(confidence: CurrentLevel["confidence_band"]): string {
  return { low: "低置信度", medium: "中等置信度", high: "高置信度" }[confidence];
}
