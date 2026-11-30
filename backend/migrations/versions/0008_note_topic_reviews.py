"""Store learner recall schedules for individual note contexts."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "note_topic_reviews",
        sa.Column("learner_id", sa.String(128), primary_key=True),
        sa.Column("card_id", sa.String(64), primary_key=True),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("success_streak", sa.Integer(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_rating", sa.String(16), nullable=False),
        sa.Column("last_request_id", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["learner_id"], ["learners.learner_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "last_rating IN ('again', 'remembered')", name="ck_note_topic_review_rating"
        ),
    )


def downgrade() -> None:
    op.drop_table("note_topic_reviews")
