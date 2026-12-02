"""Reconcile a published material with its LangGraph terminal checkpoint."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Never, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.workflows import build_personalized_content_graph, open_postgres_checkpointer
from pigfive.agent.workflows.personalized_content_graph import (
    PersonalizedContentState,
    personalized_publish_key,
    published_checkpoint_update,
)
from pigfive.agent.workflows.personalized_runtime import GENERATION_LEASE
from pigfive.materials.personalized_operations import _insert_event
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

_LOGGER = logging.getLogger(__name__)
_MATERIALS = tables.personalized_training_materials


def _published_langgraph_material() -> sa.ColumnElement[bool]:
    return sa.and_(
        _MATERIALS.c.runtime_kind == "langgraph",
        _MATERIALS.c.quality_status == "semantic_reviewed",
        _MATERIALS.c.status.in_(("ready", "in_progress", "completed")),
    )


async def material_publish_receipt(
    connection: AsyncConnection, material_id: str, thread_id: str
) -> str | None:
    event = tables.personalized_material_events.c
    publish_key = event.detail["publish_key"].astext
    event_thread = event.detail["graph_thread_id"].astext
    return cast(
        "str | None",
        await connection.scalar(
            sa.select(publish_key)
            .where(
                event.material_id == material_id,
                event.event_type == "semantic_review_approved",
                publish_key.is_not(None),
                sa.or_(event_thread.is_(None), event_thread == thread_id),
            )
            .order_by(event.event_id.desc())
            .limit(1)
        ),
    )


async def acknowledge_published_material_checkpoint(material_id: str, thread_id: str) -> None:
    """Clear the receipt's recovery marker after the terminal checkpoint is durable."""
    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                _MATERIALS.update()
                .where(
                    _MATERIALS.c.material_id == material_id,
                    _MATERIALS.c.graph_thread_id == thread_id,
                    _MATERIALS.c.publish_checkpoint_due_at.is_not(None),
                    _published_langgraph_material(),
                )
                .values(publish_checkpoint_due_at=None)
            )
    except sa.exc.SQLAlchemyError:
        _LOGGER.warning(
            "Could not acknowledge material checkpoint for %s", material_id, exc_info=True
        )


def _unexpected_node(*_: object) -> Never:
    raise RuntimeError("checkpoint_reconciliation_must_not_execute_graph_nodes")


async def _finish_checkpoint(
    material_id: str, thread_id: str, graph_version: str | None, publish_key: str | None
) -> str | None:
    if not publish_key or not graph_version:
        return "publication_receipt_or_version_missing"
    database_url = get_settings().database_url.get_secret_value()
    async with open_postgres_checkpointer(database_url) as saver:
        checkpoint = await saver.aget_tuple({"configurable": {"thread_id": thread_id}})
        if checkpoint is None:
            return "publish_checkpoint_missing"
        graph = build_personalized_content_graph(
            article_generator=_unexpected_node,
            question_generator=_unexpected_node,
            language_generator=_unexpected_node,
            quality_validator=_unexpected_node,
            publisher=_unexpected_node,
            checkpointer=saver,
            graph_version=graph_version,
        )
        # An explicit checkpoint ID reads the durable state even if the node left pending writes.
        snapshot = await graph.aget_state(checkpoint.config)
        state = cast(PersonalizedContentState, snapshot.values)
        if state.get("graph_version") != graph_version:
            return "publish_checkpoint_version_mismatch"
        try:
            if personalized_publish_key(state) != publish_key:
                return "publication_receipt_mismatch"
        except (KeyError, TypeError, ValueError):
            return "publish_checkpoint_content_missing"
        if not snapshot.next and state.get("workflow_status") == "completed":
            return (
                None
                if state.get("published_content_id") == material_id
                else "published_material_id_mismatch"
            )
        if snapshot.next != ("publish",):
            return "publish_checkpoint_node_mismatch"
        await graph.aupdate_state(
            checkpoint.config,
            published_checkpoint_update(material_id, graph_version),
            as_node="publish",
        )
    return None


async def process_next_published_material_checkpoint() -> bool:
    """Reserve one due reconciliation and advance only a matching publication checkpoint."""
    now = datetime.now(UTC)
    reserved_until = now + GENERATION_LEASE
    material = _MATERIALS.c
    try:
        async with get_engine().begin() as connection:
            row = (
                await connection.execute(
                    sa.select(
                        material.material_id, material.graph_thread_id, material.graph_version
                    )
                    .where(
                        material.publish_checkpoint_due_at <= now,
                        material.graph_thread_id.is_not(None),
                        _published_langgraph_material(),
                    )
                    .order_by(material.publish_checkpoint_due_at, material.material_id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).one_or_none()
            if row is None:
                return False
            material_id, thread_id, graph_version = row
            await connection.execute(
                _MATERIALS.update()
                .where(material.material_id == material_id)
                .values(publish_checkpoint_due_at=reserved_until)
            )
            publish_key = await material_publish_receipt(connection, material_id, thread_id)
    except sa.exc.SQLAlchemyError:
        _LOGGER.warning("Could not reserve a material checkpoint for reconciliation", exc_info=True)
        return False

    try:
        async with asyncio.timeout(10):
            issue = await _finish_checkpoint(material_id, thread_id, graph_version, publish_key)
        async with get_engine().begin() as connection:
            updated = await connection.execute(
                _MATERIALS.update()
                .where(
                    material.material_id == material_id,
                    material.graph_thread_id == thread_id,
                    material.publish_checkpoint_due_at == reserved_until,
                )
                .values(publish_checkpoint_due_at=None)
            )
            if issue and updated.rowcount:
                await _insert_event(
                    connection,
                    material_id=material_id,
                    event_type="publish_checkpoint_reconciliation_failed",
                    stage="publish",
                    message="已发布材料的图检查点和发布凭证无法匹配",
                    detail={"reason": issue, "graph_thread_id": thread_id},
                )
    except Exception:
        # Another worker can retry after the reservation expires.
        _LOGGER.warning(
            "Could not reconcile material checkpoint for %s", material_id, exc_info=True
        )
    return True
