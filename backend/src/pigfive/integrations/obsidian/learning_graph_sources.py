"""Read learning history for the account paired with this local Obsidian vault."""

# ruff: noqa: RUF001

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.integrations.obsidian.learning_graph import (
    PRACTICE_ORIGIN,
    PRACTICE_TAG,
    RawRecord,
    SourceKind,
)
from pigfive.materials import personalized_reading_content as personalized
from pigfive.persistence.database import get_engine
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenges import GRAMMAR_MISTAKE_EVENT

PLUGIN_DATA = Path(".obsidian/plugins/pigfive-learning-sync/data.json")


@dataclass(frozen=True, slots=True)
class History:
    learner_id: str
    nickname: str
    records: list[RawRecord]
    warnings: list[str]
    simulated: bool = False


async def require_pairing(
    connection: AsyncConnection, vault: Path, expected_nickname: str
) -> tuple[str, str]:
    settings = json.loads((vault / PLUGIN_DATA).read_text(encoding="utf-8"))
    connection_id, secret = settings.get("connectionId"), settings.get("syncSecret")
    if not connection_id or not secret:
        raise ValueError("这个 Vault 尚未配对 PigFive Learning Sync。")
    paired = (
        (
            await connection.execute(
                sa.text("""
            SELECT l.learner_id, l.nickname, b.secret_hash
            FROM obsidian_sync_connections b JOIN learners l USING (learner_id)
            WHERE b.connection_id = :binding AND b.revoked_at IS NULL
        """),
                {"binding": connection_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if (
        paired is None
        or paired.nickname != expected_nickname
        or not hmac.compare_digest(paired.secret_hash, sha256(secret.encode()).hexdigest())
    ):
        raise ValueError("配对凭据无效，或这个 Vault 绑定了另一位学习者。")
    return str(paired.learner_id), str(connection_id)


async def read_history(vault: Path, expected_nickname: str) -> History:
    async with get_engine().connect() as connection:
        await connection.execute(
            sa.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        )
        learner_id, connection_id = await require_pairing(connection, vault, expected_nickname)
        records, warnings = await read_business_records(connection, learner_id)
        notes, note_warnings = await _read_notes(connection, learner_id, connection_id, vault)
        records.extend(notes)
    return History(
        learner_id,
        expected_nickname,
        sorted(records, key=lambda record: (record.occurred_at, record.kind, record.id)),
        sorted(set(warnings + note_warnings)),
    )


async def read_business_records(
    connection: AsyncConnection, learner_id: str
) -> tuple[list[RawRecord], list[str]]:
    records, warnings = await _read_task_history(connection, learner_id)
    records.extend(await _read_captures(connection, learner_id))
    records.extend(await _read_vocabulary(connection, learner_id))
    return records, warnings


async def _read_task_history(
    connection: AsyncConnection, learner_id: str
) -> tuple[list[RawRecord], list[str]]:
    params = {"learner": learner_id}
    snapshots = (
        await connection.execute(
            sa.text("""
        SELECT snapshot_id, payload, created_at FROM reading_evidence_snapshots
        WHERE learner_id = :learner ORDER BY created_at, snapshot_id
    """),
            params,
        )
    ).mappings()
    attempts = (
        await connection.execute(
            sa.text("""
        SELECT a.* FROM attempt_versions a JOIN learning_tasks t USING (task_id)
        JOIN workflow_runs r USING (workflow_run_id) WHERE r.learner_id = :learner
    """),
            params,
        )
    ).mappings()
    attempt_rows = {row.attempt_version_id: dict(row) for row in attempts}
    warnings: list[str] = []
    records: list[RawRecord] = []
    materials: dict[tuple[str, str], dict[str, Any] | None] = {}
    for row in snapshots:
        snapshot = row.payload
        version = snapshot["content_version_id"]
        digest = snapshot["evidence_ref"].get("content_hash")
        key = (version, digest)
        if key not in materials:
            materials[key] = await _article(connection, learner_id, version, digest)
        article = materials[key]
        records.append(
            RawRecord(
                SourceKind.ARTICLE,
                row.snapshot_id,
                str(article["title"]) if article else version,
                "\n\n".join(p["text"] for p in article["paragraphs"]) if article else "",
                row.created_at,
                "reading_evidence_snapshots",
                {"snapshot": snapshot, "paragraphs": article["paragraphs"] if article else []},
                article_key=version if article else None,
            )
        )
        if article is None:
            warnings.append(f"材料 {version} 的存档版本不可用，已保留阅读快照。")
            continue
        records.extend(_reading_errors(article, snapshot, attempt_rows))

    annotations = (
        await connection.execute(
            sa.text("""
        SELECT a.* FROM task_annotations a JOIN learning_tasks t USING (task_id)
        JOIN workflow_runs r USING (workflow_run_id) WHERE r.learner_id = :learner
    """),
            params,
        )
    ).mappings()
    records.extend(
        RawRecord(
            SourceKind.ANNOTATION,
            row.annotation_id,
            row.text_quote,
            row.text_quote,
            row.created_at,
            "task_annotations",
            dict(row),
            article_key=row.content_version_id,
        )
        for row in annotations
    )

    mistakes = (
        await connection.execute(
            sa.text("""
        SELECT e.* FROM domain_events e JOIN learning_tasks t ON t.task_id = e.aggregate_id
        JOIN workflow_runs r USING (workflow_run_id)
        WHERE r.learner_id = :learner AND e.event_type = :event_type
    """),
            {**params, "event_type": GRAMMAR_MISTAKE_EVENT},
        )
    ).mappings()
    for row in mistakes:
        mistake = row.payload
        challenge = mistake["challenge"]
        records.append(
            RawRecord(
                SourceKind.ERROR,
                row.event_id,
                challenge["prompt"],
                mistake["submission"],
                row.occurred_at,
                GRAMMAR_MISTAKE_EVENT,
                dict(row),
                article_key=mistake["content_version_id"],
            )
        )

    # A stored annotation or wrong submission proves the learner interacted
    # with this version even if the reading task has no completion snapshot.
    archived = {record.article_key for record in records if record.kind is SourceKind.ARTICLE}
    for record in sorted(records, key=lambda item: item.occurred_at):
        if record.article_key is None or record.article_key in archived:
            continue
        task_id = record.payload.get("task_id") or record.payload.get("aggregate_id")
        if not task_id:
            continue
        assignment = (
            (
                await connection.execute(
                    sa.text("""
                    SELECT m.* FROM task_material_assignments m
                    JOIN learning_tasks t USING (task_id)
                    JOIN workflow_runs r USING (workflow_run_id)
                    WHERE r.learner_id = :learner AND m.task_id = :task
                      AND m.content_version_id = :version AND m.assigned_at <= :activity_at
                    ORDER BY m.ordinal DESC LIMIT 1
                """),
                    {
                        **params,
                        "task": task_id,
                        "version": record.article_key,
                        "activity_at": record.occurred_at,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if assignment is None:
            continue
        article = await _article(
            connection, learner_id, record.article_key, assignment.content_hash
        )
        if article is None:
            warnings.append(f"材料 {record.article_key} 的互动版本无法恢复。")
            continue
        records.append(
            RawRecord(
                SourceKind.ARTICLE,
                assignment.assignment_id,
                article["title"],
                "\n\n".join(p["text"] for p in article["paragraphs"]),
                record.occurred_at,
                "task_material_assignments",
                {
                    "paragraphs": article["paragraphs"],
                    "assignment": dict(assignment),
                    "activity_source_id": record.source_id,
                },
                article_key=record.article_key,
                activity=False,
            )
        )
        archived.add(record.article_key)

    legacy_failures = await connection.scalar(
        sa.text("""
        SELECT count(*) FROM grammar_learning_evidence g
        WHERE g.learner_id = :learner AND g.evidence_kind = 'attempt_failed'
        AND NOT EXISTS (SELECT 1 FROM domain_events e WHERE e.aggregate_id = g.task_id
                        AND e.event_type = :event_type)
    """),
        {**params, "event_type": GRAMMAR_MISTAKE_EVENT},
    )
    if legacy_failures:
        warnings.append(f"{legacy_failures} 条旧语法失败事件只有计数，无法恢复原始作答。")
    return records, warnings


async def _article(
    connection: AsyncConnection, learner_id: str, version: str, digest: str | None
) -> dict[str, Any] | None:
    try:
        if personalized.is_personalized_content(version):
            row = await personalized.owned_material_row(connection, learner_id, version)
            if row is None or personalized.material_ref(row).content_hash != digest:
                return None
            return personalized.learner_item(row)
        catalog = LocalContentCatalog()
        if catalog.material_by_version(version).content_hash != digest:
            return None
        return catalog.learner_item(version)
    except DomainError:
        return None


def _reading_errors(
    article: dict[str, Any], snapshot: dict[str, Any], attempts: dict[str, dict[str, Any]]
) -> list[RawRecord]:
    frozen_question = snapshot["question"]
    questions = article.get("question_bank") or [article.get("main_question")]
    question = next(
        (
            item
            for item in questions
            if isinstance(item, dict)
            and item.get("question_id") == frozen_question["question_artifact_id"]
        ),
        None,
    )
    if question is None or question.get("correct_answer") != frozen_question["correct_option_id"]:
        return []
    options = {option["option_id"]: option["text"] for option in question["options"]}
    correct = question["correct_answer"]
    if correct not in options:
        return []
    errors: list[RawRecord] = []
    for event in snapshot.get("answer_events", []):
        selected = event["selected_option_id"]
        if selected not in options or selected == correct:
            continue
        attempt = attempts.get(event["attempt_version_id"])
        if attempt is not None and attempt["task_id"] != snapshot["task_id"]:
            attempt = None
        errors.append(
            RawRecord(
                SourceKind.ERROR,
                event["attempt_version_id"],
                question["prompt"],
                attempt["text"] if attempt else selected,
                datetime.fromisoformat(event["occurred_at"]),
                "reading_evidence_snapshots",
                {
                    "snapshot_id": snapshot["snapshot_id"],
                    "question": question,
                    "answer_event": event,
                    "original_attempt": attempt,
                },
                article_key=snapshot["content_version_id"],
            )
        )
    return errors


async def _read_captures(connection: AsyncConnection, learner_id: str) -> list[RawRecord]:
    rows = (
        await connection.execute(
            sa.text("""
        SELECT s.source_record_id, s.captured_at, s.content_hash, p.content, a.display_title,
               a.asset_kind, a.source_type, a.source_task_id, a.source_annotation_id
        FROM knowledge_source_records s JOIN knowledge_source_payloads p USING (source_record_id)
        JOIN learning_asset_index a ON s.source_key = 'asset:' || a.asset_id
                                   AND s.learner_id = a.learner_id
        JOIN memory_source_streams m ON m.learner_id = a.learner_id
                                    AND m.stable_document_id = a.asset_id
                                    AND m.provider = 'learning_asset_capture'
        JOIN source_purpose_grants g ON g.source_stream_id = m.source_stream_id
        WHERE s.learner_id = :learner AND s.provider = 'learning_asset_capture'
          AND m.in_scope AND m.tombstoned_at IS NULL
          AND g.learner_id = m.learner_id AND g.purpose = 'recall_to_agent' AND g.active
    """),
            {"learner": learner_id},
        )
    ).mappings()
    return [
        RawRecord(
            SourceKind.CAPTURE,
            row.source_record_id,
            row.display_title,
            row.content,
            row.captured_at,
            "knowledge_source_payloads",
            {key: value for key, value in row.items() if key != "content"},
            activity=row.source_annotation_id is None,
        )
        for row in rows
    ]


async def _read_vocabulary(connection: AsyncConnection, learner_id: str) -> list[RawRecord]:
    rows = (
        await connection.execute(
            sa.text("""
        SELECT dictionary_version, word_sequence, headword, learning_count,
               first_learned_at, last_learned_at
        FROM learner_vocabulary_states WHERE learner_id = :learner
    """),
            {"learner": learner_id},
        )
    ).mappings()
    return [
        RawRecord(
            SourceKind.VOCABULARY,
            f"{row.dictionary_version}:{row.word_sequence}",
            row.headword,
            row.headword,
            row.first_learned_at,
            "learner_vocabulary_states",
            dict(row),
        )
        for row in rows
    ]


async def approved_note_rows(
    connection: AsyncConnection, learner_id: str, connection_id: str
) -> list[sa.RowMapping]:
    return list(
        (
            await connection.execute(
                sa.text("""
        SELECT r.source_revision_id, r.source_key, r.title, r.asset_kind, r.tags,
               r.content_hash, r.source_modified_at, r.excerpt, r.study_body, r.study_asset_id
        FROM memory_source_streams m
        JOIN memory_source_revisions r ON r.source_revision_id = m.observed_head_revision_id
        JOIN source_purpose_grants g ON g.source_stream_id = m.source_stream_id
        WHERE m.learner_id = :learner AND m.connection_id = :binding
          AND m.provider = 'obsidian_plugin' AND m.in_scope AND m.tombstoned_at IS NULL
          AND r.revision_status = 'OBSERVED' AND g.learner_id = m.learner_id
          AND g.purpose = 'recall_to_agent' AND g.active
    """),
                {"learner": learner_id, "binding": connection_id},
            )
        ).mappings()
    )


async def _read_notes(
    connection: AsyncConnection, learner_id: str, connection_id: str, vault: Path
) -> tuple[list[RawRecord], list[str]]:
    rows = await approved_note_rows(connection, learner_id, connection_id)
    records: list[RawRecord] = []
    warnings: list[str] = []
    for row in rows:
        relative = PurePosixPath(row.source_key)
        path = (vault / relative).resolve()
        if not path.is_relative_to(vault) or relative.suffix.lower() != ".md":
            continue
        try:
            body = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeError):
            warnings.append(f"无法读取已同步笔记 {row.source_key}。")
            continue
        if sha256(body.encode()).hexdigest() != row.content_hash:
            warnings.append(f"笔记 {row.source_key} 有待同步的改动。")
            continue
        records.append(
            RawRecord(
                SourceKind.NOTE,
                row.source_revision_id,
                row.title,
                body,
                row.source_modified_at,
                PRACTICE_ORIGIN if PRACTICE_TAG in row.tags else "obsidian_plugin",
                {key: value for key, value in row.items() if key not in {"study_body", "excerpt"}},
                activity=False,
            )
        )
    return records, warnings
