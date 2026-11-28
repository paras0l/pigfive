"""Track availability and first open of optional intensive reading details."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intensive_detail_usage",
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


def downgrade() -> None:
    op.drop_table("intensive_detail_usage")
