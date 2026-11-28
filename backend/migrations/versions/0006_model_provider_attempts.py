"""Record provider attempts independently of the learner quota ledger."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_provider_attempts",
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
    )
    op.create_index(
        "ix_model_provider_attempts_workflow_time",
        "model_provider_attempts",
        ["workflow_run_id", "occurred_at"],
    )
    op.create_index("ix_model_provider_attempts_time", "model_provider_attempts", ["occurred_at"])


def downgrade() -> None:
    op.drop_table("model_provider_attempts")
