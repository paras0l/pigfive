"""Learning assets, memory, Obsidian, and knowledge tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

learning_asset_index = sa.Table(
    "learning_asset_index",
    metadata,
    sa.Column("asset_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("asset_kind", sa.String(32), nullable=False),
    sa.Column("display_title", sa.String(240), nullable=False),
    sa.Column("tag_index", postgresql.JSONB(), nullable=False),
    sa.Column("source_type", sa.String(32), nullable=False),
    sa.Column("source_title", sa.String(240), nullable=True),
    sa.Column("source_task_id", sa.String(128), nullable=True),
    sa.Column("source_annotation_id", sa.String(128), nullable=True),
    sa.Column("source_intervention_id", sa.String(128), nullable=True),
    sa.Column("vault_provider", sa.String(32), nullable=False),
    sa.Column("vault_id", sa.String(128), nullable=True),
    sa.Column("document_id", sa.String(128), nullable=True),
    sa.Column("relative_path", sa.Text(), nullable=True),
    sa.Column("document_uri", sa.Text(), nullable=True),
    sa.Column("content_hash", sa.String(64), nullable=True),
    sa.Column("document_updated_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("evidence_status", sa.String(32), nullable=False),
    sa.Column("evidence_count", sa.Integer(), nullable=False),
    sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("starred", sa.Boolean(), nullable=False),
    sa.Column("sync_status", sa.String(32), nullable=False),
    sa.Column("sync_error_code", sa.String(64), nullable=True),
    sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.CheckConstraint(
        "sync_status::text = ANY (ARRAY['pending_export'::character varying, "
        "'applied_reported'::character varying, 'synced'::character varying, "
        "'conflict'::character varying, 'missing'::character varying, 'error'::character "
        "varying]::text[])",
        name="ck_learning_asset_index_sync_status",
    ),
    sa.CheckConstraint("evidence_count >= 0", name="ck_learning_asset_index_evidence_count"),
    sa.Index("ix_learning_asset_index_learner_created", "learner_id", "created_at"),
    sa.Index("ix_learning_asset_index_learner_kind", "learner_id", "asset_kind"),
    sa.Index("ix_learning_asset_review_due", "learner_id", "next_review_at"),
)

obsidian_sync_connections = sa.Table(
    "obsidian_sync_connections",
    metadata,
    sa.Column("scope_version", sa.BigInteger(), server_default="0", nullable=False),
    sa.Column("connection_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("secret_hash", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
)

obsidian_learning_context = sa.Table(
    "obsidian_learning_context",
    metadata,
    sa.Column("context_id", sa.String(64), primary_key=True),
    sa.Column("asset_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("connection_id", sa.String(128), nullable=False),
    sa.Column("source_key", sa.Text(), nullable=False),
    sa.Column("title", sa.String(240), nullable=False),
    sa.Column("asset_kind", sa.String(32), nullable=False),
    sa.Column("tags", postgresql.JSONB(), nullable=False),
    sa.Column("excerpt", sa.Text(), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_obsidian_context_learner_asset", "learner_id", "asset_id"),
    sa.Index("ix_obsidian_context_learner_received", "learner_id", "received_at"),
)

agent_memory_events = sa.Table(
    "agent_memory_events",
    metadata,
    sa.Column("event_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("project_key", sa.String(64), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("agent_name", sa.String(128), nullable=False),
    sa.Column("operation", sa.String(16), nullable=False),
    sa.Column("provider", sa.String(32), nullable=False),
    sa.Column("invocation_key", sa.String(128), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=True),
    sa.Column("task_id", sa.String(128), nullable=True),
    sa.Column("query_hash", sa.String(64), nullable=True),
    sa.Column("memory_ids", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "operation::text = ANY (ARRAY['recall'::character varying, 'remember'::character "
        "varying]::text[])",
        name="ck_agent_memory_event_operation",
    ),
    sa.UniqueConstraint(
        "project_key",
        "invocation_key",
        "operation",
        name="uq_agent_memory_invocation_operation",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_agent_memory_events_learner_created", "learner_id", "created_at"),
)

agent_working_memory = sa.Table(
    "agent_working_memory",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("agent_name", sa.String(128), primary_key=True),
    sa.Column("scope", sa.String(128), primary_key=True),
    sa.Column("memory_key", sa.String(128), primary_key=True),
    sa.Column("payload", postgresql.JSONB(), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_agent_working_memory_expiry", "expires_at"),
)

knowledge_source_records = sa.Table(
    "knowledge_source_records",
    metadata,
    sa.Column("source_record_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("provider", sa.String(80), nullable=False),
    sa.Column("connection_id", sa.String(128), nullable=False),
    sa.Column("source_key", sa.Text(), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("authorized_scope", postgresql.JSONB(), nullable=False),
    sa.Column("captured_content_ref", sa.String(500), nullable=False),
    sa.Column("supersedes_source_record_id", sa.String(128), nullable=True),
    sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "learner_id",
        "connection_id",
        "source_key",
        "content_hash",
        name="uq_knowledge_source_version",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_knowledge_source_lookup", "learner_id", "source_key", "captured_at"),
)

knowledge_source_payloads = sa.Table(
    "knowledge_source_payloads",
    metadata,
    sa.Column("source_record_id", sa.String(128), primary_key=True),
    sa.Column("content", sa.Text(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

learning_asset_content_projections = sa.Table(
    "learning_asset_content_projections",
    metadata,
    sa.Column("projection_id", sa.String(128), primary_key=True),
    sa.Column("asset_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("source_record_id", sa.String(128), nullable=False),
    sa.Column("schema_version", sa.String(64), nullable=False),
    sa.Column("decision", sa.String(16), nullable=False),
    sa.Column("reason_codes", postgresql.JSONB(), nullable=False),
    sa.Column("retained_segment_ids", postgresql.JSONB(), nullable=False),
    sa.Column("content", sa.Text(), nullable=True),
    sa.Column("content_hash", sa.String(64), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "decision::text = ANY (ARRAY['KEEP'::character varying, 'SPLIT'::character varying, "
        "'NOOP'::character varying, 'REVIEW'::character varying]::text[])",
        name="ck_asset_content_projection_decision",
    ),
    sa.ForeignKeyConstraint(
        ["asset_id"],
        ["learning_asset_index.asset_id"],
        name="learning_asset_content_projections_asset_id_fkey",
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ["source_record_id"],
        ["knowledge_source_records.source_record_id"],
        name="learning_asset_content_projections_source_record_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "asset_id",
        "source_record_id",
        "schema_version",
        name="uq_asset_content_projection_source",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_asset_content_projection_learner_asset", "learner_id", "asset_id", "created_at"),
)

atomic_knowledge_candidates = sa.Table(
    "atomic_knowledge_candidates",
    metadata,
    sa.Column("candidate_id", sa.String(128), primary_key=True),
    sa.Column("source_record_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("knowledge_kind", sa.String(48), nullable=False),
    sa.Column("canonical_key", sa.String(300), nullable=False),
    sa.Column("title", sa.String(240), nullable=False),
    sa.Column("claim", sa.Text(), nullable=False),
    sa.Column("source_spans", postgresql.JSONB(), nullable=False),
    sa.Column("examples", postgresql.JSONB(), nullable=False),
    sa.Column("conditions", postgresql.JSONB(), nullable=False),
    sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
    sa.Column("validation_status", sa.String(32), nullable=False),
    sa.Column("extractor_version", sa.String(80), nullable=False),
    sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "idempotency_key",
        name="atomic_knowledge_candidates_idempotency_key_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_atomic_candidate_canonical", "learner_id", "canonical_key"),
)

knowledge_change_proposals = sa.Table(
    "knowledge_change_proposals",
    metadata,
    sa.Column("proposal_id", sa.String(128), primary_key=True),
    sa.Column("run_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("candidate_id", sa.String(128), nullable=False),
    sa.Column("action", sa.String(32), nullable=False),
    sa.Column("existing_asset_matches", postgresql.JSONB(), nullable=False),
    sa.Column("field_changes", postgresql.JSONB(), nullable=False),
    sa.Column("source_spans", postgresql.JSONB(), nullable=False),
    sa.Column("conflicts", postgresql.JSONB(), nullable=False),
    sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
    sa.Column("requires_human_review", sa.Boolean(), nullable=False),
    sa.Column("destination", sa.String(32), nullable=False),
    sa.Column("idempotency_key", sa.String(180), nullable=False, unique=True),
    sa.Column("expected_asset_version", sa.Integer(), nullable=True),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("reviewer_id", sa.String(128), nullable=True),
    sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("committed_asset_id", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "idempotency_key",
        name="knowledge_change_proposals_idempotency_key_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_knowledge_proposal_review_queue", "learner_id", "status", "created_at"),
)

knowledge_relations = sa.Table(
    "knowledge_relations",
    metadata,
    sa.Column("relation_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("relation_type", sa.String(48), nullable=False),
    sa.Column("from_entity_id", sa.String(128), nullable=False),
    sa.Column("from_version", sa.Integer(), nullable=False),
    sa.Column("to_entity_id", sa.String(128), nullable=False),
    sa.Column("to_version", sa.Integer(), nullable=False),
    sa.Column("source_spans", postgresql.JSONB(), nullable=False),
    sa.Column("supersedes_relation_id", sa.String(128), nullable=True),
    sa.Column("idempotency_key", sa.String(180), nullable=False, unique=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "idempotency_key",
        name="knowledge_relations_idempotency_key_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
)

# Factual-memory authority and delivery tables. These are deliberately additive:
# legacy context/candidate tables remain staging and compatibility projections.
learner_memory_security = sa.Table(
    "learner_memory_security",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("generation", sa.BigInteger(), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("generation >= 1", name="ck_learner_memory_security_generation"),
)

memory_source_streams = sa.Table(
    "memory_source_streams",
    metadata,
    sa.Column("in_scope", sa.Boolean(), server_default=sa.true(), nullable=False),
    sa.Column("source_stream_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("provider", sa.String(32), nullable=False),
    sa.Column("connection_id", sa.String(128), nullable=True),
    sa.Column("stable_document_id", sa.String(256), nullable=False),
    sa.Column("observed_head_revision_id", sa.String(128), nullable=True),
    sa.Column("retrievable_head_revision_id", sa.String(128), nullable=True),
    sa.Column("tombstoned_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "learner_id",
        "provider",
        "stable_document_id",
        name="uq_memory_source_stable_document",
    ),
    sa.Index("ix_memory_source_stream_learner", "learner_id", "updated_at"),
)

memory_source_revisions = sa.Table(
    "memory_source_revisions",
    metadata,
    sa.Column("study_body", sa.Text()),
    sa.Column("study_asset_id", sa.String(128)),
    sa.Column("study_indexed_at", sa.DateTime(timezone=True)),
    sa.Column("source_revision_id", sa.String(128), primary_key=True),
    sa.Column(
        "source_stream_id",
        sa.String(128),
        sa.ForeignKey("memory_source_streams.source_stream_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("server_revision", sa.BigInteger(), nullable=False),
    sa.Column("parent_revision_id", sa.String(128), nullable=True),
    sa.Column("base_content_hash", sa.String(64), nullable=True),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("source_key", sa.Text(), nullable=False),
    sa.Column("title", sa.String(240), nullable=False),
    sa.Column("asset_kind", sa.String(32), nullable=False),
    sa.Column("tags", postgresql.JSONB(), nullable=False),
    sa.Column("excerpt", sa.Text(), nullable=False),
    sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revision_status", sa.String(24), nullable=False),
    sa.UniqueConstraint(
        "source_stream_id", "server_revision", name="uq_memory_source_server_revision"
    ),
    sa.CheckConstraint(
        "revision_status IN ('OBSERVED', 'CONFLICT', 'TOMBSTONED')",
        name="ck_memory_source_revision_status",
    ),
    sa.CheckConstraint("server_revision >= 1", name="ck_memory_source_server_revision"),
    sa.ForeignKeyConstraint(
        ["source_stream_id"],
        ["memory_source_streams.source_stream_id"],
        name="memory_source_revisions_source_stream_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index("ix_memory_source_revision_learner", "learner_id", "observed_at"),
)

source_purpose_grants = sa.Table(
    "source_purpose_grants",
    metadata,
    sa.Column(
        "source_stream_id",
        sa.String(128),
        sa.ForeignKey("memory_source_streams.source_stream_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("purpose", sa.String(32), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("active", sa.Boolean(), nullable=False),
    sa.Column("version", sa.BigInteger(), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "purpose IN ('recall_to_agent', 'remote_embedding', 'human_review', "
        "'eval_export', 'writeback')",
        name="ck_source_purpose_grant_purpose",
    ),
    sa.CheckConstraint("version >= 1", name="ck_source_purpose_grant_version"),
    sa.ForeignKeyConstraint(
        ["source_stream_id"],
        ["memory_source_streams.source_stream_id"],
        name="source_purpose_grants_source_stream_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index("ix_source_purpose_grant_learner_active", "learner_id", "purpose", "active"),
)

memory_assertions = sa.Table(
    "memory_assertions",
    metadata,
    sa.Column("assertion_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("current_accepted_version_id", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_memory_assertion_learner", "learner_id", "updated_at"),
)

memory_assertion_versions = sa.Table(
    "memory_assertion_versions",
    metadata,
    sa.Column("assertion_version_id", sa.String(128), primary_key=True),
    sa.Column(
        "assertion_id",
        sa.String(128),
        sa.ForeignKey("memory_assertions.assertion_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("version", sa.BigInteger(), nullable=False),
    sa.Column("knowledge_kind", sa.String(48), nullable=False),
    sa.Column("canonical_key", sa.String(300), nullable=False),
    sa.Column("title", sa.String(240), nullable=False),
    sa.Column("claim", sa.Text(), nullable=False),
    sa.Column("conditions", postgresql.JSONB(), nullable=False),
    sa.Column("lifecycle", sa.String(24), nullable=False),
    sa.Column("extractor_version", sa.String(80), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("assertion_id", "version", name="uq_memory_assertion_version"),
    sa.CheckConstraint(
        "lifecycle IN ('PROPOSED', 'ACCEPTED', 'SUPERSEDED', 'CONFLICT', 'WITHDRAWN')",
        name="ck_memory_assertion_lifecycle",
    ),
    sa.ForeignKeyConstraint(
        ["assertion_id"],
        ["memory_assertions.assertion_id"],
        name="memory_assertion_versions_assertion_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index("ix_memory_assertion_version_learner_lifecycle", "learner_id", "lifecycle"),
)

memory_assertion_supports = sa.Table(
    "memory_assertion_supports",
    metadata,
    sa.Column("support_id", sa.String(128), primary_key=True),
    sa.Column(
        "assertion_version_id",
        sa.String(128),
        sa.ForeignKey("memory_assertion_versions.assertion_version_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "source_revision_id",
        sa.String(128),
        sa.ForeignKey("memory_source_revisions.source_revision_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("stance", sa.String(16), nullable=False),
    sa.Column("source_span", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "assertion_version_id",
        "source_revision_id",
        "stance",
        name="uq_memory_assertion_support",
    ),
    sa.CheckConstraint(
        "stance IN ('SUPPORT', 'REFUTE', 'MENTION')", name="ck_memory_assertion_stance"
    ),
    sa.ForeignKeyConstraint(
        ["assertion_version_id"],
        ["memory_assertion_versions.assertion_version_id"],
        name="memory_assertion_supports_assertion_version_id_fkey",
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ["source_revision_id"],
        ["memory_source_revisions.source_revision_id"],
        name="memory_assertion_supports_source_revision_id_fkey",
        ondelete="RESTRICT",
    ),
)

assertion_search_index = sa.Table(
    "assertion_search_index",
    metadata,
    sa.Column(
        "assertion_version_id",
        sa.String(128),
        sa.ForeignKey("memory_assertion_versions.assertion_version_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("analyzer_version", sa.String(32), nullable=False),
    sa.Column("search_text", sa.Text(), nullable=False),
    sa.Column("search_tokens", postgresql.JSONB(), nullable=False),
    sa.Column("search_vector", postgresql.TSVECTOR(), nullable=False),
    sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["assertion_version_id"],
        ["memory_assertion_versions.assertion_version_id"],
        name="assertion_search_index_assertion_version_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index("ix_assertion_search_learner", "learner_id"),
    sa.Index("ix_assertion_search_vector", "search_vector", postgresql_using="gin"),
)

vault_delivery_commands = sa.Table(
    "vault_delivery_commands",
    metadata,
    sa.Column(
        "message_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("outbox_messages.message_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("asset_id", sa.String(128), nullable=False),
    sa.Column("operation", sa.String(24), nullable=False),
    sa.Column("target_channel", sa.String(16), nullable=False),
    sa.Column("target_connection_id", sa.String(128), nullable=True),
    sa.Column("generation", sa.BigInteger(), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("command_payload", postgresql.JSONB(), nullable=False),
    sa.Column("lease_owner", sa.String(180), nullable=True),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "operation IN ('CREATE', 'APPEND_PATCH')", name="ck_vault_delivery_operation"
    ),
    sa.CheckConstraint("target_channel IN ('plugin', 'bridge')", name="ck_vault_delivery_channel"),
    sa.CheckConstraint(
        "status IN ('PENDING', 'LEASED', 'APPLIED_REPORTED', 'RECONCILED', "
        "'CONFLICT', 'CANCELED', 'DEAD_LETTER')",
        name="ck_vault_delivery_status",
    ),
    sa.CheckConstraint("generation >= 1", name="ck_vault_delivery_generation"),
    sa.ForeignKeyConstraint(
        ["message_id"],
        ["outbox_messages.message_id"],
        name="vault_delivery_commands_message_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index(
        "ix_vault_delivery_target_status",
        "target_channel",
        "target_connection_id",
        "status",
        "created_at",
    ),
)

vault_delivery_attempts = sa.Table(
    "vault_delivery_attempts",
    metadata,
    sa.Column("attempt_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column(
        "message_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("vault_delivery_commands.message_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("generation", sa.BigInteger(), nullable=False),
    sa.Column("attempt_number", sa.Integer(), nullable=False),
    sa.Column("owner", sa.String(180), nullable=False),
    sa.Column("result", sa.String(32), nullable=False),
    sa.Column("error_code", sa.String(128), nullable=True),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "message_id", "generation", "attempt_number", name="uq_vault_delivery_attempt"
    ),
    sa.ForeignKeyConstraint(
        ["message_id"],
        ["vault_delivery_commands.message_id"],
        name="vault_delivery_attempts_message_id_fkey",
        ondelete="CASCADE",
    ),
)

vault_delivery_receipts = sa.Table(
    "vault_delivery_receipts",
    metadata,
    sa.Column("receipt_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column(
        "message_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("vault_delivery_commands.message_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("generation", sa.BigInteger(), nullable=False),
    sa.Column("connection_id", sa.String(128), nullable=True),
    sa.Column("result", sa.String(24), nullable=False),
    sa.Column("source_key", sa.Text(), nullable=True),
    sa.Column("content_hash", sa.String(64), nullable=True),
    sa.Column("modified_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("vault_name", sa.String(128), nullable=True),
    sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "message_id", "generation", "result", name="uq_vault_delivery_receipt_result"
    ),
    sa.CheckConstraint(
        "result IN ('APPLIED_REPORTED', 'OBSERVED_BACK', 'CONFLICT')",
        name="ck_vault_delivery_receipt_result",
    ),
    sa.ForeignKeyConstraint(
        ["message_id"],
        ["vault_delivery_commands.message_id"],
        name="vault_delivery_receipts_message_id_fkey",
        ondelete="CASCADE",
    ),
)

memory_retrieval_runs = sa.Table(
    "memory_retrieval_runs",
    metadata,
    sa.Column("retrieval_run_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("invocation_key", sa.String(128), nullable=False),
    sa.Column("query_hash", sa.String(64), nullable=False),
    sa.Column("security_generation", sa.BigInteger(), nullable=False),
    sa.Column("analyzer_version", sa.String(32), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint("invocation_key", name="uq_memory_retrieval_invocation"),
)

memory_retrieval_items = sa.Table(
    "memory_retrieval_items",
    metadata,
    sa.Column("source_revision_id", sa.String(128)),
    sa.Column("grant_version", sa.BigInteger()),
    sa.Column("asset_id", sa.String(128)),
    sa.Column("retrieval_item_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column(
        "retrieval_run_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("memory_retrieval_runs.retrieval_run_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("assertion_version_id", sa.String(128), nullable=False),
    sa.Column("stage", sa.String(16), nullable=False),
    sa.Column("rank", sa.Integer(), nullable=True),
    sa.Column("reason_codes", postgresql.JSONB(), nullable=False),
    sa.Column("reference_hash", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "retrieval_run_id", "assertion_version_id", "stage", name="uq_memory_retrieval_item"
    ),
    sa.CheckConstraint(
        "stage IN ('TOP_N', 'SELECTED', 'INJECTED', 'CITED')",
        name="ck_memory_retrieval_stage",
    ),
    sa.ForeignKeyConstraint(
        ["retrieval_run_id"],
        ["memory_retrieval_runs.retrieval_run_id"],
        name="memory_retrieval_items_retrieval_run_id_fkey",
        ondelete="CASCADE",
    ),
)

memory_deletion_ledger = sa.Table(
    "memory_deletion_ledger",
    metadata,
    sa.Column("deletion_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("source_stream_id", sa.String(128), nullable=True),
    sa.Column("reason", sa.String(64), nullable=False),
    sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("online_invalidated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("derived_purged_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("backup_replay_required", sa.Boolean(), nullable=False),
)

__all__ = [
    "agent_memory_events",
    "agent_working_memory",
    "assertion_search_index",
    "atomic_knowledge_candidates",
    "knowledge_change_proposals",
    "knowledge_relations",
    "knowledge_source_payloads",
    "knowledge_source_records",
    "learner_memory_security",
    "learning_asset_content_projections",
    "learning_asset_index",
    "memory_assertion_supports",
    "memory_assertion_versions",
    "memory_assertions",
    "memory_deletion_ledger",
    "memory_retrieval_items",
    "memory_retrieval_runs",
    "memory_source_revisions",
    "memory_source_streams",
    "obsidian_learning_context",
    "obsidian_sync_connections",
    "source_purpose_grants",
    "vault_delivery_attempts",
    "vault_delivery_commands",
    "vault_delivery_receipts",
]
