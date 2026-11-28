"""Commit reviewed knowledge candidates into the governed assertion registry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import analyze_memory_text
from pigfive.persistence import tables


@dataclass(frozen=True, slots=True)
class AssertionCommit:
    assertion_id: str
    assertion_version_id: str
    lifecycle: str
    retrievable: bool


async def commit_reviewed_proposal_assertion(
    connection: AsyncConnection,
    *,
    proposal: sa.RowMapping,
    now: datetime | None = None,
) -> AssertionCommit:
    """Create an accepted assertion only when its authoritative support is retrievable."""
    committed_at = now or datetime.now(UTC)
    candidate = (
        (
            await connection.execute(
                sa.select(tables.atomic_knowledge_candidates).where(
                    tables.atomic_knowledge_candidates.c.candidate_id == proposal["candidate_id"]
                )
            )
        )
        .mappings()
        .one()
    )
    source_revision = await _retrievable_source_revision(
        connection,
        learner_id=str(proposal["learner_id"]),
        source_record_id=str(candidate["source_record_id"]),
    )
    action = str(proposal["action"])
    if (
        source_revision is not None
        and source_revision["provider"] == "learning_asset_capture"
        and action != "MARK_CONFLICT"
    ):
        # Capture extraction and its reviewed assertions commit together.
        await connection.execute(
            tables.memory_source_streams.update()
            .where(
                tables.memory_source_streams.c.source_stream_id
                == source_revision["source_stream_id"]
            )
            .values(retrievable_head_revision_id=source_revision["source_revision_id"])
        )
    retrievable = source_revision is not None and action != "MARK_CONFLICT"
    lifecycle = (
        "ACCEPTED" if retrievable else ("CONFLICT" if action == "MARK_CONFLICT" else "PROPOSED")
    )
    assertion_id = _stable_id(
        "assertion", str(proposal["learner_id"]), str(candidate["canonical_key"])
    )
    await connection.execute(
        pg_insert(tables.memory_assertions)
        .values(
            assertion_id=assertion_id,
            learner_id=proposal["learner_id"],
            current_accepted_version_id=None,
            created_at=committed_at,
            updated_at=committed_at,
        )
        .on_conflict_do_nothing(index_elements=["assertion_id"])
    )
    assertion = (
        (
            await connection.execute(
                sa.select(tables.memory_assertions)
                .where(
                    tables.memory_assertions.c.assertion_id == assertion_id,
                    tables.memory_assertions.c.learner_id == proposal["learner_id"],
                )
                .with_for_update()
            )
        )
        .mappings()
        .one()
    )
    current = await _current_version(connection, assertion["current_accepted_version_id"])
    if current is not None and _same_candidate(current, candidate) and retrievable:
        assert source_revision is not None
        await _insert_support(
            connection,
            assertion_version_id=str(current["assertion_version_id"]),
            learner_id=str(proposal["learner_id"]),
            candidate=candidate,
            source_revision=source_revision,
            stance="SUPPORT",
            now=committed_at,
        )
        return AssertionCommit(
            assertion_id=assertion_id,
            assertion_version_id=str(current["assertion_version_id"]),
            lifecycle="ACCEPTED",
            retrievable=True,
        )
    next_version = (
        int(
            await connection.scalar(
                sa.select(sa.func.max(tables.memory_assertion_versions.c.version)).where(
                    tables.memory_assertion_versions.c.assertion_id == assertion_id
                )
            )
            or 0
        )
        + 1
    )
    assertion_version_id = _stable_id(
        "assertion_version",
        assertion_id,
        str(next_version),
        str(candidate["claim"]),
    )
    await connection.execute(
        tables.memory_assertion_versions.insert().values(
            assertion_version_id=assertion_version_id,
            assertion_id=assertion_id,
            learner_id=proposal["learner_id"],
            version=next_version,
            knowledge_kind=candidate["knowledge_kind"],
            canonical_key=candidate["canonical_key"],
            title=candidate["title"],
            claim=candidate["claim"],
            conditions=list(candidate["conditions"]),
            lifecycle=lifecycle,
            extractor_version=candidate["extractor_version"],
            created_at=committed_at,
        )
    )
    if source_revision is not None:
        await _insert_support(
            connection,
            assertion_version_id=assertion_version_id,
            learner_id=str(proposal["learner_id"]),
            candidate=candidate,
            source_revision=source_revision,
            stance="REFUTE" if lifecycle == "CONFLICT" else "SUPPORT",
            now=committed_at,
        )
    if retrievable:
        if current is not None:
            await connection.execute(
                tables.memory_assertion_versions.update()
                .where(
                    tables.memory_assertion_versions.c.assertion_version_id
                    == current["assertion_version_id"]
                )
                .values(lifecycle="SUPERSEDED")
            )
            await connection.execute(
                tables.assertion_search_index.delete().where(
                    tables.assertion_search_index.c.assertion_version_id
                    == current["assertion_version_id"]
                )
            )
        await connection.execute(
            tables.memory_assertions.update()
            .where(tables.memory_assertions.c.assertion_id == assertion_id)
            .values(
                current_accepted_version_id=assertion_version_id,
                updated_at=committed_at,
            )
        )
        await _index_assertion(connection, candidate, assertion_version_id, committed_at)
    return AssertionCommit(
        assertion_id=assertion_id,
        assertion_version_id=assertion_version_id,
        lifecycle=lifecycle,
        retrievable=retrievable,
    )


async def _retrievable_source_revision(
    connection: AsyncConnection,
    *,
    learner_id: str,
    source_record_id: str,
) -> sa.RowMapping | None:
    source_record = (
        (
            await connection.execute(
                sa.select(tables.knowledge_source_records).where(
                    tables.knowledge_source_records.c.source_record_id == source_record_id,
                    tables.knowledge_source_records.c.learner_id == learner_id,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if source_record is None:
        return None
    return (
        (
            await connection.execute(
                sa.select(tables.memory_source_revisions, tables.memory_source_streams.c.provider)
                .join(
                    tables.memory_source_streams,
                    tables.memory_source_streams.c.observed_head_revision_id
                    == tables.memory_source_revisions.c.source_revision_id,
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
                    tables.memory_source_revisions.c.learner_id == learner_id,
                    tables.memory_source_revisions.c.content_hash == source_record["content_hash"],
                    tables.memory_source_revisions.c.source_key == source_record["source_key"],
                    tables.memory_source_revisions.c.revision_status == "OBSERVED",
                    tables.memory_source_streams.c.provider == source_record["provider"],
                    tables.memory_source_streams.c.connection_id == source_record["connection_id"],
                    tables.memory_source_streams.c.in_scope.is_(True),
                    tables.memory_source_streams.c.tombstoned_at.is_(None),
                )
                .with_for_update(of=tables.memory_source_streams)
                .order_by(tables.memory_source_revisions.c.observed_at.desc())
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )


async def _current_version(connection: AsyncConnection, version_id: Any) -> sa.RowMapping | None:
    if version_id is None:
        return None
    return (
        (
            await connection.execute(
                sa.select(tables.memory_assertion_versions).where(
                    tables.memory_assertion_versions.c.assertion_version_id == version_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )


async def _insert_support(
    connection: AsyncConnection,
    *,
    assertion_version_id: str,
    learner_id: str,
    candidate: sa.RowMapping,
    source_revision: sa.RowMapping,
    stance: str,
    now: datetime,
) -> None:
    source_spans = list(candidate["source_spans"])
    source_span = source_spans[0] if source_spans else {}
    support_id = _stable_id(
        "assertion_support",
        assertion_version_id,
        str(source_revision["source_revision_id"]),
        stance,
    )
    await connection.execute(
        pg_insert(tables.memory_assertion_supports)
        .values(
            support_id=support_id,
            assertion_version_id=assertion_version_id,
            source_revision_id=source_revision["source_revision_id"],
            learner_id=learner_id,
            stance=stance,
            source_span=source_span,
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["support_id"])
    )


async def _index_assertion(
    connection: AsyncConnection,
    candidate: sa.RowMapping,
    assertion_version_id: str,
    built_at: datetime,
) -> None:
    conditions = " ".join(str(item) for item in candidate["conditions"])
    examples = " ".join(str(item) for item in candidate["examples"])
    analyzed = analyze_memory_text(
        " ".join(
            (
                str(candidate["canonical_key"]),
                str(candidate["title"]),
                str(candidate["claim"]),
                conditions,
                examples,
            )
        )
    )
    await connection.execute(
        tables.assertion_search_index.insert().values(
            assertion_version_id=assertion_version_id,
            learner_id=candidate["learner_id"],
            analyzer_version=analyzed.version,
            search_text=analyzed.search_text,
            search_tokens=list(analyzed.tokens),
            search_vector=sa.func.to_tsvector("simple", analyzed.search_text),
            built_at=built_at,
        )
    )


def _same_candidate(current: sa.RowMapping, candidate: sa.RowMapping) -> bool:
    return (
        current["knowledge_kind"] == candidate["knowledge_kind"]
        and current["canonical_key"] == candidate["canonical_key"]
        and current["title"] == candidate["title"]
        and current["claim"] == candidate["claim"]
        and list(current["conditions"]) == list(candidate["conditions"])
    )


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{sha256(':'.join(parts).encode()).hexdigest()[:40]}"


__all__ = ["AssertionCommit", "commit_reviewed_proposal_assertion"]
