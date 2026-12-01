"""Agent governance, audit, invocation, and evolution tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

model_invocations = sa.Table(
    "model_invocations",
    metadata,
    sa.Column("invocation_id", sa.String(128), primary_key=True),
    sa.Column("invocation_key", sa.String(128), nullable=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("input_attempt_version_id", sa.String(128), nullable=False),
    sa.Column("purpose", sa.String(64), nullable=False),
    sa.Column("adapter", sa.String(64), nullable=False),
    sa.Column("prompt_version", sa.String(128), nullable=False),
    sa.Column("outcome", sa.String(64), nullable=False),
    sa.Column("is_remote", sa.Boolean(), nullable=False),
    sa.Column("estimated_cost_usd", sa.Numeric(8, 4), nullable=False),
    sa.Column("actual_cost_usd", sa.Numeric(8, 4), nullable=False),
    sa.Column("latency_ms", sa.Integer(), nullable=False),
    sa.Column("output_hash", sa.String(64), nullable=False),
    sa.Column("focus", sa.String(32), nullable=True),
    sa.Column("evidence_start", sa.Integer(), nullable=True),
    sa.Column("evidence_end", sa.Integer(), nullable=True),
    sa.Column("evidence_hash", sa.String(64), nullable=True),
    sa.Column("rejection_code", sa.String(64), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_model_invocations_invocation_key", "invocation_key"),
    sa.Index("ix_model_invocations_task_created", "task_id", "created_at"),
)

model_provider_attempts = sa.Table(
    "model_provider_attempts",
    metadata,
    sa.Column("attempt_id", sa.Uuid(), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("invocation_key", sa.String(128)),
    sa.Column("provider", sa.String(64), nullable=False),
    sa.Column("requested_model", sa.String(160), nullable=False),
    sa.Column("reported_model", sa.String(160)),
    sa.Column("operation", sa.String(160), nullable=False),
    sa.Column("attempt_number", sa.Integer(), nullable=False),
    sa.Column("outcome", sa.String(24), nullable=False),
    sa.Column("wall_ms", sa.BigInteger(), nullable=False),
    sa.Column("usage", postgresql.JSONB(), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_model_provider_attempts_workflow_time", "workflow_run_id", "occurred_at"),
    sa.Index("ix_model_provider_attempts_time", "occurred_at"),
)

intensive_answer_events = sa.Table(
    "intensive_answer_events",
    metadata,
    sa.Column("event_id", sa.Uuid(), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("answer_kind", sa.String(16), nullable=False),
    sa.Column("skill_id", sa.String(160)),
    sa.Column("failure_reason", sa.String(96)),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("answer_kind IN ('initial', 'follow_up')", name="ck_intensive_answer_kind"),
)

intensive_detail_usage = sa.Table(
    "intensive_detail_usage",
    metadata,
    sa.Column("analysis_id", sa.String(128), primary_key=True),
    sa.Column("detail_kind", sa.String(24), primary_key=True),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("task_version", sa.Integer(), nullable=False),
    sa.Column("span_digest", sa.String(64), nullable=False),
    sa.Column("parent_invocation_key", sa.String(64), nullable=False),
    sa.Column("delivery_mode", sa.String(16), nullable=False),
    sa.Column("offered_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("first_opened_at", sa.DateTime(timezone=True)),
    sa.CheckConstraint(
        "detail_kind IN ('knowledge_cards', 'grammar_points')", name="ck_intensive_detail_kind"
    ),
    sa.CheckConstraint(
        "delivery_mode IN ('eager', 'deferred')", name="ck_intensive_detail_mode"
    ),
)

model_invocation_ledger = sa.Table(
    "model_invocation_ledger",
    metadata,
    sa.Column("invocation_key", sa.String(64), primary_key=True),
    sa.Column("tool_name", sa.String(128), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("response_payload", postgresql.JSONB(), nullable=True),
    sa.Column("output_hash", sa.String(64), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "status::text = ANY (ARRAY['pending'::character varying, 'completed'::character "
        "varying]::text[])",
        name="ck_model_invocation_ledger_status",
    ),
    sa.Index("ix_model_invocation_ledger_task_created", "task_id", "created_at"),
)

tool_usage_ledger = sa.Table(
    "tool_usage_ledger",
    metadata,
    sa.Column("invocation_key", sa.String(128), primary_key=True),
    sa.Column("tool_name", sa.String(160), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("task_id", sa.String(128), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_tool_usage_ledger_run_tool", "workflow_run_id", "tool_name"),
)

audit_events = sa.Table(
    "audit_events",
    metadata,
    sa.Column("audit_event_id", sa.String(128), primary_key=True),
    sa.Column("workflow_run_id", sa.String(128), nullable=False),
    sa.Column("invocation_key", sa.String(128), nullable=True),
    sa.Column("actor_type", sa.String(32), nullable=False),
    sa.Column("action", sa.String(64), nullable=False),
    sa.Column("reason_code", sa.String(64), nullable=False),
    sa.Column("target_version", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_audit_events_invocation_key", "invocation_key"),
)

control_audit_events = sa.Table(
    "control_audit_events",
    metadata,
    sa.Column("audit_event_id", sa.String(128), primary_key=True),
    sa.Column("actor", sa.String(64), nullable=False),
    sa.Column("action", sa.String(64), nullable=False),
    sa.Column("target_id", sa.String(160), nullable=False),
    sa.Column("affected_count", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("affected_count >= 0", name="ck_control_audit_events_affected_count"),
    sa.Index("ix_control_audit_events_created", "created_at", "audit_event_id"),
)

idempotency_records = sa.Table(
    "idempotency_records",
    metadata,
    sa.Column("idempotency_key", sa.String(128), primary_key=True),
    sa.Column("command_name", sa.String(96), nullable=False),
    sa.Column("request_hash", sa.String(64), nullable=False),
    sa.Column("response_reference", sa.String(160), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

control_model_configs = sa.Table(
    "control_model_configs",
    metadata,
    sa.Column("project_key", sa.String(64), primary_key=True),
    sa.Column("provider", sa.String(32), nullable=False),
    sa.Column("model", sa.String(160)),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.CheckConstraint(
        "provider IN ('environment', 'deterministic_fixture', 'ollama', 'deepseek', 'longcat')",
        name="ck_control_model_config_provider",
    ),
    sa.CheckConstraint("version >= 1", name="ck_control_model_config_version"),
)

control_tool_policies = sa.Table(
    "control_tool_policies",
    metadata,
    sa.Column("project_key", sa.String(64), primary_key=True),
    sa.Column("tool_name", sa.String(160), primary_key=True),
    sa.Column("enabled", sa.Boolean(), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("updated_by_role", sa.String(64), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("version >= 1", name="ck_control_tool_policy_version"),
)

control_prompts = sa.Table(
    "control_prompts",
    metadata,
    sa.Column("project_key", sa.String(64), primary_key=True),
    sa.Column("prompt_id", sa.String(160), primary_key=True),
    sa.Column("prompt_version", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(80), nullable=False),
    sa.Column("purpose", sa.String(500), nullable=False),
    sa.Column("template_text", sa.Text(), nullable=False),
    sa.Column("variables", postgresql.JSONB(), nullable=False),
    sa.Column("model_policy", postgresql.JSONB(), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("created_by_role", sa.String(64), nullable=False),
    sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "status::text = ANY (ARRAY['draft'::character varying, 'active'::character varying, "
        "'archived'::character varying]::text[])",
        name="ck_control_prompt_status",
    ),
    sa.CheckConstraint("version >= 1", name="ck_control_prompt_version"),
    sa.Index(
        "uq_control_prompt_active",
        "project_key",
        "prompt_id",
        unique=True,
        postgresql_where=sa.text("((status)::text = 'active'::text)"),
    ),
)

__all__ = [
    "audit_events",
    "control_audit_events",
    "control_model_configs",
    "control_prompts",
    "control_tool_policies",
    "idempotency_records",
    "intensive_answer_events",
    "intensive_detail_usage",
    "model_invocation_ledger",
    "model_invocations",
    "model_provider_attempts",
    "tool_usage_ledger",
]
