from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from pigfive.agent.workflows import open_postgres_checkpointer
from pigfive.agent.workflows.personalized_graph import _build_personalized_material_graph
from pigfive.materials.personalized_operations import _graph_config, _insert_event
from pigfive.materials.personalized_review_persistence import _personalized_graph_context
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings


async def resume_failed_personalized_material(
    *,
    material_id: str,
    reviewer_id: str,
    reason: str,
) -> dict[str, Any]:
    """Queue one failed LangGraph run from its existing failed-node checkpoint."""

    row, contexts, adaptation_profile, requeued = await _personalized_graph_context(material_id)
    if requeued:
        return dict(row)
    if row["runtime_kind"] != "langgraph":
        raise ValueError("personalized_checkpoint_resume_requires_langgraph")
    if row["status"] != "generation_failed":
        raise ValueError("personalized_checkpoint_resume_not_allowed")
    if not row.get("graph_thread_id"):
        raise ValueError("personalized_checkpoint_resume_thread_missing")

    database_url = get_settings().database_url.get_secret_value()
    async with open_postgres_checkpointer(database_url) as saver:
        graph = _build_personalized_material_graph(
            row=dict(row),
            contexts=contexts,
            adaptation_profile=adaptation_profile,
            checkpointer=saver,
        )
        snapshot = await graph.aget_state(_graph_config(dict(row)))
    if not snapshot.values or not snapshot.next:
        raise ValueError("personalized_checkpoint_resume_state_missing")
    failed_node = str(snapshot.next[0])

    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        current = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials)
                    .where(tables.personalized_training_materials.c.material_id == material_id)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if current is None:
            raise LookupError("personalized_material_not_found")
        if current["status"] != "generation_failed" or current["claimed_by"] is not None:
            raise ValueError("personalized_checkpoint_resume_state_changed")
        await connection.execute(
            tables.model_invocation_ledger.delete().where(
                tables.model_invocation_ledger.c.workflow_run_id == material_id,
                tables.model_invocation_ledger.c.status == "pending",
            )
        )
        await connection.execute(
            tables.personalized_training_materials.update()
            .where(tables.personalized_training_materials.c.material_id == material_id)
            .values(
                status="requested",
                generation_attempt_count=0,
                generation_error_code=None,
                next_generation_attempt_at=now,
                claimed_by=None,
                lease_expires_at=None,
                completed_at=None,
                updated_at=now,
            )
        )
        await _insert_event(
            connection,
            material_id=material_id,
            event_type="human_checkpoint_resume_requested",
            stage="requested",
            message="人工干预已完成, 等待从原失败节点继续执行",
            detail={
                "reviewer_id": reviewer_id,
                "reason": reason,
                "failed_node": failed_node,
                "recovery_mode": "human_checkpoint_resume",
            },
            occurred_at=now,
        )
        updated = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        tables.personalized_training_materials.c.material_id == material_id
                    )
                )
            )
            .mappings()
            .one()
        )
    return dict(updated)
