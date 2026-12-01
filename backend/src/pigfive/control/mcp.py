"""MCP availability, conversion tests, and recent learner calls."""

from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel

from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.control.agent import ToolPolicyView
from pigfive.integrations.markmap_mcp import (
    MARKMAP_MCP_TOOL,
    MARKMAP_POLICY_KEY,
    MARKMAP_SERVER_ID,
    MarkmapUnavailable,
    markmap_installation_issue,
    render_markmap,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

router = APIRouter(tags=["control-mcp"])


class McpInvocationView(BaseModel):
    invocation_id: str
    occurred_at: datetime
    reason: str


class McpServerView(ToolPolicyView):
    server_id: str
    name: str
    transport: str
    tool: str
    policy_key: str
    installation_issue: str | None
    recent_invocations: list[McpInvocationView]


class McpTestView(BaseModel):
    ok: bool
    reason: str | None
    elapsed_ms: int


@router.get("/v1/mcp")
async def mcp_servers() -> list[McpServerView]:
    audit = tables.audit_events.c
    async with get_engine().connect() as connection:
        enabled, version = await SqlAlchemyToolPolicyPort(connection).state(
            tool_name=MARKMAP_POLICY_KEY
        )
        rows = (
            await connection.execute(
                sa.select(audit.audit_event_id, audit.reason_code, audit.created_at)
                .where(audit.action == MARKMAP_POLICY_KEY, audit.actor_type == "learner")
                .order_by(audit.created_at.desc(), audit.audit_event_id.desc())
                .limit(10)
            )
        ).all()
    return [
        McpServerView(
            server_id=MARKMAP_SERVER_ID,
            name="Markmap",
            transport="stdio",
            tool=MARKMAP_MCP_TOOL,
            policy_key=MARKMAP_POLICY_KEY,
            enabled=enabled,
            policy_version=version,
            installation_issue=markmap_installation_issue(get_settings().markmap_mcp_entrypoint),
            recent_invocations=[
                McpInvocationView(
                    invocation_id=row.audit_event_id,
                    occurred_at=row.created_at,
                    reason=row.reason_code,
                )
                for row in rows
            ],
        )
    ]


@router.post(f"/v1/mcp/{MARKMAP_SERVER_ID}/test")
async def test_markmap_connection() -> McpTestView:
    started = perf_counter()
    reason = None
    try:
        await render_markmap(
            "# Markmap MCP\n\n- 连接测试\n  - Markdown 转换\n",
            entrypoint=get_settings().markmap_mcp_entrypoint,
        )
    except MarkmapUnavailable as exc:
        reason = str(exc)
    result = McpTestView(
        ok=reason is None, reason=reason, elapsed_ms=round((perf_counter() - started) * 1000)
    )
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.control_audit_events.insert().values(
                audit_event_id=f"control_audit_{uuid4().hex}",
                actor="local_operator",
                action="test_mcp_succeeded" if result.ok else "test_mcp_failed",
                target_id=MARKMAP_POLICY_KEY,
                affected_count=int(result.ok),
                created_at=datetime.now(UTC),
            )
        )
    return result
