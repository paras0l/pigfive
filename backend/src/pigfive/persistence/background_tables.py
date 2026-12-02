"""Durable background execution and operational projection tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

outbox_messages = sa.Table(
    "outbox_messages",
    metadata,
    sa.Column("message_id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("topic", sa.String(96), nullable=False),
    sa.Column("aggregate_id", sa.String(128), nullable=False),
    sa.Column("payload", postgresql.JSONB(), nullable=False),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("attempt_count", sa.Integer(), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("attempt_count >= 0", name="ck_outbox_attempt_count_nonnegative"),
    sa.Index("ix_outbox_pending_available", "status", "available_at"),
)

obsidian_organizer_runs = sa.Table(
    "obsidian_organizer_runs",
    metadata,
    sa.Column("run_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("trigger_type", sa.String(32), nullable=False),
    sa.Column("trigger_key", sa.String(128), nullable=False, unique=True),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("prompt_id", sa.String(160), nullable=False),
    sa.Column("prompt_version", sa.String(32), nullable=False),
    sa.Column("plan", postgresql.JSONB(), nullable=False),
    sa.Column("error_code", sa.String(128), nullable=True),
    sa.Column("knowledge_status", sa.String(40), nullable=False),
    sa.Column("runtime_kind", sa.String(32), nullable=False),
    sa.Column("graph_thread_id", sa.String(180), nullable=True),
    sa.Column("graph_version", sa.String(64), nullable=True),
    sa.Column("knowledge_claimed_by", sa.String(180), nullable=True),
    sa.Column("knowledge_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("knowledge_attempt_count", sa.Integer(), nullable=False),
    sa.Column("source_record_ids", postgresql.JSONB(), nullable=False),
    sa.Column("candidate_ids", postgresql.JSONB(), nullable=False),
    sa.Column("proposal_ids", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("planned_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        "knowledge_status::text = ANY (ARRAY['source_capture_required'::character varying, "
        "'extracting'::character varying, 'matching'::character varying, "
        "'awaiting_review'::character varying, 'committing'::character varying, "
        "'validation_scheduled'::character varying, 'classified_legacy'::character varying, "
        "'needs_more_context'::character varying, 'rejected'::character varying, "
        "'failed'::character varying]::text[])",
        name="ck_obsidian_organizer_knowledge_status",
    ),
    sa.CheckConstraint(
        "runtime_kind::text = ANY (ARRAY['explicit_state_machine'::character varying, "
        "'langgraph'::character varying]::text[])",
        name="ck_obsidian_organizer_runtime_kind",
    ),
    sa.CheckConstraint(
        "status::text = ANY (ARRAY['queued'::character varying, 'planned'::character varying, "
        "'completed'::character varying, 'failed'::character varying, 'noop'::character "
        "varying]::text[])",
        name="ck_obsidian_organizer_status",
    ),
    sa.UniqueConstraint(
        "trigger_key",
        name="uq_obsidian_organizer_trigger",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_obsidian_organizer_learner_status", "learner_id", "status", "created_at"),
)

personalized_training_materials = sa.Table(
    "personalized_training_materials",
    metadata,
    sa.Column("material_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("title", sa.String(240), nullable=False),
    sa.Column("paragraphs", postgresql.JSONB(), nullable=False),
    sa.Column("focus_points", postgresql.JSONB(), nullable=False),
    sa.Column("source_context_ids", postgresql.JSONB(), nullable=False),
    sa.Column("source_kind", sa.String(32), nullable=False),
    sa.Column("request_origin", sa.String(32), nullable=False),
    sa.Column("schedule_key", sa.String(180), nullable=True),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("generation_attempt_count", sa.Integer(), nullable=False),
    sa.Column("generation_error_code", sa.String(128), nullable=True),
    sa.Column("next_generation_attempt_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("claimed_by", sa.String(160), nullable=True),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("requested_goal", sa.String(240), nullable=False),
    sa.Column("requested_kinds", postgresql.JSONB(), nullable=False),
    sa.Column("evidence_target_asset_ids", postgresql.JSONB(), nullable=False),
    sa.Column("quality_status", sa.String(32), nullable=False),
    sa.Column("quality_reports", postgresql.JSONB(), nullable=False),
    sa.Column("objective_bundle", postgresql.JSONB(), nullable=False),
    sa.Column("question_bank", postgresql.JSONB(), nullable=False),
    sa.Column("grammar_annotations", postgresql.JSONB(), nullable=False),
    sa.Column("runtime_kind", sa.String(32), nullable=False),
    sa.Column("graph_thread_id", sa.String(180), nullable=True),
    sa.Column("graph_version", sa.String(64), nullable=True),
    sa.Column("publish_checkpoint_due_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("active_workflow_run_id", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "quality_status::text = ANY (ARRAY['not_evaluated'::character varying, "
        "'structurally_validated'::character varying, 'semantic_review_required'::character "
        "varying, 'semantic_reviewed'::character varying, 'rejected'::character varying, "
        "'unverified_legacy'::character varying]::text[])",
        name="ck_personalized_material_quality_status",
    ),
    sa.CheckConstraint(
        "request_origin::text = ANY (ARRAY['automatic_due'::character varying, "
        "'learner_generated'::character varying, 'learner_imported'::character varying]::text[])",
        name="ck_personalized_training_material_request_origin",
    ),
    sa.CheckConstraint(
        "runtime_kind::text = ANY (ARRAY['explicit_state_machine'::character varying, "
        "'langgraph'::character varying]::text[])",
        name="ck_personalized_material_runtime_kind",
    ),
    sa.CheckConstraint(
        "source_kind::text = ANY (ARRAY['agent_generated'::character varying, "
        "'imported'::character varying]::text[])",
        name="ck_personalized_training_material_source_kind",
    ),
    sa.CheckConstraint(
        "status::text = ANY (ARRAY['requested'::character varying, 'generating'::character "
        "varying, 'validating'::character varying, 'awaiting_review'::character varying, "
        "'ready'::character varying, 'in_progress'::character varying, 'completed'::character "
        "varying, 'generation_failed'::character varying, 'rejected'::character varying]::text[])",
        name="ck_personalized_material_generation_status",
    ),
    sa.Index(
        "ix_personalized_material_claimable", "status", "next_generation_attempt_at", "created_at"
    ),
    sa.Index(
        "ix_personalized_material_quality_status", "learner_id", "quality_status", "created_at"
    ),
    sa.Index(
        "ix_personalized_material_publish_checkpoint_due",
        "publish_checkpoint_due_at",
        "material_id",
        postgresql_where=sa.text("publish_checkpoint_due_at IS NOT NULL"),
    ),
    sa.Index("ix_personalized_training_active_run", "active_workflow_run_id"),
    sa.Index("ix_personalized_training_learner_created", "learner_id", "created_at"),
    sa.Index(
        "uq_personalized_training_material_schedule_key",
        "schedule_key",
        unique=True,
        postgresql_where=sa.text("(schedule_key IS NOT NULL)"),
    ),
)

reading_evidence_snapshots = sa.Table(
    "reading_evidence_snapshots",
    metadata,
    sa.Column("snapshot_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=False, unique=True),
    sa.Column("objective_bundle_id", sa.String(128), nullable=False),
    sa.Column("reading_artifact_id", sa.String(128), nullable=False),
    sa.Column("reading_artifact_version", sa.Integer(), nullable=False),
    sa.Column("payload", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.UniqueConstraint(
        "task_id",
        name="reading_evidence_snapshots_task_id_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_reading_evidence_learner_created", "learner_id", "created_at"),
)

personalized_material_events = sa.Table(
    "personalized_material_events",
    metadata,
    sa.Column("event_id", sa.BigInteger(), primary_key=True, autoincrement=True),
    sa.Column("material_id", sa.String(128), nullable=False),
    sa.Column("event_type", sa.String(64), nullable=False),
    sa.Column("stage", sa.String(64), nullable=False),
    sa.Column("attempt", sa.Integer(), nullable=True),
    sa.Column("message", sa.Text(), nullable=False),
    sa.Column("detail", postgresql.JSONB(), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["material_id"],
        ["personalized_training_materials.material_id"],
        name="personalized_material_events_material_id_fkey",
        ondelete="CASCADE",
    ),
    sa.Index("ix_personalized_material_events_material_occurred", "material_id", "occurred_at"),
)

__all__ = [
    "obsidian_organizer_runs",
    "outbox_messages",
    "personalized_material_events",
    "personalized_training_materials",
    "reading_evidence_snapshots",
]
