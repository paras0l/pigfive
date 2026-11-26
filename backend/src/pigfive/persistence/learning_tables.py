"""Training runs, tasks, evidence, and learner-state tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

learner_profile_snapshots = sa.Table(
    "learner_profile_snapshots",
    metadata,
    sa.Column("learner_snapshot_id", sa.String(128), primary_key=True),
    sa.Column("snapshot", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

workflow_runs = sa.Table(
    "workflow_runs",
    metadata,
    sa.Column("workflow_run_id", sa.String(128), primary_key=True),
    sa.Column("learner_snapshot_id", sa.String(128), nullable=True),
    sa.Column("learner_id", sa.String(128), nullable=True),
    sa.Column("run_kind", sa.String(32), nullable=False),
    sa.Column("predecessor_run_id", sa.String(128), nullable=True, unique=True),
    sa.Column("workflow_version", sa.String(128), nullable=False),
    sa.Column("state", sa.String(32), nullable=False),
    sa.Column("stage", sa.String(32), nullable=True),
    sa.Column("checkpoint_id", sa.String(128), nullable=False),
    sa.Column("model_call_count", sa.Integer(), nullable=False),
    sa.Column("cost_usd", sa.Numeric(8, 4), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("calibration_fallback_approved", sa.Boolean(), nullable=False),
    sa.Column("difficulty_feedback_status", sa.String(32), nullable=False),
    sa.Column("difficulty_rating", sa.String(32), nullable=True),
    sa.Column("next_task_placeholder_id", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("cost_usd >= 0::numeric AND cost_usd <= 10::numeric", name="ck_run_cost"),
    sa.CheckConstraint(
        "model_call_count >= 0 AND model_call_count <= 100", name="ck_run_model_calls"
    ),
    sa.ForeignKeyConstraint(
        ["learner_id"],
        ["learners.learner_id"],
        name="fk_workflow_runs_learner",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["learner_snapshot_id"],
        ["learner_profile_snapshots.learner_snapshot_id"],
        name="fk_workflow_run_learner_snapshot",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["predecessor_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="fk_workflow_run_predecessor",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "predecessor_run_id",
        name="uq_workflow_run_predecessor",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_workflow_runs_learner_updated", "learner_id", "updated_at"),
)

run_task_refs = sa.Table(
    "run_task_refs",
    metadata,
    sa.Column("workflow_run_id", sa.String(128), primary_key=True),
    sa.Column("role", sa.String(32), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("task_type", sa.String(32), nullable=False),
    sa.Column("content_version_id", sa.String(128), nullable=False),
    sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="run_task_refs_task_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="run_task_refs_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "task_id",
        name="run_task_refs_task_id_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
)

run_task_completion_events = sa.Table(
    "run_task_completion_events",
    metadata,
    sa.Column("completion_event_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("completed_task_version", sa.Integer(), nullable=False),
    sa.Column("highest_hint_level", sa.SmallInteger(), nullable=False),
    sa.CheckConstraint("completed_task_version >= 1", name="ck_run_task_completed_version"),
    sa.CheckConstraint(
        "highest_hint_level >= 0 AND highest_hint_level <= 4", name="ck_run_task_hint_level"
    ),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="run_task_completion_events_task_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="run_task_completion_events_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "task_id",
        name="run_task_completion_events_task_id_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
)

material_match_decisions = sa.Table(
    "material_match_decisions",
    metadata,
    sa.Column("decision_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("learner_snapshot_id", sa.String(128), nullable=False),
    sa.Column("candidate_version_ids", postgresql.JSONB(), nullable=False),
    sa.Column("selected_content_version_id", sa.String(128), nullable=False),
    sa.Column("policy_version", sa.String(128), nullable=False),
    sa.Column("conservative", sa.Boolean(), nullable=False),
    sa.Column("reason_codes", postgresql.JSONB(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="material_match_decisions_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
)

difficulty_feedback_events = sa.Table(
    "difficulty_feedback_events",
    metadata,
    sa.Column("feedback_event_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("status", sa.String(32), nullable=False),
    sa.Column("rating", sa.String(32), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="difficulty_feedback_events_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
)

material_feedback_events = sa.Table(
    "material_feedback_events",
    metadata,
    sa.Column("feedback_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=False, unique=True),
    sa.Column("content_version_id", sa.String(128), nullable=False),
    sa.Column("sentiment", sa.String(16), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "sentiment::text = ANY (ARRAY['good'::character varying, 'bad'::character "
        "varying]::text[])",
        name="ck_material_feedback_events_sentiment",
    ),
    sa.UniqueConstraint(
        "task_id",
        name="material_feedback_events_task_id_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_material_feedback_events_learner_created", "learner_id", "created_at"),
)

learner_level_assessments = sa.Table(
    "learner_level_assessments",
    metadata,
    sa.Column("assessment_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("trigger_workflow_run_id", sa.String(128), nullable=False),
    sa.Column("trigger_kind", sa.String(32), nullable=False),
    sa.Column("trigger_key", sa.String(180), nullable=False, unique=True),
    sa.Column("trigger_sequence", sa.BigInteger(), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("runtime_kind", sa.String(32), nullable=False),
    sa.Column("graph_thread_id", sa.String(260), nullable=False),
    sa.Column("graph_version", sa.String(64), nullable=True),
    sa.Column("current_node", sa.String(64), nullable=True),
    sa.Column("claimed_by", sa.String(180), nullable=True),
    sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("max_attempts", sa.SmallInteger(), nullable=False),
    sa.Column("evidence_summary", postgresql.JSONB(), nullable=False),
    sa.Column("evidence_refs", postgresql.JSONB(), nullable=False),
    sa.Column("evidence_watermark", postgresql.JSONB(), nullable=False),
    sa.Column("evidence_snapshot_hash", sa.String(64), nullable=True),
    sa.Column("assessment_policy_version", sa.String(64), nullable=False),
    sa.Column("decision_trace", postgresql.JSONB(), nullable=False),
    sa.Column("outcome_code", sa.String(40), nullable=True),
    sa.Column("overall_level", sa.String(32), nullable=True),
    sa.Column("dimensions", postgresql.JSONB(), nullable=False),
    sa.Column("confidence_band", sa.String(16), nullable=True),
    sa.Column("evidence_count", sa.Integer(), nullable=False),
    sa.Column("reason_codes", postgresql.JSONB(), nullable=False),
    sa.Column("missing_dimensions", postgresql.JSONB(), nullable=False),
    sa.Column("change_set", postgresql.JSONB(), nullable=True),
    sa.Column("next_evidence_constraint", postgresql.JSONB(), nullable=True),
    sa.Column("projection_applied", sa.Boolean(), nullable=False),
    sa.Column("commit_idempotency_key", sa.String(180), nullable=True),
    sa.Column("record_version", sa.Integer(), nullable=False),
    sa.Column("attempt_count", sa.Integer(), nullable=False),
    sa.Column("error_code", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        "NOT projection_applied OR status::text = 'completed'::text AND outcome_code::text = "
        "'projection_updated'::text",
        name="ck_learner_level_assessments_projection",
    ),
    sa.CheckConstraint(
        "evidence_snapshot_hash IS NULL OR evidence_snapshot_hash::text ~ '^[0-9a-f]{64}$'::text",
        name="ck_learner_level_assessments_snapshot_hash",
    ),
    sa.CheckConstraint(
        "outcome_code IS NULL OR (outcome_code::text = ANY "
        "(ARRAY['projection_updated'::character varying, 'no_change'::character varying, "
        "'needs_more_evidence'::character varying]::text[]))",
        name="ck_learner_level_assessments_outcome",
    ),
    sa.CheckConstraint(
        "runtime_kind::text = ANY (ARRAY['explicit_state_machine'::character varying, "
        "'langgraph'::character varying, 'shadow'::character varying]::text[])",
        name="ck_learner_level_assessments_runtime_kind",
    ),
    sa.CheckConstraint(
        "status::text = 'completed'::text AND completed_at IS NOT NULL AND outcome_code IS NOT "
        "NULL OR status::text <> 'completed'::text AND completed_at IS NULL AND outcome_code IS "
        "NULL",
        name="ck_learner_level_assessments_completion",
    ),
    sa.CheckConstraint(
        "status::text = 'running'::text AND claimed_by IS NOT NULL AND lease_expires_at IS NOT "
        "NULL OR status::text <> 'running'::text AND claimed_by IS NULL AND lease_expires_at IS "
        "NULL",
        name="ck_learner_level_assessments_lease",
    ),
    sa.CheckConstraint(
        "status::text = ANY (ARRAY['queued'::character varying, 'running'::character varying, "
        "'retry_scheduled'::character varying, 'awaiting_review'::character varying, "
        "'completed'::character varying, 'failed'::character varying, 'cancelled'::character "
        "varying, 'superseded'::character varying]::text[])",
        name="ck_learner_level_assessments_status",
    ),
    sa.CheckConstraint(
        "trigger_sequence >= 1 AND record_version >= 1 AND attempt_count >= 0 AND max_attempts "
        ">= 1 AND max_attempts <= 10",
        name="ck_learner_level_assessments_versions",
    ),
    sa.UniqueConstraint(
        "commit_idempotency_key",
        name="uq_learner_level_assessments_commit_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.UniqueConstraint(
        "graph_thread_id",
        name="uq_learner_level_assessments_graph_thread",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.UniqueConstraint(
        "learner_id",
        "trigger_sequence",
        name="uq_learner_level_assessments_learner_sequence",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.UniqueConstraint(
        "trigger_key",
        name="uq_learner_level_assessments_trigger_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_learner_level_assessments_claim", "status", "next_attempt_at", "created_at"),
    sa.Index("ix_learner_level_assessments_learner_completed", "learner_id", "completed_at"),
    sa.Index("ix_learner_level_assessments_learner_sequence", "learner_id", "trigger_sequence"),
    sa.Index("ix_learner_level_assessments_status_created", "status", "created_at"),
    sa.Index(
        "uq_learner_level_assessments_active_learner",
        "learner_id",
        unique=True,
        postgresql_where=sa.text(
            "((status)::text = ANY ((ARRAY['running'::character varying, "
            "'awaiting_review'::character varying])::text[]))"
        ),
    ),
    sa.Index(
        "uq_learner_level_assessments_current_projection",
        "learner_id",
        unique=True,
        postgresql_where=sa.text("projection_applied"),
    ),
)

learner_level_assessment_reviews = sa.Table(
    "learner_level_assessment_reviews",
    metadata,
    sa.Column("review_id", sa.String(128), primary_key=True),
    sa.Column("assessment_id", sa.String(128), nullable=False),
    sa.Column("expected_record_version", sa.Integer(), nullable=False),
    sa.Column("reviewer_ref", sa.String(128), nullable=False),
    sa.Column("decision", sa.String(48), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("rationale", sa.Text(), nullable=False),
    sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
    sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("resume_message_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
    sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        "decision::text = ANY (ARRAY['accept_candidate'::character varying, "
        "'require_more_evidence'::character varying, 'keep_previous_projection'::character "
        "varying, 'terminate_assessment'::character varying]::text[])",
        name="ck_level_review_decision",
    ),
    sa.CheckConstraint("expected_record_version >= 1", name="ck_level_review_version"),
    sa.ForeignKeyConstraint(
        ["assessment_id"],
        ["learner_level_assessments.assessment_id"],
        name="learner_level_assessment_reviews_assessment_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "idempotency_key",
        name="learner_level_assessment_reviews_idempotency_key_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.UniqueConstraint(
        "resume_message_id",
        name="learner_level_assessment_reviews_resume_message_id_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_level_reviews_assessment_decided", "assessment_id", "decided_at"),
)

learner_profile_corrections = sa.Table(
    "learner_profile_corrections",
    metadata,
    sa.Column("correction_id", sa.String(128), primary_key=True),
    sa.Column("assessment_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("dimension", sa.String(48), nullable=True),
    sa.Column("evidence_ref", sa.String(180), nullable=True),
    sa.Column("correction_kind", sa.String(48), nullable=False),
    sa.Column("rationale", sa.Text(), nullable=False),
    sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "dimension IS NULL OR (dimension::text = ANY (ARRAY['reading_comprehension'::character "
        "varying, 'vocabulary'::character varying, 'grammar'::character varying, "
        "'written_expression'::character varying]::text[]))",
        name="ck_profile_correction_dimension",
    ),
    sa.ForeignKeyConstraint(
        ["assessment_id"],
        ["learner_level_assessments.assessment_id"],
        name="learner_profile_corrections_assessment_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "idempotency_key",
        name="learner_profile_corrections_idempotency_key_key",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_profile_corrections_learner_created", "learner_id", "created_at"),
)

next_task_placeholders = sa.Table(
    "next_task_placeholders",
    metadata,
    sa.Column("placeholder_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("planned_task_type", sa.String(32), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="next_task_placeholders_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
)

learning_tasks = sa.Table(
    "learning_tasks",
    metadata,
    sa.Column("task_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("learner_snapshot_id", sa.String(128), nullable=False),
    sa.Column("task_type", sa.String(32), nullable=False),
    sa.Column("state", sa.String(32), nullable=False),
    sa.Column("state_before_pause", sa.String(32), nullable=True),
    sa.Column("highest_hint_level", sa.SmallInteger(), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "highest_hint_level >= 0 AND highest_hint_level <= 4", name="ck_task_hint_level"
    ),
    sa.CheckConstraint("version >= 1", name="ck_task_version"),
    sa.ForeignKeyConstraint(
        ["learner_snapshot_id"],
        ["learner_profile_snapshots.learner_snapshot_id"],
        name="learning_tasks_learner_snapshot_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["workflow_run_id"],
        ["workflow_runs.workflow_run_id"],
        name="learning_tasks_workflow_run_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.Index("ix_learning_tasks_run", "workflow_run_id"),
)

task_material_assignments = sa.Table(
    "task_material_assignments",
    metadata,
    sa.Column("assignment_id", sa.String(128), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("ordinal", sa.Integer(), nullable=False),
    sa.Column("content_id", sa.String(128), nullable=False),
    sa.Column("content_version_id", sa.String(128), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("rights_status", sa.String(32), nullable=False),
    sa.Column("difficulty_status", sa.String(32), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("eligible_when_assigned", sa.Boolean(), nullable=False),
    sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="task_material_assignments_task_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "task_id",
        "ordinal",
        name="uq_task_material_ordinal",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
)

task_annotations = sa.Table(
    "task_annotations",
    metadata,
    sa.Column("annotation_id", sa.String(128), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("content_version_id", sa.String(128), nullable=False),
    sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("paragraph_id", sa.String(128), nullable=False),
    sa.Column("span_start", sa.Integer(), nullable=False),
    sa.Column("span_end", sa.Integer(), nullable=False),
    sa.Column("text_quote", sa.Text(), nullable=False),
    sa.Column("text_hash", sa.String(64), nullable=False),
    sa.Column("user_explanation", sa.Text(), nullable=False),
    sa.Column("analysis_snapshot", postgresql.JSONB(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("span_start >= 0 AND span_end > span_start", name="ck_annotation_span"),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="task_annotations_task_id_fkey",
        ondelete="RESTRICT",
    ),
)

task_grammar_challenges = sa.Table(
    "task_grammar_challenges",
    metadata,
    sa.Column("task_id", sa.String(128), primary_key=True),
    sa.Column("content_version_id", sa.String(128), nullable=False),
    sa.Column("challenge_id", sa.String(128), nullable=False),
    sa.Column("construction_id", sa.String(180), nullable=True),
    sa.Column("construction_version", sa.Integer(), nullable=True),
    sa.Column("tested_facet", sa.String(16), nullable=True),
    sa.Column("task_kind", sa.String(32), nullable=False),
    sa.Column("hint_revealed", sa.Boolean(), nullable=False),
    sa.Column("attempt_count", sa.Integer(), nullable=False),
    sa.Column("resolved", sa.Boolean(), nullable=False),
    sa.Column("resolution_kind", sa.String(32), nullable=True),
    sa.Column("last_submission_hash", sa.String(64), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(
        "resolution_kind IS NULL OR (resolution_kind::text = ANY "
        "(ARRAY['answer_revealed'::character varying, 'legacy_unverified'::character "
        "varying]::text[])) OR task_kind::text = 'correct_form'::text AND (resolution_kind::text "
        "= ANY (ARRAY['independent_correction'::character varying, "
        "'supported_correction'::character varying]::text[])) OR task_kind::text <> "
        "'correct_form'::text AND (resolution_kind::text = ANY "
        "(ARRAY['independent_response'::character varying, 'supported_response'::character "
        "varying]::text[]))",
        name="ck_task_grammar_challenges_task_resolution_compatible",
    ),
    sa.CheckConstraint(
        "resolution_kind IS NULL OR (resolution_kind::text = ANY "
        "(ARRAY['independent_correction'::character varying, 'supported_correction'::character "
        "varying, 'independent_response'::character varying, 'supported_response'::character "
        "varying, 'answer_revealed'::character varying, 'legacy_unverified'::character "
        "varying]::text[]))",
        name="ck_task_grammar_challenges_resolution_kind",
    ),
    sa.CheckConstraint(
        "task_kind::text = ANY (ARRAY['correct_form'::character varying, "
        "'identify_span'::character varying, 'relation_choice'::character varying, "
        "'reconstruct'::character varying]::text[])",
        name="ck_task_grammar_challenges_task_kind",
    ),
    sa.CheckConstraint(
        "tested_facet IS NULL OR (tested_facet::text = ANY (ARRAY['form'::character varying, "
        "'meaning'::character varying, 'use'::character varying]::text[]))",
        name="ck_task_grammar_challenges_tested_facet",
    ),
    sa.CheckConstraint(
        "tested_facet IS NULL OR task_kind::text = 'reconstruct'::text OR (task_kind::text = ANY "
        "(ARRAY['correct_form'::character varying, 'identify_span'::character varying]::text[])) "
        "AND tested_facet::text = 'form'::text OR task_kind::text = 'relation_choice'::text AND "
        "(tested_facet::text = ANY (ARRAY['meaning'::character varying, 'use'::character "
        "varying]::text[]))",
        name="ck_task_grammar_challenges_task_facet_compatible",
    ),
    sa.CheckConstraint("attempt_count >= 0", name="ck_task_grammar_challenges_attempt_count"),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="fk_task_grammar_challenges_task",
        ondelete="CASCADE",
    ),
)

material_assignment_invalidations = sa.Table(
    "material_assignment_invalidations",
    metadata,
    sa.Column("invalidation_id", sa.String(128), primary_key=True),
    sa.Column("assignment_id", sa.String(128), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["assignment_id"],
        ["task_material_assignments.assignment_id"],
        name="material_assignment_invalidations_assignment_id_fkey",
        ondelete="RESTRICT",
    ),
)

attempt_versions = sa.Table(
    "attempt_versions",
    metadata,
    sa.Column("attempt_version_id", sa.String(128), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("text", sa.Text(), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("independence", sa.String(32), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("version >= 1", name="ck_attempt_version"),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="attempt_versions_task_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "task_id",
        "version",
        name="uq_attempt_task_version",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
)

ai_interventions = sa.Table(
    "ai_interventions",
    metadata,
    sa.Column("intervention_id", sa.String(128), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("input_attempt_version_id", sa.String(128), nullable=False),
    sa.Column("hint_level", sa.SmallInteger(), nullable=False),
    sa.Column("intervention_type", sa.String(32), nullable=False),
    sa.Column("model_adapter", sa.String(64), nullable=False),
    sa.Column("prompt_version", sa.String(128), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("delivered_content", sa.Text(), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("result_status", sa.String(32), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("hint_level >= 1 AND hint_level <= 4", name="ck_intervention_hint_level"),
    sa.ForeignKeyConstraint(
        ["input_attempt_version_id"],
        ["attempt_versions.attempt_version_id"],
        name="ai_interventions_input_attempt_version_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="ai_interventions_task_id_fkey",
        ondelete="RESTRICT",
    ),
)

revision_events = sa.Table(
    "revision_events",
    metadata,
    sa.Column("revision_event_id", sa.String(128), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("from_attempt_version_id", sa.String(128), nullable=False),
    sa.Column("to_attempt_version_id", sa.String(128), nullable=False),
    sa.Column("intervention_id", sa.String(128), nullable=True),
    sa.Column("result_status", sa.String(32), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["from_attempt_version_id"],
        ["attempt_versions.attempt_version_id"],
        name="revision_events_from_attempt_version_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["intervention_id"],
        ["ai_interventions.intervention_id"],
        name="revision_events_intervention_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["task_id"],
        ["learning_tasks.task_id"],
        name="revision_events_task_id_fkey",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["to_attempt_version_id"],
        ["attempt_versions.attempt_version_id"],
        name="revision_events_to_attempt_version_id_fkey",
        ondelete="RESTRICT",
    ),
)

domain_events = sa.Table(
    "domain_events",
    metadata,
    sa.Column("event_id", sa.String(128), primary_key=True),
    sa.Column("event_type", sa.String(96), nullable=False),
    sa.Column("aggregate_id", sa.String(128), nullable=False),
    sa.Column("aggregate_version", sa.Integer(), nullable=False),
    sa.Column("payload", postgresql.JSONB(), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_domain_events_aggregate", "aggregate_id", "aggregate_version"),
)

learning_evidence = sa.Table(
    "learning_evidence",
    metadata,
    sa.Column("evidence_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("asset_id", sa.String(128), nullable=False),
    sa.Column("evidence_type", sa.String(48), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=True),
    sa.Column("task_id", sa.String(128), nullable=True),
    sa.Column("source_version", sa.Integer(), nullable=True),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("detail", postgresql.JSONB(), nullable=False),
    sa.CheckConstraint(
        "evidence_type::text = ANY (ARRAY['supported_comprehension'::character varying, "
        "'independent_comprehension'::character varying, 'supported_output'::character varying, "
        "'independent_output'::character varying, 'revision_success'::character varying, "
        "'delayed_transfer'::character varying, 'conflict'::character varying]::text[])",
        name="ck_learning_evidence_type",
    ),
    sa.UniqueConstraint(
        "asset_id",
        "workflow_run_id",
        "task_id",
        "evidence_type",
        name="uq_learning_evidence_source",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_learning_evidence_learner_asset_time", "learner_id", "asset_id", "observed_at"),
)

grammar_learning_evidence = sa.Table(
    "grammar_learning_evidence",
    metadata,
    sa.Column("evidence_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("construction_id", sa.String(180), nullable=False),
    sa.Column("construction_version", sa.Integer(), nullable=False),
    sa.Column("facet", sa.String(16), nullable=False),
    sa.Column("modality", sa.String(16), nullable=False),
    sa.Column("evidence_kind", sa.String(48), nullable=False),
    sa.Column("context_key", sa.String(256), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=True),
    sa.Column("task_id", sa.String(128), nullable=True),
    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("detail", postgresql.JSONB(), nullable=False),
    sa.CheckConstraint(
        "evidence_kind::text = ANY (ARRAY['exposure'::character varying, "
        "'attempt_failed'::character varying, 'supported_recognition'::character varying, "
        "'independent_recognition'::character varying, "
        "'production_attempt_unverified'::character varying, 'supported_production'::character "
        "varying, 'independent_production'::character varying, 'delayed_transfer'::character "
        "varying, 'conflict'::character varying]::text[])",
        name="ck_grammar_evidence_kind",
    ),
    sa.CheckConstraint(
        "facet::text = ANY (ARRAY['form'::character varying, 'meaning'::character varying, "
        "'use'::character varying]::text[])",
        name="ck_grammar_evidence_facet",
    ),
    sa.CheckConstraint(
        "modality::text = ANY (ARRAY['receptive'::character varying, 'productive'::character "
        "varying]::text[])",
        name="ck_grammar_evidence_modality",
    ),
    sa.CheckConstraint(
        "construction_version >= 1", name="ck_grammar_evidence_construction_version"
    ),
    sa.UniqueConstraint(
        "learner_id",
        "construction_id",
        "construction_version",
        "facet",
        "modality",
        "workflow_run_id",
        "task_id",
        "evidence_kind",
        name="uq_grammar_evidence_source",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index(
        "ix_grammar_evidence_learner_construction_time",
        "learner_id",
        "construction_id",
        "observed_at",
    ),
)

learner_grammar_states = sa.Table(
    "learner_grammar_states",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("construction_id", sa.String(180), primary_key=True),
    sa.Column("construction_version", sa.Integer(), primary_key=True),
    sa.Column("facet", sa.String(16), primary_key=True),
    sa.Column("modality", sa.String(16), primary_key=True),
    sa.Column("status", sa.String(48), nullable=False),
    sa.Column("evidence_count", sa.Integer(), nullable=False),
    sa.Column("independent_context_count", sa.Integer(), nullable=False),
    sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("next_review_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("construction_version >= 1", name="ck_grammar_state_construction_version"),
    sa.CheckConstraint("evidence_count >= 1", name="ck_grammar_state_evidence_count"),
    sa.CheckConstraint(
        "independent_context_count >= 0", name="ck_grammar_state_independent_context_count"
    ),
    sa.Index("ix_learner_grammar_state_review_due", "learner_id", "next_review_at"),
)

learner_vocabulary_states = sa.Table(
    "learner_vocabulary_states",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("dictionary_version", sa.String(64), primary_key=True),
    sa.Column("word_sequence", sa.Integer(), primary_key=True),
    sa.Column("headword", sa.String(80), nullable=False),
    sa.Column("learning_count", sa.Integer(), nullable=False),
    sa.Column("first_learned_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("last_learned_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("learning_count >= 1", name="ck_vocabulary_state_learning_count"),
    sa.CheckConstraint(
        "word_sequence >= 1 AND word_sequence <= 5530", name="ck_vocabulary_state_word_sequence"
    ),
    sa.Index("ix_learner_vocabulary_state_recent", "learner_id", "last_learned_at"),
)

__all__ = [
    "ai_interventions",
    "attempt_versions",
    "difficulty_feedback_events",
    "domain_events",
    "grammar_learning_evidence",
    "learner_grammar_states",
    "learner_level_assessment_reviews",
    "learner_level_assessments",
    "learner_profile_corrections",
    "learner_profile_snapshots",
    "learner_vocabulary_states",
    "learning_evidence",
    "learning_tasks",
    "material_assignment_invalidations",
    "material_feedback_events",
    "material_match_decisions",
    "next_task_placeholders",
    "revision_events",
    "run_task_completion_events",
    "run_task_refs",
    "task_annotations",
    "task_grammar_challenges",
    "task_material_assignments",
    "workflow_runs",
]
