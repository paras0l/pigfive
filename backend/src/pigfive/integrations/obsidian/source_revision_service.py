"""Authoritative source revisions and per-purpose memory authorization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.integrations.obsidian.study_publication import refresh_stream_topics
from pigfive.integrations.obsidian.wiki_paths import LEGACY_ROOT, WIKI_INBOX
from pigfive.persistence import tables

RECALL_PURPOSE = "recall_to_agent"
HUMAN_REVIEW_PURPOSE = "human_review"
REMOTE_EMBEDDING_PURPOSE = "remote_embedding"
EVAL_EXPORT_PURPOSE = "eval_export"
WRITEBACK_PURPOSE = "writeback"
PURPOSES = (
    RECALL_PURPOSE,
    REMOTE_EMBEDDING_PURPOSE,
    HUMAN_REVIEW_PURPOSE,
    EVAL_EXPORT_PURPOSE,
    WRITEBACK_PURPOSE,
)


class StudyBodyRequired(ValueError):
    """A full-body sync omitted text that this connection has not acknowledged."""


class SourceBindingMismatch(ValueError):
    """A paired Vault cannot revise a source registered to a different binding."""


@dataclass(frozen=True, slots=True)
class SourceObservation:
    source_stream_id: str
    source_revision_id: str
    server_revision: int
    status: str
    retrievable: bool
    security_generation: int


async def observe_source_revision(
    connection: AsyncConnection,
    *,
    learner_id: str,
    connection_id: str | None,
    stable_document_id: str,
    base_content_hash: str | None,
    content_hash: str,
    source_key: str,
    title: str,
    asset_kind: str,
    tags: list[str],
    excerpt: str,
    source_modified_at: datetime,
    observed_at: datetime,
    provider: str = "obsidian_plugin",
    study_body: str | None = None,
    share_full_body: bool | None = None,
    asset_id: str | None = None,
) -> SourceObservation:
    """Observe a client revision using server ordering and expected-head CAS."""
    source_stream_id = _stable_id("memory_source", learner_id, provider, stable_document_id)
    await _ensure_security_state(connection, learner_id, observed_at)
    inserted = await connection.execute(
        pg_insert(tables.memory_source_streams)
        .values(
            source_stream_id=source_stream_id,
            learner_id=learner_id,
            provider=provider,
            connection_id=connection_id,
            stable_document_id=stable_document_id,
            observed_head_revision_id=None,
            retrievable_head_revision_id=None,
            tombstoned_at=None,
            created_at=observed_at,
            updated_at=observed_at,
        )
        .on_conflict_do_nothing(index_elements=["learner_id", "provider", "stable_document_id"])
    )
    stream = await _locked_stream(connection, source_stream_id, learner_id)
    if provider == "obsidian_plugin" and stream["connection_id"] not in {connection_id, None}:
        raise SourceBindingMismatch(stable_document_id)
    if inserted.rowcount:
        await _seed_grants(
            connection,
            source_stream_id=source_stream_id,
            learner_id=learner_id,
            source_key=source_key,
            now=observed_at,
        )
    if stream["tombstoned_at"] is not None:
        return await _record_conflict(
            connection,
            stream=stream,
            learner_id=learner_id,
            base_content_hash=base_content_hash,
            content_hash=content_hash,
            source_key=source_key,
            title=title,
            asset_kind=asset_kind,
            tags=tags,
            excerpt=excerpt,
            source_modified_at=source_modified_at,
            observed_at=observed_at,
        )
    head = await _revision(connection, stream["observed_head_revision_id"])
    if share_full_body and study_body is None:
        if head is None or head["content_hash"] != content_hash or head["study_body"] is None:
            raise StudyBodyRequired(stable_document_id)
        study_body = head["study_body"]
    if (
        head is not None
        and (share_full_body is not False or head["study_body"] is None)
        and (study_body is None or study_body == head["study_body"])
        and _same_observation(
            head,
            content_hash=content_hash,
            source_key=source_key,
            title=title,
            asset_kind=asset_kind,
            tags=tags,
            excerpt=excerpt,
        )
    ):
        return SourceObservation(
            source_stream_id=source_stream_id,
            source_revision_id=str(head["source_revision_id"]),
            server_revision=int(head["server_revision"]),
            status=str(head["revision_status"]),
            retrievable=(stream["retrievable_head_revision_id"] == head["source_revision_id"]),
            security_generation=await security_generation(connection, learner_id),
        )
    if head is not None and (
        base_content_hash is None or base_content_hash != str(head["content_hash"])
    ):
        if share_full_body is False and head["study_body"] is not None:
            # A stale text edit cannot overwrite the head, but narrowing what is shared
            # still takes effect. Publish an excerpt-only edition of the server's own head.
            await observe_source_revision(
                connection,
                learner_id=learner_id,
                provider=provider,
                connection_id=stream["connection_id"],
                stable_document_id=stable_document_id,
                base_content_hash=head["content_hash"],
                content_hash=head["content_hash"],
                source_key=head["source_key"],
                title=head["title"],
                asset_kind=head["asset_kind"],
                tags=head["tags"],
                excerpt=head["excerpt"],
                source_modified_at=head["source_modified_at"],
                observed_at=observed_at,
                share_full_body=False,
                asset_id=head["study_asset_id"],
            )
        return await _record_conflict(
            connection,
            stream=stream,
            learner_id=learner_id,
            base_content_hash=base_content_hash,
            content_hash=content_hash,
            source_key=source_key,
            title=title,
            asset_kind=asset_kind,
            tags=tags,
            excerpt=excerpt,
            source_modified_at=source_modified_at,
            observed_at=observed_at,
        )
    # Conflicting observations also consume sequence numbers.
    last_revision = await connection.scalar(
        sa.select(sa.func.max(tables.memory_source_revisions.c.server_revision)).where(
            tables.memory_source_revisions.c.source_stream_id == source_stream_id
        )
    )
    if head is not None and head["study_body"] is not None and study_body is None:
        # The learner stopped sharing the full body. Previously pinned full-text cues expire.
        grants = tables.source_purpose_grants
        await connection.execute(
            grants.update()
            .where(
                grants.c.source_stream_id == source_stream_id, grants.c.purpose == RECALL_PURPOSE
            )
            .values(version=grants.c.version + 1)
        )
        await connection.execute(
            tables.memory_source_streams.update()
            .where(tables.memory_source_streams.c.source_stream_id == source_stream_id)
            .values(retrievable_head_revision_id=None)
        )
        await _increment_security_generation(connection, learner_id, observed_at)
        await refresh_stream_topics(connection, learner_id, [source_stream_id])
    next_revision = int(last_revision or 0) + 1
    revision_id = _stable_id(
        "memory_revision", source_stream_id, str(next_revision), content_hash, source_key
    )
    await connection.execute(
        tables.memory_source_revisions.insert().values(
            source_revision_id=revision_id,
            source_stream_id=source_stream_id,
            learner_id=learner_id,
            server_revision=next_revision,
            parent_revision_id=(head["source_revision_id"] if head is not None else None),
            base_content_hash=base_content_hash,
            content_hash=content_hash,
            source_key=source_key,
            title=title,
            asset_kind=asset_kind,
            tags=tags,
            excerpt=excerpt,
            source_modified_at=source_modified_at,
            observed_at=observed_at,
            revision_status="OBSERVED",
            study_body=study_body,
            study_asset_id=asset_id,
        )
    )
    expected_head = head["source_revision_id"] if head is not None else None
    advanced = await connection.execute(
        tables.memory_source_streams.update()
        .where(
            tables.memory_source_streams.c.source_stream_id == source_stream_id,
            tables.memory_source_streams.c.observed_head_revision_id.is_not_distinct_from(
                expected_head
            ),
        )
        .values(
            connection_id=connection_id,
            observed_head_revision_id=revision_id,
            updated_at=observed_at,
        )
    )
    if not advanced.rowcount:
        raise RuntimeError("memory_source_head_conflict")
    if provider == "obsidian_plugin" and source_key.startswith(f"{WIKI_INBOX}/"):
        await set_source_grant(
            connection,
            learner_id=learner_id,
            source_stream_id=source_stream_id,
            purpose=WRITEBACK_PURPOSE,
            active=False,
            now=observed_at,
        )
    return SourceObservation(
        source_stream_id=source_stream_id,
        source_revision_id=revision_id,
        server_revision=next_revision,
        status="OBSERVED",
        retrievable=False,
        security_generation=await security_generation(connection, learner_id),
    )


async def set_source_grant(
    connection: AsyncConnection,
    *,
    learner_id: str,
    source_stream_id: str,
    purpose: str,
    active: bool,
    now: datetime | None = None,
) -> int:
    if purpose not in PURPOSES:
        raise ValueError("source_grant_purpose_invalid")
    changed_at = now or datetime.now(UTC)
    stream = await _locked_stream(connection, source_stream_id, learner_id)
    del stream
    current = (
        (
            await connection.execute(
                sa.select(tables.source_purpose_grants)
                .where(
                    tables.source_purpose_grants.c.source_stream_id == source_stream_id,
                    tables.source_purpose_grants.c.purpose == purpose,
                )
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    if current is not None and bool(current["active"]) == active:
        return int(current["version"])
    version = int(current["version"]) + 1 if current is not None else 1
    await connection.execute(
        pg_insert(tables.source_purpose_grants)
        .values(
            source_stream_id=source_stream_id,
            purpose=purpose,
            learner_id=learner_id,
            active=active,
            version=version,
            updated_at=changed_at,
        )
        .on_conflict_do_update(
            index_elements=["source_stream_id", "purpose"],
            set_={"active": active, "version": version, "updated_at": changed_at},
        )
    )
    await _increment_security_generation(connection, learner_id, changed_at)
    if purpose == RECALL_PURPOSE:
        await refresh_stream_topics(connection, learner_id, [source_stream_id])
    return version


async def tombstone_source(
    connection: AsyncConnection,
    *,
    learner_id: str,
    source_stream_id: str,
    reason: str,
    now: datetime | None = None,
) -> None:
    changed_at = now or datetime.now(UTC)
    stream = await _locked_stream(connection, source_stream_id, learner_id)
    if stream["tombstoned_at"] is not None:
        return
    await connection.execute(
        tables.memory_source_streams.update()
        .where(tables.memory_source_streams.c.source_stream_id == source_stream_id)
        .values(
            tombstoned_at=changed_at,
            observed_head_revision_id=stream["observed_head_revision_id"],
            retrievable_head_revision_id=None,
            updated_at=changed_at,
        )
    )
    await connection.execute(
        tables.source_purpose_grants.update()
        .where(tables.source_purpose_grants.c.source_stream_id == source_stream_id)
        .values(
            active=False,
            version=tables.source_purpose_grants.c.version + 1,
            updated_at=changed_at,
        )
    )
    await _increment_security_generation(connection, learner_id, changed_at)
    await refresh_stream_topics(connection, learner_id, [source_stream_id])
    await connection.execute(
        tables.memory_deletion_ledger.insert().values(
            deletion_id=uuid4(),
            learner_id=learner_id,
            source_stream_id=source_stream_id,
            reason=reason,
            requested_at=changed_at,
            online_invalidated_at=changed_at,
            derived_purged_at=None,
            backup_replay_required=True,
        )
    )


async def security_generation(connection: AsyncConnection, learner_id: str) -> int:
    value = await connection.scalar(
        sa.select(tables.learner_memory_security.c.generation).where(
            tables.learner_memory_security.c.learner_id == learner_id
        )
    )
    return int(value or 1)


async def _record_conflict(
    connection: AsyncConnection,
    *,
    stream: sa.RowMapping,
    learner_id: str,
    base_content_hash: str | None,
    content_hash: str,
    source_key: str,
    title: str,
    asset_kind: str,
    tags: list[str],
    excerpt: str,
    source_modified_at: datetime,
    observed_at: datetime,
) -> SourceObservation:
    latest_revision = await connection.scalar(
        sa.select(sa.func.max(tables.memory_source_revisions.c.server_revision)).where(
            tables.memory_source_revisions.c.source_stream_id == stream["source_stream_id"]
        )
    )
    next_revision = int(latest_revision or 0) + 1
    revision_id = _stable_id(
        "memory_conflict",
        str(stream["source_stream_id"]),
        str(next_revision),
        content_hash,
        source_key,
    )
    await connection.execute(
        tables.memory_source_revisions.insert().values(
            source_revision_id=revision_id,
            source_stream_id=stream["source_stream_id"],
            learner_id=learner_id,
            server_revision=next_revision,
            parent_revision_id=None,
            base_content_hash=base_content_hash,
            content_hash=content_hash,
            source_key=source_key,
            title=title,
            asset_kind=asset_kind,
            tags=tags,
            excerpt=excerpt,
            source_modified_at=source_modified_at,
            observed_at=observed_at,
            revision_status="CONFLICT",
        )
    )
    return SourceObservation(
        source_stream_id=str(stream["source_stream_id"]),
        source_revision_id=revision_id,
        server_revision=next_revision,
        status="CONFLICT",
        retrievable=False,
        security_generation=await security_generation(connection, learner_id),
    )


async def _seed_grants(
    connection: AsyncConnection,
    *,
    source_stream_id: str,
    learner_id: str,
    source_key: str,
    now: datetime,
) -> None:
    active_by_purpose = {
        RECALL_PURPOSE: True,
        HUMAN_REVIEW_PURPOSE: True,
        REMOTE_EMBEDDING_PURPOSE: False,
        EVAL_EXPORT_PURPOSE: False,
        WRITEBACK_PURPOSE: source_key.startswith(f"{LEGACY_ROOT}/"),
    }
    await connection.execute(
        tables.source_purpose_grants.insert(),
        [
            {
                "source_stream_id": source_stream_id,
                "purpose": purpose,
                "learner_id": learner_id,
                "active": active,
                "version": 1,
                "updated_at": now,
            }
            for purpose, active in active_by_purpose.items()
        ],
    )


async def _ensure_security_state(
    connection: AsyncConnection, learner_id: str, now: datetime
) -> None:
    await connection.execute(
        pg_insert(tables.learner_memory_security)
        .values(learner_id=learner_id, generation=1, updated_at=now)
        .on_conflict_do_nothing(index_elements=["learner_id"])
    )


async def _increment_security_generation(
    connection: AsyncConnection, learner_id: str, now: datetime
) -> None:
    await _ensure_security_state(connection, learner_id, now)
    await connection.execute(
        tables.learner_memory_security.update()
        .where(tables.learner_memory_security.c.learner_id == learner_id)
        .values(
            generation=tables.learner_memory_security.c.generation + 1,
            updated_at=now,
        )
    )


async def _locked_stream(
    connection: AsyncConnection, source_stream_id: str, learner_id: str
) -> sa.RowMapping:
    stream = (
        (
            await connection.execute(
                sa.select(tables.memory_source_streams)
                .where(
                    tables.memory_source_streams.c.source_stream_id == source_stream_id,
                    tables.memory_source_streams.c.learner_id == learner_id,
                )
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )
    if stream is None:
        raise ValueError("memory_source_not_found")
    return stream


async def _revision(connection: AsyncConnection, source_revision_id: Any) -> sa.RowMapping | None:
    if source_revision_id is None:
        return None
    return (
        (
            await connection.execute(
                sa.select(tables.memory_source_revisions).where(
                    tables.memory_source_revisions.c.source_revision_id == source_revision_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )


def _same_observation(
    head: sa.RowMapping,
    *,
    content_hash: str,
    source_key: str,
    title: str,
    asset_kind: str,
    tags: list[str],
    excerpt: str,
) -> bool:
    return (
        head["content_hash"] == content_hash
        and head["source_key"] == source_key
        and head["title"] == title
        and head["asset_kind"] == asset_kind
        and list(head["tags"]) == tags
        and head["excerpt"] == excerpt
    )


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256(":".join(parts).encode()).hexdigest()[:40]
    return f"{prefix}_{digest}"


__all__ = [
    "EVAL_EXPORT_PURPOSE",
    "HUMAN_REVIEW_PURPOSE",
    "PURPOSES",
    "RECALL_PURPOSE",
    "REMOTE_EMBEDDING_PURPOSE",
    "WRITEBACK_PURPOSE",
    "SourceObservation",
    "observe_source_revision",
    "security_generation",
    "set_source_grant",
    "tombstone_source",
]
