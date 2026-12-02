"""Persist the learner assessment pilot, evidence, projections, and observations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assessment_pilots",
        sa.Column("pilot_id", sa.String(64), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "assessment_quizzes",
        sa.Column("quiz_id", sa.String(64), primary_key=True),
        sa.Column(
            "learner_id",
            sa.String(128),
            sa.ForeignKey("learners.learner_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("items", JSONB(), nullable=False),
        sa.Column("answers", JSONB()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_assessment_quiz_learner", "assessment_quizzes", ["learner_id", "started_at"]
    )
    op.create_table(
        "assessment_knowledge_evidence",
        sa.Column("evidence_id", sa.String(64), primary_key=True),
        sa.Column(
            "learner_id",
            sa.String(128),
            sa.ForeignKey("learners.learner_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("point_id", sa.String(128), nullable=False),
        sa.Column("scene", sa.String(16), nullable=False),
        sa.Column("item_id", sa.String(128), nullable=False),
        sa.Column("context_id", sa.String(128), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("run_id", sa.String(128)),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("difficulty", sa.String(24), nullable=False),
        sa.Column("error_key", sa.String(64)),
        sa.Column("detail", JSONB(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_assessment_evidence_point",
        "assessment_knowledge_evidence",
        ["learner_id", "point_id", "scene", "observed_at"],
    )
    op.create_index("ix_assessment_evidence_run", "assessment_knowledge_evidence", ["run_id"])
    op.create_index("ix_assessment_evidence_item", "assessment_knowledge_evidence", ["item_id"])
    op.create_index(
        "ix_assessment_evidence_created", "assessment_knowledge_evidence", ["created_at"]
    )
    op.create_table(
        "assessment_knowledge_states",
        sa.Column(
            "learner_id",
            sa.String(128),
            sa.ForeignKey("learners.learner_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("point_id", sa.String(128), primary_key=True),
        sa.Column("scene", sa.String(16), primary_key=True),
        sa.Column("projection", JSONB(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("due_published_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_assessment_state_due",
        "assessment_knowledge_states",
        ["due_at"],
        postgresql_where=sa.text("due_published_at IS NULL"),
    )
    op.create_table(
        "assessment_excluded_items",
        sa.Column("item_id", sa.String(128), primary_key=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "assessment_pilot_observations",
        sa.Column("observation_id", sa.String(64), primary_key=True),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_through", sa.Date(), nullable=False),
        sa.Column("numerator", sa.Float()),
        sa.Column("denominator", sa.Integer()),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_assessment_observation_created", "assessment_pilot_observations", ["created_at"]
    )


def downgrade() -> None:
    op.drop_table("assessment_pilot_observations")
    op.drop_table("assessment_excluded_items")
    op.drop_table("assessment_knowledge_states")
    op.drop_table("assessment_knowledge_evidence")
    op.drop_table("assessment_quizzes")
    op.drop_table("assessment_pilots")
