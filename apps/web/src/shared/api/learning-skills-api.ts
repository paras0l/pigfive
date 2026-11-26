import { learnerRequest } from "./api-client";

export type SkillEvidenceStatus = "engineering_validated" | "human_effect_unverified";

export interface LearningSkillSummary {
  skill_id: string;
  version: string;
  family_id: string | null;
  variant_id: string | null;
  name: string;
  learner_facing_purpose: string;
  trigger_reason: string;
  available_tools: string[];
  evidence_status: SkillEvidenceStatus;
  detail_path: string;
}

export interface LearningSkillDetail {
  skill_id: string;
  version: string;
  family_id: string | null;
  variant_id: string | null;
  name: string;
  learner_facing_purpose: string;
  applicable_stages: string[];
  task_kinds: string[];
  trigger_conditions: string[];
  prerequisites: string[];
  cognitive_steps: string[];
  allowed_tools: string[];
  prohibited_actions: string[];
  scaffold_ladder: string[];
  required_learner_artifacts: string[];
  success_rubric: string[];
  fade_policy: string[];
  transfer_plan: string[];
  source_lineage: string[];
  evidence_status: SkillEvidenceStatus;
}

export function getLearningSkillRecommendation(
  taskId: string,
): Promise<LearningSkillSummary | null> {
  return learnerRequest(`/v1/tasks/${encodeURIComponent(taskId)}/learning-skill`);
}

export function getLearningSkillDetail(
  summary: Pick<LearningSkillSummary, "skill_id" | "version">,
): Promise<LearningSkillDetail> {
  return learnerRequest(
    `/v1/learning-skills/${encodeURIComponent(summary.skill_id)}/versions/${encodeURIComponent(summary.version)}`,
  );
}
