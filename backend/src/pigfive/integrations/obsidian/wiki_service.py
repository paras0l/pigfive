"""Compile the Wiki edition belonging to an authenticated Obsidian binding."""

import json
from collections import OrderedDict
from dataclasses import asdict
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.integrations.obsidian.learning_graph import (
    PRACTICE_ORIGIN,
    PRACTICE_TAG,
    RawRecord,
    SourceKind,
)
from pigfive.integrations.obsidian.learning_graph_extract import (
    EXTRACTION_VERSION,
    Extraction,
    compile_graph,
)
from pigfive.integrations.obsidian.learning_graph_sources import (
    History,
    approved_note_rows,
    read_business_records,
)
from pigfive.integrations.obsidian.learning_graph_vault import render_vault
from pigfive.integrations.obsidian.practice_pack_import import read_published_practice
from pigfive.persistence import tables
from pigfive.settings import get_settings

_CACHES: OrderedDict[str, dict[str, Extraction]] = OrderedDict()
_MODEL_BUDGET_SECONDS = 50


class WikiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    known_source_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    enrich: bool = False
    timezone: str = Field(max_length=100)

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("invalid_timezone") from exc
        return value


class WikiEdition(BaseModel):
    source_digest: str
    files: dict[str, str] | None = None


async def read_wiki_history(
    connection: AsyncConnection, learner_id: str, connection_id: str
) -> History:
    nickname = (
        await connection.scalar(
            sa.select(tables.learners.c.nickname).where(tables.learners.c.learner_id == learner_id)
        )
        or "学习者"
    )
    records, warnings = await read_business_records(connection, learner_id)
    records.extend(await read_published_practice(connection, learner_id, nickname))
    for row in await approved_note_rows(connection, learner_id, connection_id):
        full = row.study_body is not None
        records.append(
            RawRecord(
                SourceKind.NOTE,
                row.source_revision_id,
                row.title,
                row.study_body if full else row.excerpt,
                row.source_modified_at,
                PRACTICE_ORIGIN if PRACTICE_TAG in row.tags else "obsidian_plugin",
                {
                    "asset_kind": row.asset_kind,
                    "source_key": row.source_key,
                    "content_hash": row.content_hash,
                    "visibility": "已授权正文" if full else "已授权摘录",
                },
                activity=False,
            )
        )
    return History(
        learner_id,
        nickname,
        sorted(records, key=lambda record: (record.occurred_at, record.kind, record.id)),
        sorted(set(warnings)),
    )


async def compile_wiki_edition(
    history: History, connection_id: str, request: WikiRequest
) -> WikiEdition:
    settings = get_settings()
    model = settings.ollama_chat_model if settings.model_adapter == "ollama" else None
    digest = sha256(
        json.dumps(
            [EXTRACTION_VERSION, "wiki/v1", request.timezone, model, asdict(history)],
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    if not request.enrich and digest == request.known_source_digest:
        return WikiEdition(source_digest=digest)

    compiled = await compile_graph(
        history.records,
        cache=_CACHES.get(connection_id, {}),
        ollama_url=settings.ollama_base_url if model else None,
        model=model or "rules",
        timeout=_MODEL_BUDGET_SECONDS,
        model_budget_seconds=_MODEL_BUDGET_SECONDS if request.enrich else 0,
        enrich_practice=False,
    )
    _CACHES[connection_id] = compiled.cache
    _CACHES.move_to_end(connection_id)
    while len(_CACHES) > 8:
        _CACHES.popitem(last=False)
    files, _ = render_vault(history, compiled, ZoneInfo(request.timezone), model, plugin=True)
    return WikiEdition(source_digest=digest, files=files)
