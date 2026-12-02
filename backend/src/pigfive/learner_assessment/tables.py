import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from pigfive.persistence.metadata import metadata

pilot = sa.Table(
    "assessment_pilots",
    metadata,
    sa.Column("pilot_id", sa.String(64), primary_key=True),
    sa.Column("enabled", sa.Boolean(), nullable=False),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)

quiz = sa.Table(
    "assessment_quizzes",
    metadata,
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
    sa.Index("ix_assessment_quiz_learner", "learner_id", "started_at"),
)

evidence = sa.Table(
    "assessment_knowledge_evidence",
    metadata,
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
    sa.Index("ix_assessment_evidence_point", "learner_id", "point_id", "scene", "observed_at"),
    sa.Index("ix_assessment_evidence_run", "run_id"),
    sa.Index("ix_assessment_evidence_item", "item_id"),
    sa.Index("ix_assessment_evidence_created", "created_at"),
)

state = sa.Table(
    "assessment_knowledge_states",
    metadata,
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
    sa.Index(
        "ix_assessment_state_due", "due_at", postgresql_where=sa.text("due_published_at IS NULL")
    ),
)

excluded_item = sa.Table(
    "assessment_excluded_items",
    metadata,
    sa.Column("item_id", sa.String(128), primary_key=True),
    sa.Column("reason", sa.Text(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)

observation = sa.Table(
    "assessment_pilot_observations",
    metadata,
    sa.Column("observation_id", sa.String(64), primary_key=True),
    sa.Column("metric", sa.String(40), nullable=False),
    sa.Column("kind", sa.String(16), nullable=False),
    sa.Column("period_from", sa.Date(), nullable=False),
    sa.Column("period_through", sa.Date(), nullable=False),
    sa.Column("numerator", sa.Float()),
    sa.Column("denominator", sa.Integer()),
    sa.Column("note", sa.Text(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_assessment_observation_created", "created_at"),
)
