"""Database-backed Tool availability policy for multi-process execution."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables

_PROJECT_KEY = "pigfive"


class SqlAlchemyToolPolicyPort:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    async def is_enabled(self, *, tool_name: str) -> bool:
        enabled, _ = await self.state(tool_name=tool_name)
        return enabled

    async def state(self, *, tool_name: str) -> tuple[bool, int]:
        policies = tables.control_tool_policies.c
        row = (
            await self._connection.execute(
                sa.select(policies.enabled, policies.version).where(
                    policies.project_key == _PROJECT_KEY,
                    policies.tool_name == tool_name,
                )
            )
        ).one_or_none()
        return (True, 0) if row is None else (row.enabled, row.version)
