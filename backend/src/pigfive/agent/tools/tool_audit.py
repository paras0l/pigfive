"""Transactional SQLAlchemy adapter for final application-tool audit records."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.tools import ToolContext
from pigfive.persistence import tables


class SqlAlchemyToolAuditPort:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def record_tool_result(
        self,
        *,
        context: ToolContext,
        tool_name: str,
        status: str,
        reason_codes: tuple[str, ...],
        version_before: int | None,
        version_after: int | None,
    ) -> str:
        audit_event_id = (
            f"audit_tool_{sha256(context.invocation_key.encode()).hexdigest()[:32]}"
            if context.invocation_key
            else f"audit_event_{uuid4().hex}"
        )
        target_version = version_after or version_before
        if target_version is None:
            target_version = context.expected_run_version or context.expected_task_version or 1
        await self._connection.execute(
            pg_insert(tables.audit_events)
            .values(
                audit_event_id=audit_event_id,
                workflow_run_id=context.workflow_run_id,
                invocation_key=context.invocation_key,
                actor_type=context.actor_type.value,
                action=f"tool.{tool_name}",
                reason_code=reason_codes[0] if reason_codes else status,
                target_version=target_version,
                created_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["audit_event_id"])
        )
        return audit_event_id
