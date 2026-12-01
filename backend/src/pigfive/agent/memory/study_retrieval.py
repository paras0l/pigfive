"""Shared SQL evidence lookup for eligible heads and immutable request-time selections."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import READABLE_ANALYZER_VERSIONS
from pigfive.integrations.obsidian.library_folders import library_asset_kind_sql
from pigfive.integrations.obsidian.study_excerpts import study_excerpt
from pigfive.persistence import tables
from pigfive.reading.vocabulary_import import VOCABULARY_IMPORT_SOURCE


async def evidence_rows(
    connection: AsyncConnection,
    learner_id: str,
    *,
    kinds: frozenset[str] = frozenset(),
    pinned_ids: Sequence[str] | None = None,
    search_terms: Sequence[str] = (),
    eligible_assets: frozenset[str] | None = None,
    include_notes: bool = True,
) -> Sequence[sa.RowMapping]:
    versions, supports = tables.memory_assertion_versions, tables.memory_assertion_supports
    index, passages = tables.assertion_search_index, tables.note_study_passages
    revisions, streams = tables.memory_source_revisions, tables.memory_source_streams
    grants, assets = tables.source_purpose_grants, tables.learning_asset_index
    ctx = tables.obsidian_learning_context
    connections = tables.obsidian_sync_connections
    accepted = (
        sa.select(
            versions.c.assertion_version_id.label("memory_id"),
            versions.c.assertion_id,
            versions.c.knowledge_kind.label("kind"),
            versions.c.canonical_key.label("topic_key"),
            versions.c.title,
            versions.c.claim,
            supports.c.source_revision_id,
            sa.literal(None, type_=sa.String()).label("passage_asset_id"),
            sa.literal("reviewed").label("evidence_kind"),
            sa.literal(None, type_=sa.String()).label("passage_heading"),
        )
        .select_from(
            versions.join(
                supports,
                sa.and_(
                    supports.c.assertion_version_id == versions.c.assertion_version_id,
                    supports.c.stance == "SUPPORT",
                    supports.c.learner_id == learner_id,
                ),
            )
        )
        .where(versions.c.learner_id == learner_id)
    )
    imported_vocabulary = streams.c.provider == VOCABULARY_IMPORT_SOURCE
    passage = (
        sa.select(
            passages.c.passage_id,
            passages.c.passage_id,
            sa.null(),
            sa.case((imported_vocabulary, passages.c.quote), else_=passages.c.topic_key),
            sa.case((imported_vocabulary, passages.c.quote)),
            passages.c.quote,
            passages.c.source_revision_id,
            passages.c.asset_id,
            sa.case((imported_vocabulary, VOCABULARY_IMPORT_SOURCE), else_="learner_note"),
            passages.c.heading,
        )
        .select_from(
            passages.join(
                revisions, revisions.c.source_revision_id == passages.c.source_revision_id
            ).join(streams, streams.c.source_stream_id == revisions.c.source_stream_id)
        )
        .where(passages.c.learner_id == learner_id)
    )
    if not include_notes:
        passage = passage.where(sa.false())
    if pinned_ids is None:
        assertions = tables.memory_assertions
        accepted = (
            accepted.add_columns(index.c.search_tokens)
            .join(
                assertions,
                sa.and_(
                    assertions.c.current_accepted_version_id == versions.c.assertion_version_id,
                    assertions.c.learner_id == learner_id,
                ),
            )
            .join(index, index.c.assertion_version_id == versions.c.assertion_version_id)
            .where(
                versions.c.lifecycle == "ACCEPTED",
                index.c.analyzer_version.in_(READABLE_ANALYZER_VERSIONS),
            )
        )
        passage = passage.add_columns(passages.c.search_tokens)
        if search_terms:
            # Tokens come from the bilingual analyzer, never from raw tsquery syntax.
            escaped = [word.replace("'", "''") for word in search_terms]
            query = sa.func.to_tsquery("simple", " | ".join(f"'{word}'" for word in escaped))
            accepted = accepted.where(index.c.search_vector.bool_op("@@")(query))
            passage = passage.where(passages.c.search_vector.bool_op("@@")(query))
    else:
        accepted = accepted.add_columns(sa.null().label("search_tokens")).where(
            versions.c.assertion_version_id.in_(pinned_ids),
            versions.c.lifecycle.in_(("ACCEPTED", "SUPERSEDED")),
        )
        passage = passage.add_columns(sa.null()).where(passages.c.passage_id.in_(pinned_ids))
    evidence = accepted.union_all(passage).subquery()
    note_kind = sa.case(
        (
            streams.c.provider == "obsidian_plugin",
            library_asset_kind_sql(revisions.c.source_key, revisions.c.asset_kind),
        ),
        else_=revisions.c.asset_kind,
    )
    kind = sa.func.coalesce(evidence.c.kind, note_kind)
    asset_id = sa.func.coalesce(
        evidence.c.passage_asset_id,
        revisions.c.study_asset_id,
        ctx.c.asset_id,
        sa.case((streams.c.provider == "learning_asset_capture", streams.c.stable_document_id)),
        evidence.c.assertion_id,
    )
    sql = (
        sa.select(
            evidence,
            kind.label("knowledge_kind"),
            sa.func.coalesce(evidence.c.title, revisions.c.title).label("display_title"),
            revisions.c.source_key,
            revisions.c.observed_at,
            streams.c.source_stream_id,
            grants.c.version.label("grant_version"),
            asset_id.label("asset_id"),
            assets.c.evidence_status,
            assets.c.evidence_count,
            assets.c.next_review_at,
        )
        .select_from(
            evidence.join(
                revisions, evidence.c.source_revision_id == revisions.c.source_revision_id
            )
            .join(streams, streams.c.source_stream_id == revisions.c.source_stream_id)
            .join(grants, grants.c.source_stream_id == streams.c.source_stream_id)
            .outerjoin(connections, connections.c.connection_id == streams.c.connection_id)
            .outerjoin(
                ctx,
                sa.and_(
                    ctx.c.learner_id == learner_id,
                    ctx.c.connection_id == streams.c.connection_id,
                    ctx.c.source_key == revisions.c.source_key,
                    ctx.c.content_hash == revisions.c.content_hash,
                ),
            )
            .outerjoin(
                assets, sa.and_(assets.c.learner_id == learner_id, assets.c.asset_id == asset_id)
            )
        )
        .where(
            revisions.c.learner_id == learner_id,
            revisions.c.revision_status == "OBSERVED",
            streams.c.learner_id == learner_id,
            streams.c.tombstoned_at.is_(None),
            streams.c.in_scope,
            grants.c.learner_id == learner_id,
            grants.c.purpose == "recall_to_agent",
            grants.c.active,
            connections.c.revoked_at.is_(None),
            sa.or_(~imported_vocabulary, assets.c.asset_id.is_not(None)),
        )
    )
    if pinned_ids is None:
        sql = sql.where(streams.c.retrievable_head_revision_id == revisions.c.source_revision_id)
    if eligible_assets is not None:
        sql = sql.where(asset_id.in_(eligible_assets))
    if kinds:
        by_kind = {
            "vocabulary": ("word_sense", "collocation"),
            "writing_expression": ("expression_skill",),
        }
        expanded = set(kinds).union(*(by_kind.get(k, ()) for k in kinds))
        sql = sql.where(kind.in_(expanded))
    rows = (await connection.execute(sql)).mappings().all()
    if pinned_ids is not None:
        return rows
    return [
        row
        for row in rows
        if row["evidence_kind"] != "learner_note"
        or study_excerpt(row["claim"], row["passage_heading"]) is not None
    ]
