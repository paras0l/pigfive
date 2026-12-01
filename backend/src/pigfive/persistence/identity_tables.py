"""Identity, account, session, preference, and usage tables."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

learners = sa.Table(
    "learners",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("nickname", sa.String(100), nullable=False),
    sa.Column("email", sa.String(255), nullable=False),
    sa.Column("invite_code", sa.String(32), nullable=False, unique=True),
    sa.Column("invited_by_learner_id", sa.String(128), nullable=True),
    sa.Column(
        "account_type",
        sa.String(32),
        nullable=False,
        server_default=sa.text("'registered'"),
    ),
    sa.Column("token_limit_override", sa.Integer(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "account_type::text = ANY (ARRAY['registered'::character varying, "
        "'experience'::character varying, 'guest'::character varying]::text[])",
        name="ck_learners_account_type",
    ),
    sa.CheckConstraint("token_limit_override > 0", name="ck_learners_token_limit_override"),
    sa.ForeignKeyConstraint(
        ["invited_by_learner_id"],
        ["learners.learner_id"],
        name="fk_learners_invited_by",
        ondelete="SET NULL",
    ),
    sa.UniqueConstraint(
        "invite_code",
        name="uq_learners_invite_code",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_learners_email", "email"),
    sa.Index("ix_learners_invited_by_learner_id", "invited_by_learner_id"),
)

learner_model_usage_events = sa.Table(
    "learner_model_usage_events",
    metadata,
    sa.Column("event_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("workflow_run_id", sa.String(128), nullable=True),
    sa.Column("invocation_key", sa.String(128), nullable=True),
    sa.Column("provider", sa.String(64), nullable=False),
    sa.Column("requested_model", sa.String(160), nullable=False),
    sa.Column("model", sa.String(160), nullable=False),
    sa.Column("operation", sa.String(160), nullable=False),
    sa.Column("input_tokens", sa.BigInteger(), nullable=False),
    sa.Column("output_tokens", sa.BigInteger(), nullable=False),
    sa.Column("total_tokens", sa.BigInteger(), nullable=False),
    sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False),
    sa.Column("usd_to_cny_rate", sa.Numeric(10, 6), nullable=False),
    sa.Column("cost_cny", sa.Numeric(12, 6), nullable=False),
    sa.Column("counting_method", sa.String(32), nullable=False),
    sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint(
        "cost_cny >= 0::numeric", name="ck_learner_model_usage_non_negative_cny_cost"
    ),
    sa.CheckConstraint("cost_usd >= 0::numeric", name="ck_learner_model_usage_non_negative_cost"),
    sa.CheckConstraint(
        "input_tokens >= 0 AND output_tokens >= 0 AND total_tokens >= 0",
        name="ck_learner_model_usage_non_negative_tokens",
    ),
    sa.CheckConstraint(
        "usd_to_cny_rate > 0::numeric", name="ck_learner_model_usage_positive_exchange_rate"
    ),
    sa.Index("ix_learner_model_usage_learner_occurred", "learner_id", "occurred_at"),
    sa.Index(
        "ix_learner_model_usage_workflow_occurred",
        "workflow_run_id",
        "occurred_at",
        postgresql_where=sa.text("(workflow_run_id IS NOT NULL)"),
    ),
    sa.Index(
        "uq_learner_model_usage_invocation",
        "invocation_key",
        unique=True,
        postgresql_where=sa.text("(invocation_key IS NOT NULL)"),
    ),
)

learner_usage_resets = sa.Table(
    "learner_usage_resets",
    metadata,
    sa.Column("reset_id", sa.String(128), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("reset_by_role", sa.String(64), nullable=False),
    sa.Column("reset_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_learner_usage_resets_learner_reset_at", "learner_id", "reset_at"),
)

experience_codes = sa.Table(
    "experience_codes",
    metadata,
    sa.Column("code_id", sa.String(128), primary_key=True),
    sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
    sa.Column("code_hint", sa.String(24), nullable=False),
    sa.Column("label", sa.String(100), nullable=False),
    sa.Column("max_uses", sa.Integer(), nullable=False),
    sa.Column("used_count", sa.Integer(), nullable=False),
    sa.Column("created_by_role", sa.String(64), nullable=False),
    sa.Column("revoked_by_role", sa.String(64), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("max_uses > 0", name="ck_experience_codes_max_uses_positive"),
    sa.CheckConstraint(
        "used_count >= 0 AND used_count <= max_uses", name="ck_experience_codes_used_count_valid"
    ),
    sa.UniqueConstraint(
        "code_hash",
        name="uq_experience_codes_code_hash",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_experience_codes_created_at", "created_at"),
)

experience_code_redemptions = sa.Table(
    "experience_code_redemptions",
    metadata,
    sa.Column("redemption_id", sa.String(128), primary_key=True),
    sa.Column("code_id", sa.String(128), nullable=False),
    sa.Column("learner_id", sa.String(128), nullable=False, unique=True),
    sa.Column("username", sa.String(100), nullable=False),
    sa.Column("username_key", sa.String(100), nullable=False),
    sa.Column("login_count", sa.Integer(), nullable=False),
    sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(
        ["code_id"],
        ["experience_codes.code_id"],
        name="fk_experience_redemptions_code",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["learner_id"],
        ["learners.learner_id"],
        name="fk_experience_redemptions_learner",
        ondelete="CASCADE",
    ),
    sa.UniqueConstraint(
        "code_id",
        "username_key",
        name="uq_experience_redemptions_code_username",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.UniqueConstraint(
        "learner_id",
        name="uq_experience_redemptions_learner",
        postgresql_include=[],
        postgresql_nulls_not_distinct=False,
    ),
    sa.Index("ix_experience_redemptions_code_last_login", "code_id", "last_login_at"),
)

email_verification_challenges = sa.Table(
    "email_verification_challenges",
    metadata,
    sa.Column("challenge_id", sa.String(128), primary_key=True),
    sa.Column("email", sa.String(255), nullable=False),
    sa.Column("code_hash", sa.String(64), nullable=False),
    sa.Column("code_salt", sa.String(32), nullable=False),
    sa.Column("attempt_count", sa.SmallInteger(), nullable=False),
    sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    sa.Index("ix_email_verification_email_sent", "email", "sent_at"),
)

learner_email_passwords = sa.Table(
    "learner_email_passwords",
    metadata,
    sa.Column("email", sa.String(255), primary_key=True),
    sa.Column("password_hash", sa.Text(), nullable=False),
    sa.Column("failed_attempts", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
    sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
)

learner_sessions = sa.Table(
    "learner_sessions",
    metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(
        ["learner_id"],
        ["learners.learner_id"],
        name="fk_learner_sessions_learner",
        ondelete="CASCADE",
    ),
    sa.Index("ix_learner_sessions_expires_at", "expires_at"),
)

learner_preferences = sa.Table(
    "learner_preferences",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("preferences", postgresql.JSONB(), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("version > 0", name="ck_learner_preferences_version_positive"),
)

__all__ = [
    "email_verification_challenges",
    "experience_code_redemptions",
    "experience_codes",
    "learner_email_passwords",
    "learner_model_usage_events",
    "learner_preferences",
    "learner_sessions",
    "learner_usage_resets",
    "learners",
]
