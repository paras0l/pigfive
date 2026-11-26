"""Eligibility-first factual memory retrieval with auditable stage separation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import (
    ANALYZER_VERSION,
    analyze_memory_text,
    lexical_overlap,
)
from pigfive.integrations.obsidian.source_revision_service import security_generation
from pigfive.persistence import tables


@dataclass(frozen=True, slots=True)
class RetrievalCandidate:
    assertion_version_id: str
    assertion_id: str
    asset_id: str
    source_stream_id: str
    source_revision_id: str
    grant_version: int
    kind: str
    title: str
    claim: str
    source_key: str
    updated_at: datetime
    relevance: float
    reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MemoryPacket:
    retrieval_run_id: UUID
    learner_id: str
    security_generation: int
    candidates: tuple[RetrievalCandidate, ...]


async def retrieve_factual_memories(
    connection: AsyncConnection,
    *,
    learner_id: str,
    invocation_key: str,
    query_text: str,
    kinds: frozenset[str],
    recently_used_ids: frozenset[str],
    limit: int,
    eligible_asset_ids: frozenset[str] | None = None,
) -> MemoryPacket:
    """Run Eligibility → Relevance → Scheduling → Selection on the full eligible corpus."""
    generation = await security_generation(connection, learner_id)
    eligible = await _eligible_rows(connection, learner_id=learner_id, kinds=kinds)
    analyzed_query = analyze_memory_text(query_text)
    relevance_candidates: list[RetrievalCandidate] = []
    due_intent = _is_due_intent(analyzed_query.normalized)
    for row in eligible:
        if eligible_asset_ids is not None and str(row["asset_id"]) not in eligible_asset_ids:
            continue
        document_tokens = tuple(str(token) for token in row["search_tokens"])
        relevance = lexical_overlap(analyzed_query, document_tokens)
        exact_key = analyzed_query.normalized == str(row["canonical_key"]).casefold()
        if exact_key:
            relevance = max(relevance, 1.0)
        if analyzed_query.tokens and relevance <= 0 and not due_intent:
            continue
        reasons = ["eligible", "lexical_exact" if relevance else "review_due_lane"]
        if exact_key:
            reasons.append("canonical_key_exact")
        if str(row["assertion_version_id"]) in recently_used_ids:
            reasons.append("recently_used")
            relevance -= 0.15
        relevance_candidates.append(
            RetrievalCandidate(
                assertion_version_id=str(row["assertion_version_id"]),
                assertion_id=str(row["assertion_id"]),
                asset_id=str(row["asset_id"] or row["assertion_id"]),
                source_stream_id=str(row["source_stream_id"]),
                source_revision_id=str(row["source_revision_id"]),
                grant_version=int(row["grant_version"]),
                kind=str(row["knowledge_kind"]),
                title=str(row["title"]),
                claim=str(row["claim"]),
                source_key=str(row["source_key"]),
                updated_at=row["observed_at"],
                relevance=relevance,
                reason_codes=tuple(reasons),
            )
        )
    relevance_candidates.sort(
        key=lambda item: (
            item.relevance,
            item.updated_at.timestamp(),
            item.assertion_version_id,
        ),
        reverse=True,
    )
    top_n = tuple(relevance_candidates[:20])
    selected = tuple(top_n[:limit])
    retrieval_run_id = UUID(sha256(f"memory-retrieval:{invocation_key}".encode()).hexdigest()[:32])
    await _record_trace(
        connection,
        retrieval_run_id=retrieval_run_id,
        learner_id=learner_id,
        invocation_key=invocation_key,
        query_hash=sha256(query_text.encode()).hexdigest(),
        security_generation_value=generation,
        top_n=top_n,
        selected=selected,
    )
    return MemoryPacket(
        retrieval_run_id=retrieval_run_id,
        learner_id=learner_id,
        security_generation=generation,
        candidates=selected,
    )


async def revalidate_memory_packet(
    connection: AsyncConnection,
    packet: MemoryPacket,
) -> tuple[RetrievalCandidate, ...]:
    """Fail closed at the last controllable DB boundary before a model call."""
    if await security_generation(connection, packet.learner_id) != packet.security_generation:
        return ()
    if not packet.candidates:
        return ()
    valid_rows = (
        (
            await connection.execute(
                sa.select(
                    tables.memory_assertion_versions.c.assertion_version_id,
                    tables.memory_source_revisions.c.source_revision_id,
                    tables.source_purpose_grants.c.version.label("grant_version"),
                )
                .join(
                    tables.memory_assertions,
                    tables.memory_assertions.c.current_accepted_version_id
                    == tables.memory_assertion_versions.c.assertion_version_id,
                )
                .join(
                    tables.memory_assertion_supports,
                    sa.and_(
                        tables.memory_assertion_supports.c.assertion_version_id
                        == tables.memory_assertion_versions.c.assertion_version_id,
                        tables.memory_assertion_supports.c.stance == "SUPPORT",
                    ),
                )
                .join(
                    tables.memory_source_revisions,
                    tables.memory_source_revisions.c.source_revision_id
                    == tables.memory_assertion_supports.c.source_revision_id,
                )
                .join(
                    tables.memory_source_streams,
                    sa.and_(
                        tables.memory_source_streams.c.source_stream_id
                        == tables.memory_source_revisions.c.source_stream_id,
                        tables.memory_source_streams.c.retrievable_head_revision_id
                        == tables.memory_source_revisions.c.source_revision_id,
                        tables.memory_source_streams.c.tombstoned_at.is_(None),
                    ),
                )
                .join(
                    tables.source_purpose_grants,
                    sa.and_(
                        tables.source_purpose_grants.c.source_stream_id
                        == tables.memory_source_streams.c.source_stream_id,
                        tables.source_purpose_grants.c.purpose == "recall_to_agent",
                        tables.source_purpose_grants.c.active.is_(True),
                    ),
                )
                .where(
                    tables.memory_assertion_versions.c.learner_id == packet.learner_id,
                    tables.memory_assertion_versions.c.lifecycle == "ACCEPTED",
                    tables.memory_assertion_versions.c.assertion_version_id.in_(
                        [item.assertion_version_id for item in packet.candidates]
                    ),
                )
            )
        )
        .mappings()
        .all()
    )
    valid = {
        (
            str(row["assertion_version_id"]),
            str(row["source_revision_id"]),
            int(row["grant_version"]),
        )
        for row in valid_rows
    }
    return tuple(
        item
        for item in packet.candidates
        if (item.assertion_version_id, item.source_revision_id, item.grant_version) in valid
    )


async def record_injected(
    connection: AsyncConnection,
    *,
    packet: MemoryPacket,
    candidates: tuple[RetrievalCandidate, ...],
) -> None:
    for rank, candidate in enumerate(candidates, start=1):
        await _insert_trace_item(
            connection,
            retrieval_run_id=packet.retrieval_run_id,
            candidate=candidate,
            stage="INJECTED",
            rank=rank,
        )


async def load_and_revalidate_selection(
    connection: AsyncConnection,
    *,
    learner_id: str,
    assertion_version_ids: list[str],
    invocation_key: str | None = None,
) -> tuple[MemoryPacket, tuple[RetrievalCandidate, ...]] | None:
    """Reload the request-time packet for an async worker and apply the second guard."""
    if not assertion_version_ids:
        return None
    request_filter = (
        tables.memory_retrieval_runs.c.invocation_key == invocation_key
        if invocation_key is not None
        else sa.true()
    )
    run = (
        (
            await connection.execute(
                sa.select(tables.memory_retrieval_runs)
                .join(
                    tables.memory_retrieval_items,
                    tables.memory_retrieval_items.c.retrieval_run_id
                    == tables.memory_retrieval_runs.c.retrieval_run_id,
                )
                .where(
                    tables.memory_retrieval_runs.c.learner_id == learner_id,
                    request_filter,
                    tables.memory_retrieval_items.c.stage == "SELECTED",
                    tables.memory_retrieval_items.c.assertion_version_id
                    == assertion_version_ids[0],
                )
                .order_by(tables.memory_retrieval_runs.c.created_at.desc())
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )
    if run is None:
        return None
    selected_ids = list(
        await connection.scalars(
            sa.select(tables.memory_retrieval_items.c.assertion_version_id)
            .where(
                tables.memory_retrieval_items.c.retrieval_run_id == run["retrieval_run_id"],
                tables.memory_retrieval_items.c.stage == "SELECTED",
            )
            .order_by(tables.memory_retrieval_items.c.rank)
        )
    )
    if selected_ids != assertion_version_ids:
        return None
    eligible = await _eligible_rows(connection, learner_id=learner_id, kinds=frozenset())
    eligible_by_id = {str(row["assertion_version_id"]): row for row in eligible}
    candidates: list[RetrievalCandidate] = []
    for version_id in assertion_version_ids:
        row = eligible_by_id.get(version_id)
        if row is None:
            return None
        candidates.append(
            RetrievalCandidate(
                assertion_version_id=version_id,
                assertion_id=str(row["assertion_id"]),
                asset_id=str(row["asset_id"] or row["assertion_id"]),
                source_stream_id=str(row["source_stream_id"]),
                source_revision_id=str(row["source_revision_id"]),
                grant_version=int(row["grant_version"]),
                kind=str(row["knowledge_kind"]),
                title=str(row["title"]),
                claim=str(row["claim"]),
                source_key=str(row["source_key"]),
                updated_at=row["observed_at"],
                relevance=0,
                reason_codes=("async_revalidated",),
            )
        )
    packet = MemoryPacket(
        retrieval_run_id=run["retrieval_run_id"],
        learner_id=learner_id,
        security_generation=int(run["security_generation"]),
        candidates=tuple(candidates),
    )
    valid = await revalidate_memory_packet(connection, packet)
    if len(valid) != len(candidates):
        return None
    return packet, valid


async def _eligible_rows(
    connection: AsyncConnection,
    *,
    learner_id: str,
    kinds: frozenset[str],
) -> list[sa.RowMapping]:
    filters: list[sa.ColumnElement[bool]] = [
        tables.memory_assertion_versions.c.learner_id == learner_id,
        tables.memory_assertion_versions.c.lifecycle == "ACCEPTED",
        tables.memory_source_revisions.c.learner_id == learner_id,
        tables.memory_source_revisions.c.revision_status == "OBSERVED",
        tables.memory_source_streams.c.learner_id == learner_id,
        tables.memory_source_streams.c.tombstoned_at.is_(None),
        tables.source_purpose_grants.c.learner_id == learner_id,
        tables.source_purpose_grants.c.purpose == "recall_to_agent",
        tables.source_purpose_grants.c.active.is_(True),
        tables.assertion_search_index.c.analyzer_version == ANALYZER_VERSION,
    ]
    if kinds:
        filters.append(tables.memory_assertion_versions.c.knowledge_kind.in_(kinds))
    return list(
        (
            await connection.execute(
                sa.select(
                    tables.memory_assertions.c.assertion_id,
                    tables.memory_assertion_versions.c.assertion_version_id,
                    tables.memory_assertion_versions.c.knowledge_kind,
                    tables.memory_assertion_versions.c.canonical_key,
                    tables.memory_assertion_versions.c.title,
                    tables.memory_assertion_versions.c.claim,
                    tables.assertion_search_index.c.search_tokens,
                    tables.memory_source_streams.c.source_stream_id,
                    tables.memory_source_revisions.c.source_revision_id,
                    tables.memory_source_revisions.c.source_key,
                    tables.memory_source_revisions.c.observed_at,
                    tables.obsidian_learning_context.c.asset_id,
                    tables.source_purpose_grants.c.version.label("grant_version"),
                )
                .select_from(tables.assertion_search_index)
                .join(
                    tables.memory_assertion_versions,
                    tables.memory_assertion_versions.c.assertion_version_id
                    == tables.assertion_search_index.c.assertion_version_id,
                )
                .join(
                    tables.memory_assertions,
                    tables.memory_assertions.c.current_accepted_version_id
                    == tables.memory_assertion_versions.c.assertion_version_id,
                )
                .join(
                    tables.memory_assertion_supports,
                    sa.and_(
                        tables.memory_assertion_supports.c.assertion_version_id
                        == tables.memory_assertion_versions.c.assertion_version_id,
                        tables.memory_assertion_supports.c.stance == "SUPPORT",
                    ),
                )
                .join(
                    tables.memory_source_revisions,
                    tables.memory_source_revisions.c.source_revision_id
                    == tables.memory_assertion_supports.c.source_revision_id,
                )
                .join(
                    tables.memory_source_streams,
                    sa.and_(
                        tables.memory_source_streams.c.source_stream_id
                        == tables.memory_source_revisions.c.source_stream_id,
                        tables.memory_source_streams.c.retrievable_head_revision_id
                        == tables.memory_source_revisions.c.source_revision_id,
                    ),
                )
                .join(
                    tables.source_purpose_grants,
                    sa.and_(
                        tables.source_purpose_grants.c.source_stream_id
                        == tables.memory_source_streams.c.source_stream_id,
                        tables.source_purpose_grants.c.purpose == "recall_to_agent",
                    ),
                )
                .outerjoin(
                    tables.obsidian_learning_context,
                    sa.and_(
                        tables.obsidian_learning_context.c.learner_id
                        == tables.memory_source_revisions.c.learner_id,
                        tables.obsidian_learning_context.c.source_key
                        == tables.memory_source_revisions.c.source_key,
                        tables.obsidian_learning_context.c.content_hash
                        == tables.memory_source_revisions.c.content_hash,
                    ),
                )
                .where(*filters)
                .distinct(tables.memory_assertion_versions.c.assertion_version_id)
            )
        )
        .mappings()
        .all()
    )


async def _record_trace(
    connection: AsyncConnection,
    *,
    retrieval_run_id: UUID,
    learner_id: str,
    invocation_key: str,
    query_hash: str,
    security_generation_value: int,
    top_n: tuple[RetrievalCandidate, ...],
    selected: tuple[RetrievalCandidate, ...],
) -> None:
    await connection.execute(
        pg_insert(tables.memory_retrieval_runs)
        .values(
            retrieval_run_id=retrieval_run_id,
            learner_id=learner_id,
            invocation_key=invocation_key,
            query_hash=query_hash,
            security_generation=security_generation_value,
            analyzer_version=ANALYZER_VERSION,
            created_at=sa.func.now(),
        )
        .on_conflict_do_nothing(index_elements=["invocation_key"])
    )
    for rank, candidate in enumerate(top_n, start=1):
        await _insert_trace_item(
            connection,
            retrieval_run_id=retrieval_run_id,
            candidate=candidate,
            stage="TOP_N",
            rank=rank,
        )
    for rank, candidate in enumerate(selected, start=1):
        await _insert_trace_item(
            connection,
            retrieval_run_id=retrieval_run_id,
            candidate=candidate,
            stage="SELECTED",
            rank=rank,
        )


async def _insert_trace_item(
    connection: AsyncConnection,
    *,
    retrieval_run_id: UUID,
    candidate: RetrievalCandidate,
    stage: str,
    rank: int,
) -> None:
    reference_hash = sha256(
        f"{candidate.assertion_version_id}:{candidate.source_revision_id}".encode()
    ).hexdigest()
    await connection.execute(
        pg_insert(tables.memory_retrieval_items)
        .values(
            retrieval_item_id=uuid4(),
            retrieval_run_id=retrieval_run_id,
            assertion_version_id=candidate.assertion_version_id,
            stage=stage,
            rank=rank,
            reason_codes=list(candidate.reason_codes),
            reference_hash=reference_hash,
            created_at=sa.func.now(),
        )
        .on_conflict_do_nothing(
            index_elements=["retrieval_run_id", "assertion_version_id", "stage"]
        )
    )


def _is_due_intent(normalized_query: str) -> bool:
    markers = ("今天复习", "到期复习", "review due", "what should i review")
    return any(marker in normalized_query for marker in markers)


__all__ = [
    "MemoryPacket",
    "RetrievalCandidate",
    "load_and_revalidate_selection",
    "record_injected",
    "retrieve_factual_memories",
    "revalidate_memory_packet",
]
