"""Persist learner-owned asset index entries and their sources."""

import json
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.memory_text_analysis import analyze_memory_text
from pigfive.integrations.obsidian.source_revision_service import observe_source_revision
from pigfive.integrations.obsidian.study_publication import KIND_TITLES
from pigfive.integrations.obsidian.vault_delivery_service import enqueue_vault_delivery
from pigfive.persistence import tables
from pigfive.reading.vocabulary_import import VOCABULARY_IMPORT_SOURCE, unique_vocabulary_words
from pigfive.settings import get_settings


async def insert_pending_asset(
    connection: AsyncConnection,
    *,
    learner_id: str,
    asset_id: str,
    kind: str,
    title: str,
    tags: list[str],
    source_type: str,
    source_title: str | None,
    now: datetime,
    source_task_id: str | None = None,
    source_annotation_id: str | None = None,
    source_intervention_id: str | None = None,
    next_review_at: datetime | None = None,
    ignore_existing: bool = False,
) -> bool:
    assets = tables.learning_asset_index
    insert = pg_insert(assets).values(
        asset_id=asset_id,
        learner_id=learner_id,
        asset_kind=kind,
        display_title=title,
        tag_index=tags,
        source_type=source_type,
        source_title=source_title,
        source_task_id=source_task_id,
        source_annotation_id=source_annotation_id,
        source_intervention_id=source_intervention_id,
        vault_provider="obsidian",
        vault_id=get_settings().obsidian_vault_name,
        evidence_status="pending_validation",
        evidence_count=0,
        next_review_at=next_review_at,
        starred=False,
        sync_status="pending_export",
        created_at=now,
        updated_at=now,
        version=1,
    )
    if ignore_existing:
        insert = insert.on_conflict_do_nothing(index_elements=[assets.c.asset_id])
    return await connection.scalar(insert.returning(assets.c.asset_id)) is not None


async def save_task_asset_snapshot(
    connection: AsyncConnection,
    *,
    learner_id: str,
    task_id: str,
    snapshot_key: str,
    label: Literal["整句精读", "随时记"],
    source_title: str | None,
    content: str,
    now: datetime,
    title_detail: str | None = None,
) -> str:
    """Archive Markdown as authored and enqueue its first export in the same transaction."""
    identity = json.dumps([learner_id, task_id, snapshot_key, content], ensure_ascii=False)
    asset_id = f"asset_{sha256(identity.encode()).hexdigest()}"
    detail = " ".join((title_detail or source_title or "").split())
    title = f"{label} · {detail}" if detail else label
    inserted = await insert_pending_asset(
        connection,
        learner_id=learner_id,
        asset_id=asset_id,
        kind="reading_skill",
        title=title[:240],
        tags=[label],
        source_type="task",
        source_title=source_title[:240] if source_title else None,
        source_task_id=task_id,
        now=now,
        ignore_existing=True,
    )
    if inserted:
        await enqueue_vault_delivery(
            connection,
            message_id=uuid4(),
            learner_id=learner_id,
            asset_id=asset_id,
            payload={
                "asset_id": asset_id,
                "export_schema_version": "asset/v1",
                "operation": "CREATE",
                "initial_content": content,
            },
            occurred_at=now,
        )
    return asset_id


async def import_vocabulary_assets(
    connection: AsyncConnection,
    *,
    learner_id: str,
    words: list[str],
    now: datetime,
) -> list[sa.RowMapping]:
    """Store each new word and make it recallable without waiting on Vault sync."""
    import_key = f"vocabulary-import:{learner_id}"
    await connection.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(import_key, 0)))
    )
    by_id = {
        f"asset_word_{sha256(f'{import_key}:{word.casefold()}'.encode()).hexdigest()}": word
        for word in unique_vocabulary_words(words)
    }
    assets = tables.learning_asset_index
    existing = set(
        await connection.scalars(
            sa.select(assets.c.asset_id).where(
                assets.c.learner_id == learner_id, assets.c.asset_id.in_(by_id)
            )
        )
    )
    added = {asset_id: word for asset_id, word in by_id.items() if asset_id not in existing}
    if not added:
        return []
    for asset_id, word in added.items():
        await insert_pending_asset(
            connection,
            learner_id=learner_id,
            asset_id=asset_id,
            kind="vocabulary",
            title=word,
            tags=[],
            source_type=VOCABULARY_IMPORT_SOURCE,
            source_title="批量导入单词",
            next_review_at=now,
            now=now,
        )
        await enqueue_vault_delivery(
            connection,
            message_id=uuid4(),
            learner_id=learner_id,
            asset_id=asset_id,
            payload={
                "asset_id": asset_id,
                "export_schema_version": "asset/v1",
                "operation": "CREATE",
            },
            occurred_at=now,
        )
    await _publish_vocabulary_source(connection, learner_id, added, now)
    rows = (
        await connection.execute(
            sa.select(assets).where(assets.c.learner_id == learner_id, assets.c.asset_id.in_(added))
        )
    ).mappings()
    rows_by_id = {row["asset_id"]: row for row in rows}
    return [rows_by_id[asset_id] for asset_id in added]


async def _publish_vocabulary_source(
    connection: AsyncConnection,
    learner_id: str,
    words_by_asset: dict[str, str],
    now: datetime,
) -> None:
    # Publish only confirmed words. The pasted notes are transient extraction input.
    text = "\n".join(words_by_asset.values())
    document_id = f"word_list_{uuid4().hex}"
    source = await observe_source_revision(
        connection,
        learner_id=learner_id,
        provider=VOCABULARY_IMPORT_SOURCE,
        connection_id=None,
        stable_document_id=document_id,
        base_content_hash=None,
        content_hash=sha256(text.encode()).hexdigest(),
        source_key=f"vocabulary-import:{document_id}",
        title="批量导入单词",
        asset_kind="vocabulary",
        tags=[],
        excerpt=text,
        source_modified_at=now,
        observed_at=now,
    )
    records = []
    offset = 0
    for asset_id, word in words_by_asset.items():
        analyzed = analyze_memory_text(word)
        records.append(
            {
                "passage_id": f"passage_{asset_id}",
                "source_revision_id": source.source_revision_id,
                "learner_id": learner_id,
                "asset_id": asset_id,
                "topic_key": "vocabulary",
                "topic_title": KIND_TITLES["vocabulary"],
                "quote": word,
                "start_offset": offset,
                "heading": "",
                "search_tokens": list(analyzed.tokens),
                "search_vector": sa.func.to_tsvector("simple", analyzed.search_text),
            }
        )
        offset += len(word) + 1
    await connection.execute(tables.note_study_passages.insert().values(records))
    revisions = tables.memory_source_revisions
    await connection.execute(
        revisions.update()
        .where(revisions.c.source_revision_id == source.source_revision_id)
        .values(study_indexed_at=now)
    )
    streams = tables.memory_source_streams
    await connection.execute(
        streams.update()
        .where(streams.c.source_stream_id == source.source_stream_id)
        .values(retrievable_head_revision_id=source.source_revision_id)
    )
