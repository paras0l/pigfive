"""Eligibility-first factual memory retrieval with auditable stage separation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import (
    ANALYZER_VERSION,
    analyze_memory_text,
    curriculum_token,
    lexical_overlap,
)
from pigfive.agent.memory.study_retrieval import evidence_rows
from pigfive.integrations.obsidian.source_revision_service import security_generation
from pigfive.persistence import tables
from pigfive.reading.grammar_ontology import resolve_construction_from_text
from pigfive.reading.vocabulary_import import VOCABULARY_IMPORT_SOURCE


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
    evidence_kind: str = "reviewed"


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
    preferred_construction: str | None = None,
    include_notes: bool = True,
) -> MemoryPacket:
    """Run Eligibility → Relevance → Scheduling → Selection on the full eligible corpus."""
    generation = await security_generation(connection, learner_id)
    analyzed_query = analyze_memory_text(
        query_text, construction_id=resolve_construction_from_text(query_text)
    )
    generic = _is_due_intent(analyzed_query.normalized) or analyzed_query.normalized in {
        "",
        "巩固阅读理解",
        "练习英语阅读与语法",
        "read english in context",
    }
    eligible = await evidence_rows(
        connection,
        learner_id,
        kinds=kinds,
        search_terms=() if generic else analyzed_query.tokens,
        eligible_assets=eligible_asset_ids,
        include_notes=include_notes,
    )
    grammar = tables.learner_grammar_states
    weak_concepts = set(
        await connection.scalars(
            sa.select(grammar.c.construction_id)
            .where(
                grammar.c.learner_id == learner_id,
                grammar.c.evidence_count > 0,
                grammar.c.status.in_(("developing", "supported", "evidence_conflict")),
            )
            .distinct()
        )
    )
    weak_tokens = {curriculum_token(key) for key in weak_concepts}
    preferred_token = curriculum_token(preferred_construction) if preferred_construction else None
    now = datetime.now(UTC)
    relevance_candidates = []
    for row in eligible:
        score = lexical_overlap(analyzed_query, tuple(row["search_tokens"]))
        exact = analyzed_query.normalized == row["topic_key"].casefold()
        if not generic and not exact and score <= 0:
            continue
        reasons = ["eligible", "goal_match" if not generic else "review_schedule"]
        if exact:
            score = max(1.0, score)
            reasons.append("canonical_key_exact")
        terms = set(row["search_tokens"])
        if (
            generic
            and preferred_construction
            and (row["topic_key"] == preferred_construction or preferred_token in terms)
        ):
            score += 0.25
            reasons.append("training_target")
        if (
            row["topic_key"] in weak_concepts
            or not weak_tokens.isdisjoint(terms)
            or (
                row["evidence_count"]
                and row["evidence_status"] in {"developing", "hinted_usable", "evidence_conflict"}
            )
        ):
            score += 0.35
            reasons.append("learning_evidence")
        if row["next_review_at"] is not None and row["next_review_at"] <= now:
            score += 0.2
            reasons.append("review_due")
        if row["memory_id"] in recently_used_ids:
            score -= 0.15
            reasons.append("recently_used")
        relevance_candidates.append(_candidate(row, score, tuple(reasons)))
    relevance_candidates.sort(
        key=lambda item: (
            item.relevance,
            item.updated_at.timestamp(),
            item.assertion_version_id,
            item.source_revision_id,
        ),
        reverse=True,
    )
    # One accepted assertion can have several independent supports.
    unique: dict[str, RetrievalCandidate] = {}
    for candidate in relevance_candidates:
        unique.setdefault(candidate.assertion_version_id, candidate)
    top_n = tuple(list(unique.values())[:20])
    # Give different sources a chance to contribute before filling unused places.
    per_stream: dict[str, int] = {}
    first_pass, overflow = [], []
    for candidate in top_n:
        count = per_stream.get(candidate.source_stream_id, 0)
        is_study_source = candidate.evidence_kind in {"learner_note", VOCABULARY_IMPORT_SOURCE}
        if is_study_source and count >= 2:
            overflow.append(candidate)
        else:
            first_pass.append(candidate)
        if is_study_source:
            per_stream[candidate.source_stream_id] = count + 1
    selected = tuple((first_pass + overflow)[:limit])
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
    if not packet.candidates:
        return ()
    rows = await evidence_rows(
        connection,
        packet.learner_id,
        pinned_ids=[c.assertion_version_id for c in packet.candidates],
    )
    valid = {(r["memory_id"], r["source_revision_id"], r["grant_version"]) for r in rows}
    return tuple(
        c
        for c in packet.candidates
        if (c.assertion_version_id, c.source_revision_id, c.grant_version) in valid
    )


async def select_note_passages(
    connection: AsyncConnection,
    *,
    learner_id: str,
    invocation_key: str,
    passage_ids: list[str],
) -> tuple[RetrievalCandidate, ...]:
    """Record exact passages chosen from a currently authorized review card."""
    rows = await evidence_rows(connection, learner_id, pinned_ids=passage_ids)
    eligible = {row["memory_id"]: row for row in rows if row["evidence_kind"] == "learner_note"}
    if not all(passage_id in eligible for passage_id in passage_ids):
        return ()
    selected = tuple(
        _candidate(eligible[passage_id], 1.0, ("eligible", "learner_selected_card"))
        for passage_id in passage_ids
    )
    await _record_trace(
        connection,
        retrieval_run_id=UUID(
            sha256(f"memory-retrieval:{invocation_key}".encode()).hexdigest()[:32]
        ),
        learner_id=learner_id,
        invocation_key=invocation_key,
        query_hash=sha256("\n".join(passage_ids).encode()).hexdigest(),
        security_generation_value=await security_generation(connection, learner_id),
        top_n=selected,
        selected=selected,
    )
    return selected


def _candidate(row: sa.RowMapping, score: float, reasons: tuple[str, ...]) -> RetrievalCandidate:
    return RetrievalCandidate(
        assertion_version_id=row["memory_id"],
        assertion_id=row["assertion_id"],
        asset_id=row["asset_id"],
        source_stream_id=row["source_stream_id"],
        source_revision_id=row["source_revision_id"],
        grant_version=row["grant_version"],
        kind=row["knowledge_kind"],
        title=row["display_title"],
        claim=row["claim"],
        source_key=row["source_key"],
        updated_at=row["observed_at"],
        relevance=score,
        reason_codes=reasons,
        evidence_kind=row["evidence_kind"],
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
    items = tables.memory_retrieval_items
    selected = (
        (
            await connection.execute(
                sa.select(items)
                .where(
                    items.c.retrieval_run_id == run["retrieval_run_id"],
                    items.c.stage == "SELECTED",
                )
                .order_by(items.c.rank)
            )
        )
        .mappings()
        .all()
    )
    requested = set(assertion_version_ids)
    pins = [p for p in selected if p["assertion_version_id"] in requested]
    if [p["assertion_version_id"] for p in pins] != assertion_version_ids:
        return None
    rows = await evidence_rows(connection, learner_id, pinned_ids=assertion_version_ids)
    by_ref = {(r["memory_id"], r["source_revision_id"]): r for r in rows}
    generation = await security_generation(connection, learner_id)
    candidates = []
    for pin in pins:
        key = pin["assertion_version_id"]
        row = by_ref.get((key, pin["source_revision_id"]))
        if pin["source_revision_id"] is None:
            # Pre-migration selections recorded only the exact support hash and learner epoch.
            if generation != run["security_generation"]:
                continue
            row = next(
                (
                    r
                    for r in rows
                    if r["memory_id"] == key
                    and _reference_hash(key, r["source_revision_id"]) == pin["reference_hash"]
                ),
                None,
            )
        elif row is not None and row["grant_version"] != pin["grant_version"]:
            continue
        if row is not None:
            candidate = _candidate(row, 0.0, ("async_revalidated",))
            if pin["asset_id"] is not None:
                candidate = replace(candidate, asset_id=pin["asset_id"])
            candidates.append(candidate)
    packet = MemoryPacket(run["retrieval_run_id"], learner_id, generation, tuple(candidates))
    return packet, packet.candidates


def _reference_hash(version_id: str, revision_id: str) -> str:
    return sha256(f"{version_id}:{revision_id}".encode()).hexdigest()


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
            source_revision_id=candidate.source_revision_id,
            grant_version=candidate.grant_version,
            asset_id=candidate.asset_id,
            created_at=sa.func.now(),
        )
        .on_conflict_do_nothing(
            index_elements=["retrieval_run_id", "assertion_version_id", "stage"]
        )
    )


def _is_due_intent(normalized_query: str) -> bool:
    return normalized_query.rstrip("?。.!").strip() in {
        "今天复习",
        "今天复习什么",
        "到期复习",
        "review due",
        "what should i review",
        "what should i review today",
    }


__all__ = [
    "MemoryPacket",
    "RetrievalCandidate",
    "load_and_revalidate_selection",
    "record_injected",
    "retrieve_factual_memories",
    "revalidate_memory_packet",
]
