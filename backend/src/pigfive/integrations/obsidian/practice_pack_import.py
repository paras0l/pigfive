"""Install the bundled practice pack through the reading and asset delivery services."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.integrations.obsidian.learning_asset_service import insert_pending_asset
from pigfive.integrations.obsidian.learning_graph import (
    PRACTICE_ORIGIN,
    PRACTICE_TAG,
    RawRecord,
    SourceKind,
)
from pigfive.integrations.obsidian.learning_graph_practice import practice_history
from pigfive.integrations.obsidian.learning_graph_sources import PLUGIN_DATA, require_pairing
from pigfive.integrations.obsidian.vault_delivery_service import enqueue_vault_delivery
from pigfive.integrations.obsidian.wiki_paths import LEGACY_INBOX, WIKI_INBOX
from pigfive.materials.practice_reading import practice_material_values
from pigfive.persistence import tables

_EVENT = "practice_pack_published"


@dataclass(frozen=True, slots=True)
class PracticeImport:
    raw_count: int
    material_count: int
    asset_count: int
    materials_added: int
    assets_added: int


@dataclass(frozen=True, slots=True)
class _Note:
    asset_id: str
    kind: str
    title: str
    topic: str
    body: str
    records: tuple[RawRecord, ...]


async def read_published_practice(
    connection: AsyncConnection, learner_id: str, nickname: str
) -> list[RawRecord]:
    events = tables.personalized_material_events
    materials = tables.personalized_training_materials
    rows = list(
        await connection.scalars(
            sa.select(events.c.detail)
            .join(materials, materials.c.material_id == events.c.material_id)
            .where(materials.c.learner_id == learner_id, events.c.event_type == _EVENT)
        )
    )
    if not rows:
        return []
    start, zone = date.fromisoformat(rows[0]["start"]), ZoneInfo(rows[0]["timezone"])
    article_keys = {row["article_key"] for row in rows if row.get("origin") == PRACTICE_ORIGIN}
    return [
        replace(record, activity=False)
        for record in practice_history(learner_id, nickname, start, zone).records
        if record.article_key in article_keys
    ]


async def import_practice_pack(
    connection: AsyncConnection,
    *,
    vault: Path,
    nickname: str,
    start: date,
    zone: ZoneInfo,
) -> PracticeImport:
    """Install one version per learner, atomically and without replaying learner activity."""
    learner_id, binding = await require_pairing(connection, vault, nickname)
    await connection.execute(
        sa.select(
            sa.func.pg_advisory_xact_lock(sa.func.hashtext(f"{PRACTICE_ORIGIN}:{learner_id}"))
        )
    )
    history = practice_history(learner_id, nickname, start, zone)
    by_article: dict[str, list[RawRecord]] = defaultdict(list)
    for item in history.records:
        if item.article_key is None:
            raise ValueError(f"practice_pack_record_has_no_article:{item.source_id}")
        by_article[item.article_key].append(item)
    material_ids = {key: f"training_material_{_stable_id(learner_id, key)}" for key in by_article}
    notes_by_article = {key: _notes(learner_id, records) for key, records in by_article.items()}
    note_ids = {note.asset_id for notes in notes_by_article.values() for note in notes}
    source = {"origin": PRACTICE_ORIGIN, "start": start.isoformat(), "timezone": zone.key}
    events = tables.personalized_material_events
    material_rows = await connection.execute(
        sa.select(events.c.material_id, events.c.detail)
        .join(
            tables.personalized_training_materials,
            tables.personalized_training_materials.c.material_id == events.c.material_id,
        )
        .where(
            events.c.material_id.in_(material_ids.values()),
            events.c.event_type == _EVENT,
            tables.personalized_training_materials.c.learner_id == learner_id,
        )
    )
    previous = dict(material_rows.tuples().all())
    if any(
        any(detail.get(field) != value for field, value in source.items())
        for detail in previous.values()
    ):
        raise ValueError("该账号已有不同排程的同版本练习包。")
    assets = tables.learning_asset_index
    existing = set(
        await connection.scalars(
            sa.select(assets.c.asset_id).where(
                assets.c.learner_id == learner_id, assets.c.asset_id.in_(note_ids)
            )
        )
    )
    pending_notes = [
        note
        for notes in notes_by_article.values()
        for note in notes
        if note.asset_id not in existing
    ]
    if pending_notes:
        await _check_plugin_scope(connection, vault, binding, pending_notes)

    now = datetime.now(UTC)
    for key, records in by_article.items():
        (reading,) = (item for item in records if item.kind == SourceKind.ARTICLE)
        (mistake,) = (item for item in records if item.kind == SourceKind.ERROR)
        material_id = material_ids[key]
        notes = notes_by_article[key]
        for note in notes:
            if note.asset_id not in existing:
                await _queue_note(connection, learner_id, binding, note, reading, material_id, now)
        if material_id not in previous:
            asset_ids = [note.asset_id for note in notes]
            await connection.execute(
                tables.personalized_training_materials.insert().values(
                    **practice_material_values(
                        material_id=material_id,
                        learner_id=learner_id,
                        reading=reading,
                        mistake=mistake,
                        asset_ids=asset_ids,
                        now=now,
                    )
                )
            )
            await connection.execute(
                events.insert().values(
                    material_id=material_id,
                    event_type=_EVENT,
                    stage="ready",
                    message="已发布带原文证据的练习包材料",
                    detail={
                        **source,
                        "article_key": key,
                        "asset_ids": asset_ids,
                        "simulated_day": reading.occurred_at.date().isoformat(),
                    },
                    occurred_at=now,
                )
            )
    return PracticeImport(
        raw_count=len(history.records),
        material_count=len(material_ids),
        asset_count=len(note_ids),
        materials_added=len(material_ids) - len(previous),
        assets_added=len(pending_notes),
    )


def _stable_id(learner_id: str, name: str) -> str:
    return uuid5(NAMESPACE_URL, f"{PRACTICE_ORIGIN}/{learner_id}/{name}").hex


async def _check_plugin_scope(
    connection: AsyncConnection, vault: Path, binding: str, notes: list[_Note]
) -> None:
    config = json.loads((vault / PLUGIN_DATA).read_text(encoding="utf-8"))
    inbox = WIKI_INBOX if config.get("wikiMigrated") else LEGACY_INBOX
    folders = {
        token.strip().strip("/")
        for token in config.get("allowedFolders", inbox).split(",")
        if token.strip().strip("/")
    }
    tags = {token.strip().lstrip("#") for token in config.get("allowedTags", "").split(",")}
    if not any(folder == inbox or inbox.startswith(f"{folder}/") for folder in folders) and any(
        tags.isdisjoint({"pigfive", "binnagent", note.kind, PRACTICE_TAG, f"topic/{note.topic}"})
        for note in notes
    ):
        raise ValueError("Obsidian 插件的同步范围需要覆盖 Inbox 或练习包标签。")
    limit = min(int(config.get("maxNotes", 80)), 80)
    streams = tables.memory_source_streams
    approved = await connection.scalar(
        sa.select(sa.func.count())
        .select_from(streams)
        .where(
            streams.c.connection_id == binding,
            streams.c.in_scope.is_(True),
            streams.c.tombstoned_at.is_(None),
        )
    )
    if (approved or 0) + len(notes) > limit:
        raise ValueError("当前插件同步范围的剩余容量不足以接收练习包。")


async def _queue_note(
    connection: AsyncConnection,
    learner_id: str,
    binding: str,
    note: _Note,
    reading: RawRecord,
    material_id: str,
    now: datetime,
) -> None:
    await insert_pending_asset(
        connection,
        learner_id=learner_id,
        asset_id=note.asset_id,
        kind=note.kind,
        title=note.title,
        tags=[PRACTICE_TAG, f"topic/{note.topic}"],
        source_type="import",
        source_title=f"练习包 · {reading.title}",
        now=now,
    )
    await enqueue_vault_delivery(
        connection,
        message_id=uuid5(NAMESPACE_URL, f"{note.asset_id}/create"),
        learner_id=learner_id,
        asset_id=note.asset_id,
        plugin_connection_id=binding,
        payload={
            "asset_id": note.asset_id,
            "export_schema_version": "asset/v1",
            "operation": "CREATE",
            "initial_content": note.body,
            "source_origin": PRACTICE_ORIGIN,
            "material_id": material_id,
            "practice_record_ids": [record.source_id for record in note.records],
        },
        occurred_at=now,
    )


def _notes(learner_id: str, records: list[RawRecord]) -> tuple[_Note, _Note]:
    (reading,) = (item for item in records if item.kind == SourceKind.ARTICLE)
    (mistake,) = (item for item in records if item.kind == SourceKind.ERROR)
    words = tuple(item for item in records if item.kind == SourceKind.VOCABULARY)
    reviews = tuple(item for item in records if item.kind == SourceKind.REVIEW)
    preface = [f"模拟练习 · {reading.occurred_at.date()} · 《{reading.title}》"]
    sentences = re.split(r"(?<=[.!?])\s+", reading.text)
    vocab = [*preface, "", "## 词义与原句", ""]
    for item in words:
        pattern = re.compile(rf"\b{re.escape(item.title)}\b", re.IGNORECASE)
        example = next((sentence for sentence in sentences if pattern.search(sentence)), None)
        if example is None:
            raise ValueError(f"practice_pack_word_missing_in_passage:{item.source_id}")
        vocab.extend([f"- **{item.title}** · {item.payload['meaning']}", f"  > {example}"])
    phrases = [term for term, head in reading.payload["terms"] if head]
    if phrases:
        vocab.extend(["", "## 搭配", "", "、".join(phrases)])

    question = mistake.payload["question"]
    selected = mistake.payload["answer_event"]["selected_option_id"]
    correct = question["correct_answer"]
    options = {item["option_id"]: item["text"] for item in question["options"]}
    review = [
        *preface,
        "",
        "## 阅读订正",
        "",
        question["prompt"],
        "",
        f"- 模拟误选 {selected} · {options[selected]}",
        f"- 正确选项 {correct} · {options[correct]}",
        f"- {mistake.payload['correction']}",
        "",
        "## 原文证据",
        "",
        f"> {question['evidence_quote']}",
    ]
    if reviews:
        review.extend(
            [
                "",
                "## 复习安排",
                "",
                "、".join(item.occurred_at.date().isoformat() for item in reviews),
                "",
                reviews[0].text,
            ]
        )
    review.extend(["", "## 阅读原文", "", reading.text])
    return (
        _Note(
            f"asset_{_stable_id(learner_id, reading.source_id + '/vocabulary')}",
            "vocabulary",
            f"练习包词汇 · {reading.title}",
            "练习包词义与搭配",
            "\n".join(vocab),
            words,
        ),
        _Note(
            f"asset_{_stable_id(learner_id, reading.source_id + '/review')}",
            "exam_skill",
            f"练习包订正 · {reading.title}",
            "练习包阅读证据与订正",
            "\n".join(review),
            (reading, mistake, *reviews),
        ),
    )
