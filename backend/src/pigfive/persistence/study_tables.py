"""Learner-authored study cues and rebuildable topic pages."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from pigfive.persistence.metadata import metadata

note_study_passages = sa.Table(
    "note_study_passages",
    metadata,
    sa.Column("passage_id", sa.String(128), primary_key=True),
    sa.Column(
        "source_revision_id",
        sa.String(128),
        sa.ForeignKey("memory_source_revisions.source_revision_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("learner_id", sa.String(128), nullable=False),
    sa.Column("asset_id", sa.String(128), nullable=False),
    sa.Column("topic_key", sa.String(160), nullable=False),
    sa.Column("topic_title", sa.String(240), nullable=False),
    sa.Column("quote", sa.Text(), nullable=False),
    sa.Column("start_offset", sa.Integer(), nullable=False),
    sa.Column("heading", sa.Text(), nullable=False),
    sa.Column("search_tokens", postgresql.JSONB(), nullable=False),
    sa.Column("search_vector", postgresql.TSVECTOR(), nullable=False),
    sa.Index("ix_note_passages_revision", "source_revision_id"),
    sa.Index("ix_note_passages_topic", "learner_id", "topic_key"),
    sa.Index("ix_note_passages_search", "search_vector", postgresql_using="gin"),
)

note_study_topics = sa.Table(
    "note_study_topics",
    metadata,
    sa.Column("learner_id", sa.String(128), primary_key=True),
    sa.Column("topic_key", sa.String(160), primary_key=True),
    sa.Column("input_hash", sa.String(64)),
    sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="[]"),
    sa.Column("summary_kind", sa.String(30), nullable=False, server_default="extractive"),
    sa.Column("updated_at", sa.DateTime(timezone=True)),
    sa.Column("next_build_at", sa.DateTime(timezone=True)),
    sa.Column("lease_id", sa.String(64)),
    sa.Index("ix_note_topics_build", "next_build_at"),
)

__all__ = ["note_study_passages", "note_study_topics"]
