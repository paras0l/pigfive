export type LearningKind =
  | "vocabulary"
  | "grammar"
  | "writing_expression"
  | "reading_skill"
  | "exam_skill"
  | "writing_skill";

export interface SyncSettings {
  apiBaseUrl: string;
  connectionId: string;
  syncSecret: string;
  allowedFolders: string;
  allowedTags: string;
  maxNotes: number;
  maxExcerptCharacters: number;
  autoSync: boolean;
  libraryVersion: number;
  lastSyncedAt: string;
  lastSyncError: string;
  lastSyncSummary: string;
  sourceHeads: Record<string, string>;
  scopeVersion: number;
  studyFullHeads: Record<string, string>;
}

export interface LearningContextEntry {
  source_key: string;
  document_id: string;
  base_content_hash?: string;
  content_hash: string;
  asset_id?: string;
  title: string;
  kind: LearningKind;
  tags: string[];
  excerpt: string;
  modified_at: string;
  study_body?: string;
  study_full?: boolean;
  study_excerpt?: string;
  authorized_content?: {
    scope_prefix: string;
    content: string;
    content_hash: string;
  };
}

export interface PendingAssetExport {
  export_id: string;
  asset_id: string;
  kind: LearningKind;
  title: string;
  tags: string[];
  source_type: string;
  source_task_id: string | null;
  initial_content: string | null;
  operation: "CREATE" | "APPEND_PATCH";
  source_key: string | null;
  expected_content_hash: string | null;
  patch_content: string | null;
  knowledge_proposal_id: string | null;
  delivery_generation: number;
}

export interface OrganizationAction {
  action_id: string;
  source_key: string;
  target_folder: string;
  kind: LearningKind;
  reason: string;
}

export interface OrganizationPlan {
  run_id: string;
  status: "queued" | "planned" | "noop";
  inbox_count: number;
  classified_count: number;
  actions: OrganizationAction[];
  knowledge_status: string;
  needs_full_content_source_keys: string[];
}

export interface ImportResponse {
  imported: number;
  conflicts: { document_id: string; source_key: string; reason: string }[];
  source_heads: Record<string, string>;
  scope_version?: number;
  organization: OrganizationPlan | null;
}
