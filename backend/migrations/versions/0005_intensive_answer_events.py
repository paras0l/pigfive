"""Record one terminal outcome per intensive reading answer attempt."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intensive_answer_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("answer_kind", sa.String(16), nullable=False),
        sa.Column("skill_id", sa.String(160)),
        sa.Column("failure_reason", sa.String(96)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "answer_kind IN ('initial', 'follow_up')", name="ck_intensive_answer_kind"
        ),
    )


def downgrade() -> None:
    op.drop_table("intensive_answer_events")
