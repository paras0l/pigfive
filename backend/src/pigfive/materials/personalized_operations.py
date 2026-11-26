import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime
from typing import Any, Literal, Never

from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.factual_memory_retrieval import (
    load_and_revalidate_selection,
    record_injected,
)
from pigfive.agent.workflows import GRAPH_VERSION, stable_thread_id
from pigfive.agent.workflows.personalized_runtime import GENERATION_LEASE, MaterialLeaseLostError
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine


def material_memory_invocation_key(material_id: str, *, automatic_due: bool) -> str:
    prefix = "due" if automatic_due else "personalized_reading_memory"
    return f"{prefix}_{material_id}"


def new_material_job(
    *,
    material_id: str,
    learner_id: str,
    title: str,
    paragraphs: list[str],
    focus_points: list[str],
    goal: str,
    origin: Literal["automatic_due", "learner_generated", "learner_imported"],
    now: datetime,
    kinds: list[str] | None = None,
    context_ids: list[str] | None = None,
    schedule_key: str | None = None,
) -> dict[str, Any]:
    return {
        "material_id": material_id,
        "learner_id": learner_id,
        "title": title,
        "paragraphs": paragraphs,
        "focus_points": focus_points,
        "source_context_ids": context_ids or [],
        "source_kind": "imported" if origin == "learner_imported" else "agent_generated",
        "request_origin": origin,
        "schedule_key": schedule_key,
        "status": "requested",
        "generation_attempt_count": 0,
        "next_generation_attempt_at": now,
        "requested_goal": goal,
        "requested_kinds": kinds or [],
        "evidence_target_asset_ids": [],
        "quality_status": "not_evaluated",
        "quality_reports": [],
        "objective_bundle": {},
        "question_bank": [],
        "grammar_annotations": [],
        "runtime_kind": "langgraph",
        "graph_thread_id": stable_thread_id("personalized-content", material_id),
        "graph_version": GRAPH_VERSION,
        "created_at": now,
        "updated_at": now,
    }


async def material_context_rows(
    connection: AsyncConnection,
    row: Any,
    *,
    record_injection: bool,
) -> list[dict[str, Any]]:
    context_ids = [str(value) for value in row["source_context_ids"]]
    if not context_ids:
        return []
    validated = await load_and_revalidate_selection(
        connection,
        learner_id=str(row["learner_id"]),
        assertion_version_ids=context_ids,
        invocation_key=material_memory_invocation_key(
            str(row["material_id"]), automatic_due=row["request_origin"] == "automatic_due"
        ),
    )
    if validated is None:
        raise PermissionError("personalized_memory_authority_revalidation_failed")
    packet, candidates = validated
    if record_injection:
        await record_injected(connection, packet=packet, candidates=candidates)
    return [
        {
            "asset_id": candidate.asset_id,
            "kind": candidate.kind,
            "title": candidate.title,
            "excerpt": candidate.claim,
        }
        for candidate in candidates
    ]


def _graph_config(row: dict[str, Any]) -> RunnableConfig:
    thread_id = row.get("graph_thread_id")
    if not isinstance(thread_id, str) or not thread_id:
        raise ValueError("personalized_graph_thread_id_missing")
    return {"configurable": {"thread_id": thread_id}}


async def run_with_material_lease[ResultT](
    material_id: str,
    claimed_by: str,
    operation: Coroutine[Any, Any, ResultT],
) -> ResultT:
    work = asyncio.create_task(operation)
    heartbeat = asyncio.create_task(
        _heartbeat_personalized_lease(material_id=material_id, claimed_by=claimed_by)
    )
    try:
        done, _ = await asyncio.wait((work, heartbeat), return_when=asyncio.FIRST_COMPLETED)
        if work in done:
            return work.result()
        return heartbeat.result()
    finally:
        heartbeat.cancel()
        work.cancel()
        await asyncio.gather(heartbeat, work, return_exceptions=True)


async def _heartbeat_personalized_lease(*, material_id: str, claimed_by: str) -> Never:
    while True:
        await asyncio.sleep(5)
        now = datetime.now(UTC)
        async with get_engine().begin() as connection:
            result = await connection.execute(
                tables.personalized_training_materials.update()
                .where(
                    tables.personalized_training_materials.c.material_id == material_id,
                    tables.personalized_training_materials.c.claimed_by == claimed_by,
                    tables.personalized_training_materials.c.status.in_(
                        ("generating", "validating", "awaiting_review")
                    ),
                )
                .values(lease_expires_at=now + GENERATION_LEASE, updated_at=now)
            )
            if not result.rowcount:
                raise MaterialLeaseLostError(material_id)


async def _record_event(
    material_id: str,
    *,
    event_type: str,
    stage: str,
    message: str,
    attempt: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    async with get_engine().begin() as connection:
        await _insert_event(
            connection,
            material_id=material_id,
            event_type=event_type,
            stage=stage,
            attempt=attempt,
            message=message,
            detail=detail,
        )


async def _insert_event(
    connection: Any,
    *,
    material_id: str,
    event_type: str,
    stage: str,
    message: str,
    attempt: int | None = None,
    detail: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> None:
    await connection.execute(
        tables.personalized_material_events.insert().values(
            material_id=material_id,
            event_type=event_type,
            stage=stage,
            attempt=attempt,
            message=message,
            detail=detail or {},
            occurred_at=occurred_at or datetime.now(UTC),
        )
    )
