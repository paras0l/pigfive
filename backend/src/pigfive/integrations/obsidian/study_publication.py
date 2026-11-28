"""Publish a complete, locally searchable edition without running a model in the transaction."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import analyze_memory_text
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.grammar_ontology import load_grammar_catalog, resolve_construction_from_text

_REVIEW_COMMENT = re.compile(r"<!--\s*SR:.*?-->", re.DOTALL | re.IGNORECASE)
_KIND_TITLES = {
    "vocabulary": "词汇与搭配",
    "grammar": "语法",
    "reading_skill": "阅读技巧",
    "exam_skill": "应试策略",
    "writing_expression": "写作表达",
    "writing_skill": "写作技巧",
}


def study_blocks(text: str) -> list[tuple[int, str, str]]:
    """Exact source offsets in the authorized payload, including after ignored Markdown."""
    masked = _REVIEW_COMMENT.sub(lambda m: "\x00" * len(m[0]), text)
    result = []
    heading = ""
    in_frontmatter = masked.startswith("---\n") or masked.startswith("---\r\n")
    fence = ""
    offset = 0
    for line in masked.splitlines(keepends=True):
        start = offset
        offset += len(line)
        value = line.strip()
        if in_frontmatter:
            if start and value == "---":
                in_frontmatter = False
            continue
        if value.startswith(("```", "~~~")):
            delimiter = value[:3]
            if not fence or delimiter == fence:
                fence = "" if fence else delimiter
            continue
        if fence or not value:
            continue
        if value.startswith("#") and re.match(r"^#{1,6}\s", value):
            heading = value.lstrip("# ").strip()[:180]
            continue
        for segment in re.finditer(r"[^\x00\r\n]+", line):
            content = segment[0]
            for part in re.finditer(r"\S(?:.{0,698}\S)?(?=\s|$)|\S{1,700}", content):
                quote = part[0]
                result.append((start + segment.start() + part.start(), heading, quote))
    return result


def study_topic(tags: list[str], kind: str, concept: str | None) -> tuple[str, str]:
    custom = next(
        (
            tag.split("/", 1)[1].strip()
            for tag in tags
            if tag.startswith("topic/") and tag[6:].strip()
        ),
        "",
    )
    if custom:
        return "tag-" + sha256(custom.casefold().encode()).hexdigest()[:32], custom[:240]
    if concept:
        return concept, load_grammar_catalog().by_id(concept).title_zh
    return kind, _KIND_TITLES.get(kind, kind)


async def mark_topics_due(
    connection: AsyncConnection, learner_id: str, topic_keys: set[str]
) -> None:
    if not topic_keys:
        return
    now = datetime.now(UTC)
    await connection.execute(
        insert(tables.note_study_topics)
        .values(
            [
                {"learner_id": learner_id, "topic_key": key, "next_build_at": now}
                for key in sorted(topic_keys)
            ]
        )
        .on_conflict_do_update(
            index_elements=["learner_id", "topic_key"],
            set_={"next_build_at": now, "lease_id": None},
        )
    )


async def process_next_study_publication() -> bool:
    async with get_engine().begin() as connection:
        return await publish_next_revision(connection)


async def publish_next_revision(
    connection: AsyncConnection, *, learner_id: str | None = None
) -> bool:
    streams, revisions = tables.memory_source_streams, tables.memory_source_revisions
    grants, passages = tables.source_purpose_grants, tables.note_study_passages
    connections = tables.obsidian_sync_connections
    query = (
        sa.select(
            revisions,
            streams.c.retrievable_head_revision_id,
            streams.c.connection_id,
            streams.c.stable_document_id,
        )
        .select_from(
            streams.join(
                revisions, revisions.c.source_revision_id == streams.c.observed_head_revision_id
            )
            .join(grants, grants.c.source_stream_id == streams.c.source_stream_id)
            .join(connections, connections.c.connection_id == streams.c.connection_id)
        )
        .where(
            streams.c.provider == "obsidian_plugin",
            streams.c.tombstoned_at.is_(None),
            streams.c.in_scope.is_(True),
            connections.c.revoked_at.is_(None),
            grants.c.purpose == "recall_to_agent",
            grants.c.active,
            sa.or_(
                revisions.c.study_indexed_at.is_(None),
                streams.c.retrievable_head_revision_id.is_distinct_from(
                    revisions.c.source_revision_id
                ),
            ),
        )
        .order_by(revisions.c.observed_at, streams.c.source_stream_id)
        .limit(1)
        .with_for_update(of=streams, skip_locked=True)
    )
    if learner_id is not None:
        query = query.where(streams.c.learner_id == learner_id)
    row = (await connection.execute(query)).mappings().one_or_none()
    if row is None:
        return False
    rev = row["source_revision_id"]
    owner = row["learner_id"]
    previous = set(
        (
            await connection.execute(
                sa.select(
                    passages.c.topic_key,
                    passages.c.topic_title,
                    passages.c.heading,
                    passages.c.quote,
                    revisions.c.title,
                    revisions.c.source_key,
                )
                .join(revisions, revisions.c.source_revision_id == passages.c.source_revision_id)
                .where(passages.c.source_revision_id == row["retrievable_head_revision_id"])
            )
        )
        .tuples()
        .all()
    )
    current: set[tuple[str, str, str, str, str, str]] = set()
    asset = row["study_asset_id"]
    if not asset:
        ctx = tables.obsidian_learning_context
        asset = await connection.scalar(
            sa.select(ctx.c.asset_id)
            .where(
                ctx.c.learner_id == owner,
                ctx.c.connection_id == row["connection_id"],
                ctx.c.source_key == row["source_key"],
            )
            .limit(1)
        )
    asset = asset or row["stable_document_id"]
    records: list[dict[str, Any]] = []
    payload = row["study_body"] if row["study_body"] is not None else row["excerpt"]
    for start, heading, quote in study_blocks(payload):
        concept = resolve_construction_from_text(heading, row["title"], quote)
        key, label = study_topic(list(row["tags"]), row["asset_kind"], concept)
        analyzed = analyze_memory_text(
            " ".join((row["title"], heading, label, quote)), construction_id=concept
        )
        current.add((key, label, heading, quote, row["title"], row["source_key"]))
        records.append(
            dict(
                passage_id="passage_" + sha256(f"{rev}:{start}".encode()).hexdigest()[:40],
                source_revision_id=rev,
                learner_id=owner,
                asset_id=asset,
                topic_key=key,
                topic_title=label,
                quote=quote,
                start_offset=start,
                heading=heading,
                search_tokens=list(analyzed.tokens),
                search_vector=sa.func.to_tsvector("simple", analyzed.search_text),
            )
        )
    if records:
        # Bound parameters even for notes containing thousands of short lines.
        for offset in range(0, len(records), 300):
            await connection.execute(
                insert(passages).values(records[offset : offset + 300]).on_conflict_do_nothing()
            )
    now = datetime.now(UTC)
    await connection.execute(
        revisions.update()
        .where(revisions.c.source_revision_id == rev)
        .values(study_indexed_at=now, study_asset_id=asset)
    )
    await connection.execute(
        streams.update()
        .where(
            streams.c.source_stream_id == row["source_stream_id"],
            streams.c.observed_head_revision_id == rev,
        )
        .values(retrievable_head_revision_id=rev)
    )
    await mark_topics_due(connection, owner, {e[0] for e in previous.symmetric_difference(current)})
    return True


async def refresh_stream_topics(
    connection: AsyncConnection, learner_id: str, streams: list[str]
) -> None:
    revisions, passages = tables.memory_source_revisions, tables.note_study_passages
    keys = await connection.scalars(
        sa.select(passages.c.topic_key)
        .distinct()
        .join(revisions, revisions.c.source_revision_id == passages.c.source_revision_id)
        .where(revisions.c.learner_id == learner_id, revisions.c.source_stream_id.in_(streams))
    )
    await mark_topics_due(connection, learner_id, set(keys))


async def reconcile_plugin_scope(
    connection: AsyncConnection, learner_id: str, connection_id: str, document_ids: set[str]
) -> None:
    """Only a complete CAS-accepted inventory can remove or readmit a source."""
    streams, grants = tables.memory_source_streams, tables.source_purpose_grants
    included = streams.c.stable_document_id.in_(document_ids)
    changes = list(
        await connection.scalars(
            streams.update()
            .where(
                streams.c.learner_id == learner_id,
                streams.c.connection_id == connection_id,
                streams.c.provider == "obsidian_plugin",
                streams.c.tombstoned_at.is_(None),
                streams.c.in_scope.is_distinct_from(included),
            )
            .values(in_scope=included)
            .returning(streams.c.source_stream_id)
        )
    )
    if changes:
        await connection.execute(
            grants.update()
            .where(grants.c.source_stream_id.in_(changes), grants.c.purpose == "recall_to_agent")
            .values(version=grants.c.version + 1)
        )
        security = tables.learner_memory_security
        await connection.execute(
            security.update()
            .where(security.c.learner_id == learner_id)
            .values(generation=security.c.generation + 1, updated_at=datetime.now(UTC))
        )
        await refresh_stream_topics(connection, learner_id, changes)
