"""Separate observed and published note revisions and retain original selection evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "obsidian_sync_connections",
        sa.Column("scope_version", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "memory_source_streams",
        sa.Column("in_scope", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("memory_source_revisions", sa.Column("study_body", sa.Text()))
    op.add_column("memory_source_revisions", sa.Column("study_asset_id", sa.String(128)))
    op.add_column(
        "memory_source_revisions", sa.Column("study_indexed_at", sa.DateTime(timezone=True))
    )
    op.add_column("memory_retrieval_items", sa.Column("source_revision_id", sa.String(128)))
    op.add_column("memory_retrieval_items", sa.Column("grant_version", sa.BigInteger()))
    op.add_column("memory_retrieval_items", sa.Column("asset_id", sa.String(128)))
    op.create_table(
        "note_study_passages",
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
    )
    op.create_index("ix_note_passages_revision", "note_study_passages", ["source_revision_id"])
    op.create_index("ix_note_passages_topic", "note_study_passages", ["learner_id", "topic_key"])
    op.create_index(
        "ix_note_passages_search", "note_study_passages", ["search_vector"], postgresql_using="gin"
    )
    op.create_table(
        "note_study_topics",
        sa.Column("learner_id", sa.String(128), primary_key=True),
        sa.Column("topic_key", sa.String(160), primary_key=True),
        sa.Column("input_hash", sa.String(64)),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("summary_kind", sa.String(30), nullable=False, server_default="extractive"),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("next_build_at", sa.DateTime(timezone=True)),
        sa.Column("lease_id", sa.String(64)),
    )
    op.create_index("ix_note_topics_build", "note_study_topics", ["next_build_at"])


def downgrade() -> None:
    op.drop_table("note_study_topics")
    op.drop_table("note_study_passages")
    for column in ("source_revision_id", "grant_version", "asset_id"):
        op.drop_column("memory_retrieval_items", column)
    for column in ("study_body", "study_asset_id", "study_indexed_at"):
        op.drop_column("memory_source_revisions", column)
    op.drop_column("memory_source_streams", "in_scope")
    op.drop_column("obsidian_sync_connections", "scope_version")
