import asyncio
from collections.abc import Coroutine, Mapping
from datetime import UTC, datetime
from typing import Any, Literal, Never
from uuid import uuid4

import sqlalchemy as sa
from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.factual_memory_retrieval import (
    MemoryPacket,
    RetrievalCandidate,
    load_and_revalidate_selection,
    record_injected,
)
from pigfive.agent.workflows import GRAPH_VERSION, stable_thread_id
from pigfive.agent.workflows.personalized_runtime import GENERATION_LEASE, MaterialLeaseLostError
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.learner_level_service import (
    generation_level_context_for_learner,
    recent_material_feedback_context,
)


def material_memory_invocation_key(material_id: str, *, automatic_due: bool) -> str:
    prefix = "due" if automatic_due else "personalized_reading_memory"
    return f"{prefix}_{material_id}"


async def latest_manual_material_retry_at(
    connection: AsyncConnection, material_id: str
) -> datetime | None:
    events = tables.personalized_material_events.c
    return await connection.scalar(
        sa.select(events.occurred_at)
        .where(events.material_id == material_id, events.event_type == "manual_retry_requested")
        .order_by(events.occurred_at.desc())
        .limit(1)
    )


async def material_adaptation_profile(
    connection: AsyncConnection,
    *,
    learner_id: str,
    objective_bundle: Mapping[str, Any],
) -> dict[str, Any]:
    frozen = objective_bundle.get("generation_adaptation_profile")
    if isinstance(frozen, dict):
        return dict(frozen)
    profile = await generation_level_context_for_learner(connection, learner_id)
    profile["recent_material_feedback"] = await recent_material_feedback_context(
        connection, learner_id
    )
    return profile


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


class MaterialSourcesChanged(RuntimeError):
    """One or more selected origins lost their original authority."""


async def _selection(
    connection: AsyncConnection, row: Any
) -> tuple[MemoryPacket, tuple[RetrievalCandidate, ...]]:
    validated = await load_and_revalidate_selection(
        connection,
        learner_id=str(row["learner_id"]),
        assertion_version_ids=list(row["source_context_ids"]),
        invocation_key=material_memory_invocation_key(
            str(row["material_id"]), automatic_due=row["request_origin"] == "automatic_due"
        ),
    )
    if validated is None:
        raise PermissionError("personalized_memory_authority_revalidation_failed")
    return validated


async def check_material_sources(row: Any) -> None:
    if row["source_context_ids"]:
        async with get_engine().connect() as connection:
            _, candidates = await _selection(connection, row)
        if len(candidates) != len(row["source_context_ids"]):
            raise MaterialSourcesChanged("selected_note_authority_changed")


async def check_sources_for_publish(connection: AsyncConnection, row: Any) -> None:
    if not row["source_context_ids"]:
        return
    packet, candidates = await _selection(connection, row)
    if len(candidates) != len(row["source_context_ids"]):
        raise MaterialSourcesChanged("selected_note_authority_changed")
    streams = tables.memory_source_streams
    await connection.execute(
        sa.select(streams.c.source_stream_id)
        .where(
            streams.c.learner_id == row["learner_id"],
            streams.c.source_stream_id.in_([c.source_stream_id for c in candidates]),
        )
        .order_by(streams.c.source_stream_id)
        .with_for_update(read=True)
    )
    _, valid = await _selection(connection, row)
    if len(valid) != len(packet.candidates):
        raise MaterialSourcesChanged("selected_note_authority_changed")


async def restart_with_available_sources(
    connection: AsyncConnection, row: Any, ids: list[str], *, keep_claim: bool
) -> str:
    materials = tables.personalized_training_materials
    thread = stable_thread_id("personalized-content", f"{row['material_id']}:sources:{uuid4().hex}")
    now = datetime.now(UTC)
    values: dict[str, Any] = dict(
        source_context_ids=ids,
        graph_thread_id=thread,
        paragraphs=[],
        title="正在生成个性化阅读",
        objective_bundle={},
        question_bank=[],
        grammar_annotations=[],
        quality_reports=[],
        quality_status="not_evaluated",
        evidence_target_asset_ids=[],
        focus_points=[f"目标: {row['requested_goal']}"],
        generation_error_code=None,
        updated_at=now,
    )
    if not keep_claim:
        values.update(
            status="requested",
            claimed_by=None,
            lease_expires_at=None,
            next_generation_attempt_at=now,
            generation_attempt_count=0,
        )
    changed = await connection.execute(
        materials.update()
        .where(
            materials.c.material_id == row["material_id"],
            materials.c.graph_thread_id == row["graph_thread_id"],
            materials.c.claimed_by.is_not_distinct_from(row["claimed_by"]),
        )
        .values(**values)
    )
    if not changed.rowcount:
        raise MaterialLeaseLostError(str(row["material_id"]))
    await connection.execute(
        tables.model_invocation_ledger.delete().where(
            tables.model_invocation_ledger.c.workflow_run_id == row["material_id"]
        )
    )
    await _insert_event(
        connection,
        material_id=row["material_id"],
        event_type="note_sources_updated",
        stage="generating" if keep_claim else "requested",
        attempt=None,
        message="已按当前授权调整选材",
        detail={"source_context_count": len(ids)},
        occurred_at=now,
    )
    return thread


async def material_context_rows(
    connection: AsyncConnection, row: Any, *, record_injection: bool
) -> list[dict[str, Any]]:
    if not row["source_context_ids"]:
        return []
    packet, candidates = await _selection(connection, row)
    if len(candidates) != len(row["source_context_ids"]):
        if not record_injection:
            raise MaterialSourcesChanged("selected_note_authority_changed")
        ids = [item.assertion_version_id for item in candidates]
        row["graph_thread_id"] = await restart_with_available_sources(
            connection, row, ids, keep_claim=True
        )
        row["source_context_ids"] = ids
        row["objective_bundle"] = {}
    if record_injection:
        await record_injected(connection, packet=packet, candidates=candidates)
    return [
        {
            "asset_id": item.asset_id,
            "kind": item.kind,
            "title": item.title,
            "excerpt": item.claim,
            **({"evidence_kind": item.evidence_kind} if item.evidence_kind != "reviewed" else {}),
        }
        for item in candidates
    ]


async def requeue_after_source_change(row: Any) -> None:
    async with get_engine().begin() as connection:
        _, candidates = await _selection(connection, row)
        await restart_with_available_sources(
            connection, row, [c.assertion_version_id for c in candidates], keep_claim=False
        )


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


MATERIAL_GENERATION_STEP_EVENT = "generation_step"


async def record_material_generation_step(
    row: dict[str, Any],
    step: str,
    phase: Literal["started", "finished", "reused"],
    *,
    next_step: str | None = None,
) -> None:
    material = tables.personalized_training_materials.c
    async with get_engine().begin() as connection:
        material_id = await connection.scalar(
            sa.select(material.material_id)
            .where(
                material.material_id == row["material_id"],
                material.claimed_by == row["claimed_by"],
                material.graph_thread_id == row["graph_thread_id"],
            )
            .with_for_update()
        )
        if material_id is None:
            return  # The publish transaction also releases the claim.
        detail = {
            "phase": phase,
            "graph_thread_id": row["graph_thread_id"],
            "claim": row["claimed_by"],
        }
        if next_step is not None:
            detail["next_step"] = next_step
        await _insert_event(
            connection,
            material_id=material_id,
            event_type=MATERIAL_GENERATION_STEP_EVENT,
            stage=step,
            attempt=int(row["generation_attempt_count"]),
            message=f"{step}: {phase}",
            detail=detail,
        )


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
