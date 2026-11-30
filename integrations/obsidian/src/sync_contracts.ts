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
  wikiMigrated: boolean;
  wikiPublished?: { sourceDigest: string; files: Record<string, string> };
  wikiPending?: Record<string, string[]>;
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

export interface ImportResponse {
  imported: number;
  conflicts: { document_id: string; source_key: string; reason: string }[];
  source_heads: Record<string, string>;
  scope_version?: number;
}

export interface WikiEdition {
  source_digest: string;
  files: Record<string, string> | null;
}
