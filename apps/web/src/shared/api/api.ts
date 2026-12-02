import type { ImportedExercise, LearnerWorkspaceView } from "./contracts";
import type { CompletedSessionRecord } from "../../features/account/experience-storage";
import type { LearnerPreferences } from "../../features/account/experience-storage";
import type {
  LearningAsset,
  LearningAssetInput,
  LearningAssetsState,
  VocabularyImportResult,
} from "../../features/materials/learning-assets-storage";
import {
  idempotencyKey,
  learnerCommand as command,
  learnerRequest as request,
  LearnerApiError,
} from "./api-client";

export { LearnerApiError } from "./api-client";
export * from "./task-api";

export interface CurrentLevel {
  status: "insufficient_evidence" | "ready";
  overall_level: "foundation" | "developing" | "independent" | "advanced" | null;
  dimensions: Partial<
    Record<
      "reading_comprehension" | "vocabulary" | "grammar" | "written_expression",
      "foundation" | "developing" | "independent" | "advanced"
    >
  >;
  confidence_band: "low" | "medium" | "high";
  evidence_count: number;
  reason_codes?: string[];
  assessment_id: string | null;
  latest_assessment_id: string | null;
  assessment_status: LearnerAssessmentStatus;
  assessment_policy_version: string | null;
  record_version: number | null;
  latest_record_version: number | null;
  updated_at: string | null;
  evidence_snapshot_hash: string | null;
  evidence_watermark: EvidenceWatermark[];
  evidence_replayable: boolean;
  evidence_ref_count: number;
  missing_dimensions: AssessmentDimension[];
  next_evidence_constraint: NextEvidenceConstraint | null;
  reason_summary: string[];
  change_summary: LevelChangeSummary | null;
}

export type AdaptationLevel = "foundation" | "developing" | "independent" | "advanced";

export type AssessmentDimension =
  "reading_comprehension" | "vocabulary" | "grammar" | "written_expression";

export type LearnerAssessmentStatus =
  | "not_started"
  | "queued"
  | "running"
  | "awaiting_review"
  | "needs_more_evidence"
  | "completed"
  | "failed"
  | "cancelled"
  | "superseded";

export interface EvidenceWatermark {
  evidence_kind: string;
  sequence: number;
  observed_through: string | null;
}

export interface NextEvidenceConstraint {
  target_dimensions: string[];
  allowed_difficulty_tiers: string[];
  allowed_question_types: string[];
  independence_requirement: string | null;
  minimum_delay_hours: number;
  require_unseen_material: boolean;
  reason_codes: string[];
}

export interface DimensionChange {
  dimension: string;
  before: string | null;
  after: string;
}

export interface LevelChangeSummary {
  overall_before: string | null;
  overall_after: string;
  dimension_changes: DimensionChange[];
}

export interface LevelAssessmentHistoryItem {
  assessment_id: string;
  assessment_status: LearnerAssessmentStatus;
  outcome_code: string | null;
  overall_level: AdaptationLevel | null;
  dimensions: Partial<Record<AssessmentDimension, AdaptationLevel>>;
  confidence_band: CurrentLevel["confidence_band"] | null;
  evidence_count: number;
  evidence_ref_count: number;
  evidence_snapshot_hash: string | null;
  evidence_watermark: EvidenceWatermark[];
  evidence_replayable: boolean;
  assessment_policy_version: string;
  record_version: number;
  missing_dimensions: AssessmentDimension[];
  next_evidence_constraint: NextEvidenceConstraint | null;
  reason_summary: string[];
  change_summary: LevelChangeSummary | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface LevelAssessmentHistoryPage {
  items: LevelAssessmentHistoryItem[];
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export interface AssessmentEvidenceRef {
  evidence_type: string;
  reference_id: string;
  observed_at: string;
  source_version: string;
  contract_level: string;
  availability: string;
  content_version: string | null;
  scorer_version: string | null;
  difficulty_tier: string | null;
  independence: string;
  seen_before: boolean | null;
}

export interface AssessmentEvidence {
  assessment_id: string;
  assessment_status: LearnerAssessmentStatus;
  assessment_policy_version: string;
  record_version: number;
  evidence_snapshot_hash: string | null;
  evidence_watermark: EvidenceWatermark[];
  evidence_replayable: boolean;
  evidence_refs: AssessmentEvidenceRef[];
}

export type ProfileCorrectionKind =
  "projection_disputed" | "dimension_disputed" | "evidence_disputed" | "source_invalid";

export interface ProfileCorrectionInput {
  assessment_id: string;
  expected_version: number;
  dimension: AssessmentDimension | null;
  evidence_ref: string | null;
  correction_kind: ProfileCorrectionKind;
  rationale: string;
  idempotency_key: string;
}

export interface ProfileCorrectionResult {
  correction_id: string;
  assessment_id: string;
  queued_assessment_id: string;
  status: "recorded";
  created_at: string;
}

export interface TrainingHistorySummary {
  completedSessions: number;
  independentSessions: number;
  completedTasks: number;
  supportedTasks: number;
  completedLast7Days: number;
}

export interface TrainingHistoryPage {
  items: CompletedSessionRecord[];
  page: number;
  pageSize: number;
  totalItems: number;
  totalPages: number;
  summary: TrainingHistorySummary;
}

export interface LearnerPreferencesRecord {
  preferences: LearnerPreferences;
  version: number;
  persisted: boolean;
  updatedAt: string | null;
}

export interface LearnerUsage {
  learner_id: string;
  token_limit: number;
  input_tokens: number;
  output_tokens: number;
  used_tokens: number;
  remaining_tokens: number;
  remaining_percent: number;
  cost_cny: string;
  reset_at: string | null;
}

export async function getLearnerUsage(): Promise<LearnerUsage> {
  const usage = await request<LearnerUsage>("/v1/usage");
  if (
    !Number.isFinite(usage.token_limit) ||
    !Number.isFinite(usage.used_tokens) ||
    !Number.isFinite(usage.remaining_tokens) ||
    !Number.isFinite(usage.remaining_percent) ||
    typeof usage.cost_cny !== "string"
  ) {
    throw new Error("learner_usage_response_invalid");
  }
  return usage;
}

interface LearnerPreferencesApi {
  preferences: {
    assistance_mode: LearnerPreferences["assistanceMode"];
    feedback_detail: LearnerPreferences["feedbackDetail"];
    correction_tone: LearnerPreferences["correctionTone"];
    show_decision_trace: boolean;
    temporary_tasks_enabled: boolean;
    reading_comfort: LearnerPreferences["readingComfort"];
    reduced_motion: boolean;
    skin: LearnerPreferences["skin"];
    navigation_collapsed: boolean;
    collector_mode: LearnerPreferences["collectorMode"];
  };
  version: number;
  persisted: boolean;
  updated_at: string | null;
}

function preferencesFromApi(result: LearnerPreferencesApi): LearnerPreferencesRecord {
  return {
    preferences: {
      assistanceMode: result.preferences.assistance_mode,
      feedbackDetail: result.preferences.feedback_detail,
      correctionTone: result.preferences.correction_tone,
      showDecisionTrace: result.preferences.show_decision_trace,
      temporaryTasksEnabled: result.preferences.temporary_tasks_enabled,
      readingComfort: result.preferences.reading_comfort,
      reducedMotion: result.preferences.reduced_motion,
      skin: result.preferences.skin,
      navigationCollapsed: result.preferences.navigation_collapsed,
      collectorMode: result.preferences.collector_mode === "night" ? "night" : "day",
    },
    version: result.version,
    persisted: result.persisted,
    updatedAt: result.updated_at,
  };
}

export async function getLearnerPreferences(): Promise<LearnerPreferencesRecord> {
  return preferencesFromApi(await request<LearnerPreferencesApi>("/v1/preferences"));
}

export async function putLearnerPreferences(
  preferences: LearnerPreferences,
): Promise<LearnerPreferencesRecord> {
  const result = await request<LearnerPreferencesApi>("/v1/preferences", {
    method: "PUT",
    body: JSON.stringify({
      assistance_mode: preferences.assistanceMode,
      feedback_detail: preferences.feedbackDetail,
      correction_tone: preferences.correctionTone,
      show_decision_trace: preferences.showDecisionTrace,
      temporary_tasks_enabled: preferences.temporaryTasksEnabled,
      reading_comfort: preferences.readingComfort,
      reduced_motion: preferences.reducedMotion,
      skin: preferences.skin,
      navigation_collapsed: preferences.navigationCollapsed,
      collector_mode: preferences.collectorMode,
    }),
  });
  return preferencesFromApi(result);
}

interface TrainingHistoryPageApi {
  items: Array<{
    workflow_run_id: string;
    run_version: number;
    completed_at: string;
    difficulty_rating: string | null;
    completed_task_count: number;
    supported_task_count: number;
    matched_content_version_id: string | null;
    material_title?: string | null;
  }>;
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  summary: {
    completed_sessions: number;
    independent_sessions: number;
    completed_tasks: number;
    supported_tasks: number;
    completed_last_7_days: number;
  };
}

interface LearningAssetApiView {
  asset_id: string;
  kind: LearningAsset["kind"];
  title: string;
  tags: string[];
  source_type: string;
  source_title: string | null;
  source_task_id: string | null;
  evidence_status: LearningAsset["evidenceStatus"];
  evidence_count: number;
  last_verified_at: string | null;
  next_review_at: string | null;
  starred: boolean;
  sync_status: LearningAsset["syncStatus"];
  sync_error_code: string | null;
  document_uri: string | null;
  document_updated_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface AssetDenoiseComparison {
  asset_id: string;
  status: "pending" | "ready";
  raw_content: string;
  denoised_content: string | null;
  decision: "KEEP" | "SPLIT" | "NOOP" | "REVIEW" | null;
  reason_codes: string[];
  retained_segment_ids: string[];
  removed_segment_ids: string[];
  before_character_count: number;
  after_character_count: number;
  reduction_ratio: number;
  projected_at: string | null;
}

function learningAssetFromApi(asset: LearningAssetApiView): LearningAsset {
  return {
    assetId: asset.asset_id,
    kind: asset.kind,
    title: asset.title,
    tags: asset.tags,
    sourceType: asset.source_type,
    sourceTitle: asset.source_title,
    sourceTaskId: asset.source_task_id,
    evidenceStatus: asset.evidence_status,
    evidenceCount: asset.evidence_count,
    lastVerifiedAt: asset.last_verified_at,
    nextReviewAt: asset.next_review_at,
    starred: asset.starred,
    syncStatus: asset.sync_status,
    syncErrorCode: asset.sync_error_code,
    documentUri: asset.document_uri,
    documentUpdatedAt: asset.document_updated_at,
    createdAt: asset.created_at,
    updatedAt: asset.updated_at,
    version: asset.version,
  };
}

export async function listLearningAssets(): Promise<LearningAssetsState> {
  const assets = await request<LearningAssetApiView[]>("/v1/assets");
  return { schemaVersion: 2, items: assets.map(learningAssetFromApi) };
}

export function getAssetDenoiseComparison(assetId: string): Promise<AssetDenoiseComparison> {
  return request<AssetDenoiseComparison>(
    `/v1/assets/${encodeURIComponent(assetId)}/denoise-comparison`,
  );
}

export function getCurrentLevel(): Promise<CurrentLevel> {
  return request<CurrentLevel>("/v1/profile/current-level");
}

export function getCurrentLevelHistory(
  page = 1,
  pageSize = 6,
): Promise<LevelAssessmentHistoryPage> {
  return request<LevelAssessmentHistoryPage>(
    `/v1/profile/current-level/history?page=${page}&page_size=${pageSize}`,
  );
}

export function getLevelAssessmentEvidence(assessmentId: string): Promise<AssessmentEvidence> {
  return request<AssessmentEvidence>(
    `/v1/profile/current-level/${encodeURIComponent(assessmentId)}/evidence`,
  );
}

export function createProfileCorrectionIdempotencyKey(): string {
  return idempotencyKey("profile-correction");
}

export function createProfileCorrection(
  input: ProfileCorrectionInput,
): Promise<ProfileCorrectionResult> {
  return request<ProfileCorrectionResult>("/v1/profile/current-level/corrections", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function getTrainingHistory(page = 1, pageSize = 5): Promise<TrainingHistoryPage> {
  const result = await request<TrainingHistoryPageApi>(
    `/v1/training-history?page=${page}&page_size=${pageSize}`,
  );
  return {
    items: result.items.map((item) => ({
      workflowRunId: item.workflow_run_id,
      runVersion: item.run_version,
      completedAt: item.completed_at,
      difficultyRating: item.difficulty_rating,
      completedTaskCount: item.completed_task_count,
      supportedTaskCount: item.supported_task_count,
      matchedContentVersionId: item.matched_content_version_id,
      materialTitle: item.material_title?.trim() || null,
    })),
    page: result.page,
    pageSize: result.page_size,
    totalItems: result.total_items,
    totalPages: result.total_pages,
    summary: {
      completedSessions: result.summary.completed_sessions,
      independentSessions: result.summary.independent_sessions,
      completedTasks: result.summary.completed_tasks,
      supportedTasks: result.summary.supported_tasks,
      completedLast7Days: result.summary.completed_last_7_days,
    },
  };
}

export interface KnowledgeVaultStatus {
  adapter: "disabled" | "obsidian_bridge" | "obsidian_cli";
  connected: boolean;
  detail: string;
}

export function getKnowledgeVaultStatus(): Promise<KnowledgeVaultStatus> {
  return request<KnowledgeVaultStatus>("/v1/assets/vault-status");
}

export interface ObsidianPluginConnection {
  connection_id: string;
  sync_secret: string;
}

export function createObsidianPluginConnection(): Promise<ObsidianPluginConnection> {
  return request<ObsidianPluginConnection>("/v1/assets/obsidian-plugin-connections", {
    method: "POST",
  });
}

export interface ObsidianPluginSyncStatus {
  paired: boolean;
  connection_state: "unpaired" | "waiting" | "active" | "stale";
  synced_context_count: number;
  last_synced_at: string | null;
}

export interface PersonalizedTrainingMaterial {
  material_id: string;
  title: string;
  paragraphs: string[];
  focus_points: string[];
  source_context_count: number;
  source_kind: "agent_generated" | "imported";
  request_origin: "automatic_due" | "learner_generated" | "learner_imported";
  imported_exercise_count?: number | null;
  training_eligible: boolean;
  start_block_reason:
    | "active_training"
    | "material_not_ready"
    | "quality_review_required"
    | null;
  quality_status:
    | "not_evaluated"
    | "structurally_validated"
    | "semantic_review_required"
    | "semantic_reviewed"
    | "rejected"
    | "unverified_legacy";
  failure_reason: string | null;
  generation_issue?: MaterialGenerationIssue | null;
  generation_elapsed_ms?: number | null;
  status:
    | "requested"
    | "generating"
    | "validating"
    | "awaiting_review"
    | "ready"
    | "in_progress"
    | "completed"
    | "generation_failed"
    | "rejected";
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PersonalizedMaterialGenerationInput {
  goal: string;
  kinds: Array<
    | "vocabulary"
    | "grammar"
    | "writing_expression"
    | "reading_skill"
    | "exam_skill"
    | "writing_skill"
  >;
}

export interface ImportedTrainingArticleInput {
  title: string;
  content: string;
  goal: string;
  exercises?: ImportedExercise[];
}

export interface MaterialGenerationProgress {
  status: PersonalizedTrainingMaterial["status"];
  steps: MaterialProgressStep[];
  generation_issue?: MaterialGenerationIssue | null;
}

export interface MaterialGenerationIssue {
  code: string;
  message: string;
  retry_at: string | null;
}

export interface MaterialProgressStep {
  id: string;
  label: string;
  state:
    | "waiting"
    | "blocked"
    | "running"
    | "revising"
    | "completed"
    | "reused"
    | "retrying"
    | "review"
    | "failed"
    | "rejected"
    | "interrupted"
    | "skipped"
    | "unknown";
  detail: string;
  updated_at: string | null;
}

export function getMaterialGenerationProgress(
  materialId: string,
  signal: AbortSignal,
): Promise<MaterialGenerationProgress> {
  return request<MaterialGenerationProgress>(
    `/v1/training-materials/${encodeURIComponent(materialId)}/progress`,
    { signal },
  );
}

export async function listTrainingMaterials(
  trackedMaterialIds: string[] = [],
): Promise<PersonalizedTrainingMaterial[]> {
  const query = new URLSearchParams();
  for (const id of trackedMaterialIds) query.append("include_material_id", id);
  const suffix = query.size > 0 ? `?${query}` : "";
  const result = await request<unknown>(`/v1/training-materials${suffix}`);
  if (!Array.isArray(result)) {
    throw new LearnerApiError(
      { code: "TEMPORARY_UNAVAILABLE", reason: "invalid_material_list" },
      502,
    );
  }
  return result as PersonalizedTrainingMaterial[];
}

export interface TrainingMaterialPage {
  items: PersonalizedTrainingMaterial[];
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
}

export async function listTrainingMaterialPage(
  view: { page: number; query: string; locateId?: string },
  signal: AbortSignal,
): Promise<TrainingMaterialPage> {
  const query = new URLSearchParams({ page: String(view.page) });
  if (view.query) query.set("q", view.query);
  if (view.locateId) query.set("locate_material_id", view.locateId);
  const result = await request<TrainingMaterialPage | null>(
    `/v1/training-materials/page?${query}`, { signal },
  );
  if (!result || !Array.isArray(result.items) || !Number.isInteger(result.page) ||
    !Number.isInteger(result.total_pages) || !Number.isInteger(result.total_items)) {
    throw new LearnerApiError(
      { code: "TEMPORARY_UNAVAILABLE", reason: "invalid_material_page" },
      502,
    );
  }
  return result;
}

export async function generatePersonalizedTrainingMaterial(
  input: PersonalizedMaterialGenerationInput,
  key = idempotencyKey("generate_personalized_material"),
): Promise<PersonalizedTrainingMaterial> {
  const material = await request<PersonalizedTrainingMaterial>("/v1/training-materials/personalized", {
    method: "POST",
    body: JSON.stringify(input),
    headers: { "Idempotency-Key": key },
  });
  if (typeof material?.material_id !== "string" || !material.material_id) {
    throw new LearnerApiError(
      { code: "TEMPORARY_UNAVAILABLE", reason: "invalid_material_submission" },
      502,
    );
  }
  return material;
}

export function importTrainingArticle(
  input: ImportedTrainingArticleInput,
): Promise<PersonalizedTrainingMaterial> {
  return request<PersonalizedTrainingMaterial>("/v1/training-materials/imported", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function retryPersonalizedTrainingMaterial(
  materialId: string,
): Promise<PersonalizedTrainingMaterial> {
  return request<PersonalizedTrainingMaterial>(`/v1/training-materials/${materialId}/retry`, {
    method: "POST",
  });
}

export function startPersonalizedReading(materialId: string): Promise<LearnerWorkspaceView> {
  return command(`/v1/runs/personalized/${materialId}`, "start_personalized_reading", {});
}

export function getObsidianPluginSyncStatus(): Promise<ObsidianPluginSyncStatus> {
  return request<ObsidianPluginSyncStatus>("/v1/assets/obsidian-plugin-status");
}

export async function createLearningAsset(input: LearningAssetInput): Promise<LearningAsset> {
  const initialContent = [input.content ? `> ${input.content}` : null, input.note ?? null]
    .filter((value): value is string => Boolean(value))
    .join("\n\n");
  const asset = await request<LearningAssetApiView>("/v1/assets", {
    method: "POST",
    body: JSON.stringify({
      kind: input.kind,
      title: input.title,
      tags: input.tags ?? [],
      source_type: input.sourceType ?? "manual",
      source_title: input.sourceTitle ?? null,
      source_task_id: input.sourceTaskId ?? null,
      source_annotation_id: input.sourceAnnotationId ?? null,
      source_intervention_id: input.sourceInterventionId ?? null,
      task_note_id: input.taskNoteId,
      // Kept only for this request so detailed captures go directly to the
      // vault bridge, never to browser storage or the metadata index.
      initial_content: input.capture ? null : initialContent || null,
      capture: input.capture
        ? {
            schema_version: input.capture.schemaVersion,
            segments: input.capture.segments.map((segment) => ({
              segment_id: segment.segmentId,
              role: segment.role,
              content: segment.content,
              origin: segment.origin,
              hint_level: segment.hintLevel ?? null,
            })),
          }
        : null,
    }),
  });
  return learningAssetFromApi(asset);
}

export async function extractVocabularyWords(text: string): Promise<string[]> {
  const result = await request<{ words: string[] }>("/v1/assets/vocabulary/extract", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
  return result.words;
}

export async function importVocabularyWords(words: string[]): Promise<VocabularyImportResult> {
  const result = await request<{ items: LearningAssetApiView[]; skipped_count: number }>(
    "/v1/assets/vocabulary/import",
    { method: "POST", body: JSON.stringify({ words }) },
  );
  return { items: result.items.map(learningAssetFromApi), skippedCount: result.skipped_count };
}

export async function syncLearningAsset(assetId: string): Promise<LearningAsset> {
  return learningAssetFromApi(
    await request<LearningAssetApiView>(`/v1/assets/${assetId}/sync`, {
      method: "POST",
    }),
  );
}

export function openLearningAsset(assetId: string): Promise<void> {
  return request<void>(`/v1/assets/${assetId}/open`, { method: "POST" });
}

export async function starLearningAsset(
  assetId: string,
  starred: boolean,
  expectedVersion: number,
): Promise<LearningAsset> {
  return learningAssetFromApi(
    await request<LearningAssetApiView>(`/v1/assets/${assetId}/star`, {
      method: "POST",
      body: JSON.stringify({ starred, expected_version: expectedVersion }),
    }),
  );
}
