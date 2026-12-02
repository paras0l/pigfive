"""Obsidian-backed implementation of the BinnAgentX learner memory boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory import (
    MemoryAccessContext,
    MemoryCandidate,
    MemoryQuery,
    MemoryReceipt,
    MemoryRecord,
)
from pigfive.agent.memory.factual_memory_retrieval import (
    retrieve_factual_memories,
    revalidate_memory_packet,
    select_note_passages,
)
from pigfive.integrations.obsidian.vault_delivery_service import enqueue_vault_delivery
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

_PROJECT_KEY = "pigfive"
_PROVIDER = "obsidian"
_READ_TOOL = "obsidian.read_learning_context.v1"
_WRITE_TOOL = "obsidian.write_learning_note.v1"
_ASSET_KINDS = {
    "vocabulary",
    "grammar",
    "writing_expression",
    "reading_skill",
    "exam_skill",
    "writing_skill",
}


class ObsidianLearnerMemory:
    """Learner-scoped memory over approved excerpts and the plugin export queue."""

    async def operation_enabled(self, tool_name: str) -> bool:
        async with get_engine().connect() as connection:
            return await self._enabled(connection, tool_name)

    async def recall(
        self,
        context: MemoryAccessContext,
        query: MemoryQuery,
        *,
        connection: AsyncConnection | None = None,
    ) -> tuple[MemoryRecord, ...]:
        if connection is None:
            async with get_engine().begin() as transaction:
                return await self.recall(context, query, connection=transaction)
        if not await self._enabled(connection, _READ_TOOL):
            return ()
        packet = await retrieve_factual_memories(
            connection,
            learner_id=context.learner_id,
            invocation_key=context.invocation_key,
            query_text=query.text,
            preferred_construction=query.preferred_construction,
            include_notes=context.agent_name == "personalized_reading.generate",
            kinds=query.kinds,
            recently_used_ids=query.recently_used_memory_ids,
            limit=query.limit,
        )
        selected = await revalidate_memory_packet(connection, packet)
        records = tuple(
            MemoryRecord(
                memory_id=item.assertion_version_id,
                asset_id=item.asset_id,
                provider=_PROVIDER,
                kind=item.kind,
                title=item.title,
                content=item.claim[:900],
                tags=(),
                source_key=item.source_key,
                updated_at=item.updated_at,
            )
            for item in selected
        )
        await self._audit(
            context,
            operation="recall",
            memory_ids=[record.memory_id for record in records],
            query_hash=sha256(query.text.encode("utf-8")).hexdigest(),
            connection=connection,
        )
        return records

    async def recall_note_passages(
        self, connection: AsyncConnection, context: MemoryAccessContext, passage_ids: list[str]
    ) -> list[str]:
        if not await self._enabled(connection, _READ_TOOL):
            raise PermissionError("agent_memory_read_disabled")
        selected = await select_note_passages(
            connection,
            learner_id=context.learner_id,
            invocation_key=context.invocation_key,
            passage_ids=passage_ids,
        )
        ids = [item.assertion_version_id for item in selected]
        if ids:
            await self._audit(
                context, operation="recall", memory_ids=ids, query_hash=None, connection=connection
            )
        return ids

    async def remember(
        self, context: MemoryAccessContext, candidate: MemoryCandidate
    ) -> MemoryReceipt:
        if candidate.kind not in _ASSET_KINDS:
            raise ValueError("asset_kind_invalid")
        now = datetime.now(UTC)
        asset_id = f"asset_{uuid4().hex}"
        async with get_engine().begin() as connection:
            if not await self._enabled(connection, _WRITE_TOOL):
                raise PermissionError("agent_memory_write_disabled")
            replay = await connection.scalar(
                sa.select(tables.outbox_messages.c.aggregate_id)
                .join(
                    tables.learning_asset_index,
                    tables.learning_asset_index.c.asset_id == tables.outbox_messages.c.aggregate_id,
                )
                .where(
                    tables.outbox_messages.c.topic == "asset_export_requested",
                    tables.outbox_messages.c.payload["agent_invocation_key"].astext
                    == context.invocation_key,
                    tables.learning_asset_index.c.learner_id == context.learner_id,
                )
            )
            if replay is not None:
                row = (
                    (
                        await connection.execute(
                            sa.select(tables.learning_asset_index).where(
                                tables.learning_asset_index.c.asset_id == replay,
                                tables.learning_asset_index.c.learner_id == context.learner_id,
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                receipt = MemoryReceipt(
                    memory_id=str(row["asset_id"]),
                    provider=_PROVIDER,
                    sync_status=str(row["sync_status"]),
                    document_uri=row["document_uri"],
                )
                await self._audit(
                    context,
                    operation="remember",
                    memory_ids=[receipt.memory_id],
                    query_hash=None,
                )
                return receipt
            await connection.execute(
                tables.learning_asset_index.insert().values(
                    asset_id=asset_id,
                    learner_id=context.learner_id,
                    asset_kind=candidate.kind,
                    display_title=candidate.title,
                    tag_index=list(candidate.tags),
                    source_type="agent_memory",
                    source_title=candidate.source_title,
                    source_task_id=context.task_id,
                    source_annotation_id=None,
                    source_intervention_id=None,
                    vault_provider=_PROVIDER,
                    vault_id=get_settings().obsidian_vault_name,
                    document_id=None,
                    relative_path=None,
                    document_uri=None,
                    content_hash=None,
                    document_updated_at=None,
                    evidence_status="pending_validation",
                    evidence_count=0,
                    last_verified_at=None,
                    next_review_at=None,
                    starred=False,
                    sync_status="pending_export",
                    sync_error_code=None,
                    indexed_at=None,
                    created_at=now,
                    updated_at=now,
                    version=1,
                )
            )
            await enqueue_vault_delivery(
                connection,
                message_id=uuid4(),
                learner_id=context.learner_id,
                asset_id=asset_id,
                payload={
                    "asset_id": asset_id,
                    "export_schema_version": "asset/v1",
                    "operation": "CREATE",
                    "initial_content": candidate.content,
                    "agent_invocation_key": context.invocation_key,
                    "memory_provider": _PROVIDER,
                },
                occurred_at=now,
            )
        await self._audit(
            context,
            operation="remember",
            memory_ids=[asset_id],
            query_hash=None,
        )
        return MemoryReceipt(
            memory_id=asset_id,
            provider=_PROVIDER,
            sync_status="pending_export",
            document_uri=None,
        )

    @staticmethod
    async def _enabled(connection: AsyncConnection, tool_name: str) -> bool:
        enabled = await connection.scalar(
            sa.select(tables.control_tool_policies.c.enabled).where(
                tables.control_tool_policies.c.project_key == _PROJECT_KEY,
                tables.control_tool_policies.c.tool_name == tool_name,
            )
        )
        return True if enabled is None else bool(enabled)

    @staticmethod
    async def _audit(
        context: MemoryAccessContext,
        *,
        operation: str,
        memory_ids: list[str],
        query_hash: str | None,
        connection: AsyncConnection | None = None,
    ) -> None:
        statement = (
            pg_insert(tables.agent_memory_events)
            .values(
                event_id=uuid4(),
                project_key=_PROJECT_KEY,
                learner_id=context.learner_id,
                agent_name=context.agent_name,
                operation=operation,
                provider=_PROVIDER,
                invocation_key=context.invocation_key,
                workflow_run_id=context.workflow_run_id,
                task_id=context.task_id,
                query_hash=query_hash,
                memory_ids=memory_ids,
                created_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["project_key", "invocation_key", "operation"])
        )
        if connection is not None:
            await connection.execute(statement)
        else:
            async with get_engine().begin() as transaction:
                await transaction.execute(statement)


obsidian_memory = ObsidianLearnerMemory()
