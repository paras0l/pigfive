from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory.factual_memory_retrieval import retrieve_factual_memories
from pigfive.agent.runtime.observability import observe, stable_trace_id
from pigfive.agent.runtime.usage_context import model_input_guard
from pigfive.agent.workflows.personalized_generation import _handle_langgraph_generation_failure
from pigfive.agent.workflows.personalized_graph import _generate_langgraph_with_claim
from pigfive.agent.workflows.personalized_runtime import (
    GENERATION_LEASE,
    MaterialLeaseLostError,
    _worker_identity,
)
from pigfive.identity.learner_usage import learner_usage_scope
from pigfive.materials.personalized_operations import (
    _insert_event,
    check_material_sources,
    latest_manual_material_retry_at,
    material_adaptation_profile,
    material_context_rows,
    material_memory_invocation_key,
    new_material_job,
    record_material_generation_step,
    run_with_material_lease,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.vocabulary_import import VOCABULARY_IMPORT_SOURCE
from pigfive.settings import get_settings


async def process_next_personalized_material() -> bool:
    claimed = await _claim_personalized_material(worker_id=_worker_identity())
    if claimed is None:
        return False
    await _generate_claimed_personalized_material(claimed)
    return True


async def requeue_interrupted_personalized_materials() -> int:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        rows = (
            (
                await connection.execute(
                    tables.personalized_training_materials.update()
                    .where(
                        tables.personalized_training_materials.c.status.in_(
                            ("generating", "validating")
                        ),
                        sa.or_(
                            tables.personalized_training_materials.c.lease_expires_at.is_(None),
                            tables.personalized_training_materials.c.lease_expires_at <= now,
                        ),
                    )
                    .values(
                        status="requested",
                        claimed_by=None,
                        lease_expires_at=None,
                        next_generation_attempt_at=now,
                        updated_at=now,
                    )
                    .returning(tables.personalized_training_materials.c.material_id)
                )
            )
            .scalars()
            .all()
        )
        for material_id in rows:
            await _insert_event(
                connection,
                material_id=str(material_id),
                event_type="lease_recovered",
                stage="requested",
                message="Worker 租约过期, 任务已安全重新排队",
                occurred_at=now,
            )
    return len(rows)


def _has_review_source() -> sa.ColumnElement[bool]:
    assets, notes = tables.learning_asset_index, tables.obsidian_learning_context
    passages, streams = tables.note_study_passages, tables.memory_source_streams
    grants = tables.source_purpose_grants
    synced_note = sa.exists().where(
        notes.c.asset_id == assets.c.asset_id, notes.c.learner_id == assets.c.learner_id
    )
    imported_word = sa.exists(
        sa.select(1)
        .select_from(
            passages.join(
                streams, streams.c.retrievable_head_revision_id == passages.c.source_revision_id
            ).join(grants, grants.c.source_stream_id == streams.c.source_stream_id)
        )
        .where(
            passages.c.asset_id == assets.c.asset_id,
            passages.c.learner_id == assets.c.learner_id,
            streams.c.learner_id == assets.c.learner_id,
            streams.c.provider == VOCABULARY_IMPORT_SOURCE,
            streams.c.tombstoned_at.is_(None),
            streams.c.in_scope,
            grants.c.learner_id == assets.c.learner_id,
            grants.c.purpose == "recall_to_agent",
            grants.c.active,
        )
    )
    return sa.or_(
        synced_note,
        sa.and_(assets.c.source_type == VOCABULARY_IMPORT_SOURCE, imported_word),
    )


async def _record_due_generation_suppression(
    connection: AsyncConnection,
    *,
    now: datetime,
) -> set[str]:
    """Record one cooldown event per latest automatic failure and return cooled learners."""

    recent_failures = (
        (
            await connection.execute(
                sa.select(
                    tables.personalized_training_materials.c.learner_id,
                    sa.func.count().label("failure_count"),
                )
                .where(
                    tables.personalized_training_materials.c.request_origin == "automatic_due",
                    tables.personalized_training_materials.c.status.in_(
                        ("rejected", "generation_failed")
                    ),
                    tables.personalized_training_materials.c.created_at >= now - timedelta(days=1),
                    sa.exists(
                        sa.select(1)
                        .select_from(tables.learning_asset_index)
                        .where(
                            tables.learning_asset_index.c.learner_id
                            == tables.personalized_training_materials.c.learner_id,
                            tables.learning_asset_index.c.next_review_at.is_not(None),
                            tables.learning_asset_index.c.next_review_at <= now,
                            _has_review_source(),
                        )
                    ),
                )
                .group_by(tables.personalized_training_materials.c.learner_id)
                .having(sa.func.count() >= 2)
            )
        )
        .mappings()
        .all()
    )
    cooled_learners: set[str] = set()
    for failure in recent_failures:
        learner_id = str(failure["learner_id"])
        failure_count = int(failure["failure_count"])
        latest_material_id = await connection.scalar(
            sa.select(tables.personalized_training_materials.c.material_id)
            .where(
                tables.personalized_training_materials.c.learner_id == learner_id,
                tables.personalized_training_materials.c.request_origin == "automatic_due",
                tables.personalized_training_materials.c.status.in_(
                    ("rejected", "generation_failed")
                ),
                tables.personalized_training_materials.c.created_at >= now - timedelta(days=1),
            )
            .order_by(
                tables.personalized_training_materials.c.created_at.desc(),
                tables.personalized_training_materials.c.material_id.desc(),
            )
            .limit(1)
        )
        if latest_material_id is None:
            continue
        material_id = str(latest_material_id)
        cooldown_key = f"automatic-cooldown:{learner_id}:{material_id}"
        await connection.execute(
            sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(cooldown_key, 0)))
        )
        already_recorded = await connection.scalar(
            sa.select(
                sa.exists().where(
                    tables.personalized_material_events.c.material_id == material_id,
                    tables.personalized_material_events.c.event_type
                    == "automatic_generation_suppressed",
                )
            )
        )
        if not already_recorded:
            await _insert_event(
                connection,
                material_id=material_id,
                event_type="automatic_generation_suppressed",
                stage="cooldown",
                message="近期自动复习生成连续失败, 已暂停本轮自动生成",
                detail={
                    "cooldown_key": cooldown_key,
                    "recent_failure_count": failure_count,
                    "window_hours": 24,
                },
                occurred_at=now,
            )
        cooled_learners.add(learner_id)
    return cooled_learners


async def enqueue_due_personalized_material() -> bool:
    """Create at most one daily review job for a learner with overdue evidence."""

    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        cooled_learners = await _record_due_generation_suppression(connection, now=now)
        eligibility_filters: list[sa.ColumnElement[bool]] = [
            tables.learning_asset_index.c.next_review_at.is_not(None),
            tables.learning_asset_index.c.next_review_at <= now,
            _has_review_source(),
            ~sa.exists(
                sa.select(1).where(
                    tables.personalized_training_materials.c.learner_id
                    == tables.learning_asset_index.c.learner_id,
                    tables.personalized_training_materials.c.request_origin == "automatic_due",
                    tables.personalized_training_materials.c.created_at >= now - timedelta(days=1),
                    tables.personalized_training_materials.c.status.in_(
                        (
                            "requested",
                            "generating",
                            "validating",
                            "ready",
                            "in_progress",
                            "generation_failed",
                            "rejected",
                        )
                    ),
                )
            ),
        ]
        if cooled_learners:
            eligibility_filters.append(
                tables.learning_asset_index.c.learner_id.not_in(cooled_learners)
            )
        due = (
            (
                await connection.execute(
                    sa.select(
                        tables.learning_asset_index.c.learner_id,
                        tables.learning_asset_index.c.asset_id,
                    )
                    .where(*eligibility_filters)
                    .order_by(
                        tables.learning_asset_index.c.next_review_at,
                        tables.learning_asset_index.c.updated_at.desc(),
                    )
                    .limit(6)
                    .with_for_update(skip_locked=True)
                )
            )
            .mappings()
            .all()
        )
        if not due:
            return False
        learner_id = str(due[0]["learner_id"])
        material_id = f"training_material_{uuid4().hex}"
        schedule_key = f"due-review:{learner_id}:{now.date().isoformat()}"
        packet = await retrieve_factual_memories(
            connection,
            learner_id=learner_id,
            invocation_key=material_memory_invocation_key(material_id, automatic_due=True),
            query_text="今天复习",
            kinds=frozenset(),
            recently_used_ids=frozenset(),
            limit=6,
            eligible_asset_ids=frozenset(
                str(item["asset_id"]) for item in due if str(item["learner_id"]) == learner_id
            ),
        )
        context_ids = [item.assertion_version_id for item in packet.candidates]
        if not context_ids:
            return False
        inserted = await connection.execute(
            pg_insert(tables.personalized_training_materials)
            .values(
                **new_material_job(
                    material_id=material_id,
                    learner_id=learner_id,
                    title="正在准备到期复习材料",
                    paragraphs=[],
                    focus_points=["目标: 验证已到复习节点的知识"],
                    goal="验证已到复习节点的词汇、语法与阅读策略",
                    origin="automatic_due",
                    context_ids=context_ids,
                    schedule_key=schedule_key,
                    now=now,
                )
            )
            .on_conflict_do_nothing()
        )
        if inserted.rowcount == 0:
            return False
        await _insert_event(
            connection,
            material_id=material_id,
            event_type="review_job_queued",
            stage="requested",
            message="到期复习材料已进入生成队列",
            detail={"source_context_count": len(context_ids)},
            occurred_at=now,
        )
    return True


async def process_personalized_material(material_id: str) -> str:
    claimed = await _claim_personalized_material(
        material_id=material_id,
        worker_id=_worker_identity(),
    )
    if claimed is None:
        async with get_engine().connect() as connection:
            status = await connection.scalar(
                sa.select(tables.personalized_training_materials.c.status).where(
                    tables.personalized_training_materials.c.material_id == material_id
                )
            )
        if status is None:
            raise LookupError(f"personalized material not found: {material_id}")
        return str(status)
    return await _generate_claimed_personalized_material(claimed)


async def _claim_personalized_material(
    *,
    worker_id: str,
    material_id: str | None = None,
) -> dict[str, Any] | None:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        filters = [
            tables.personalized_training_materials.c.status == "requested",
            sa.or_(
                tables.personalized_training_materials.c.next_generation_attempt_at.is_(None),
                tables.personalized_training_materials.c.next_generation_attempt_at <= now,
            ),
        ]
        settings = get_settings()
        if (
            settings.model_adapter == "deepseek"
            and settings.enable_remote_model_calls
            and settings.deepseek_off_peak_automatic_reviews
            and _deepseek_weekday_peak(now)
        ):
            filters.append(
                tables.personalized_training_materials.c.request_origin != "automatic_due"
            )
        if material_id is not None:
            filters.append(tables.personalized_training_materials.c.material_id == material_id)
        row = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials)
                    .where(*filters)
                    .order_by(tables.personalized_training_materials.c.created_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        claimed_material_id = str(row["material_id"])
        lease_owner = f"{worker_id}:{uuid4().hex}"
        await connection.execute(
            tables.personalized_training_materials.update()
            .where(tables.personalized_training_materials.c.material_id == claimed_material_id)
            .values(
                status="generating",
                generation_attempt_count=tables.personalized_training_materials.c.generation_attempt_count
                + 1,
                generation_error_code=None,
                claimed_by=lease_owner,
                lease_expires_at=now + GENERATION_LEASE,
                next_generation_attempt_at=None,
                updated_at=now,
            )
        )
        await _insert_event(
            connection,
            material_id=claimed_material_id,
            event_type="generation_started",
            stage="generating",
            attempt=int(row["generation_attempt_count"]) + 1,
            message="Worker 已领取任务, 开始生成个性化材料",
            detail={"source_context_count": len(row["source_context_ids"])},
            occurred_at=now,
        )
        claimed = dict(row)
        claimed["generation_attempt_count"] = int(row["generation_attempt_count"]) + 1
        claimed["claimed_by"] = lease_owner
        claimed["lease_expires_at"] = now + GENERATION_LEASE
        claimed["workflow_budget_started_at"] = await latest_manual_material_retry_at(
            connection, claimed_material_id
        )
    return claimed


async def _generate_claimed_personalized_material(row: dict[str, Any]) -> str:
    settings = get_settings()
    with (
        learner_usage_scope(
            str(row["learner_id"]),
            workflow_run_id=str(row["material_id"]),
            workflow_budget_started_at=row.get("workflow_budget_started_at"),
        ),
        observe(
            "personalized.material.pipeline",
            as_type="agent",
            input={
                "material_id": str(row["material_id"]),
                "source_context_count": len(list(row["source_context_ids"])),
                "requested_goal": str(row["requested_goal"]),
            },
            metadata={
                "project_key": "pigfive",
                "operation": "personalized_material_pipeline",
                "material_id": str(row["material_id"]),
                "source_kind": str(row["source_kind"]),
                "runtime_kind": str(row["runtime_kind"]),
                "generation_attempt": int(row["generation_attempt_count"]),
                "provider": settings.model_adapter,
            },
            trace_id=stable_trace_id(
                "personalized_material",
                f"{row['material_id']}:{row['generation_attempt_count']}",
            ),
            version=str(row["graph_version"]),
        ) as observation,
    ):
        try:
            result = await run_with_material_lease(
                str(row["material_id"]), str(row["claimed_by"]), _generate_with_claim(row)
            )
        except MaterialLeaseLostError:
            result = "lease_lost"
        if observation is not None:
            observation.update(output={"status": result})
        return result


def _deepseek_weekday_peak(now: datetime) -> bool:
    utc = now.astimezone(UTC)
    return utc.weekday() < 5 and (1 <= utc.hour < 4 or 6 <= utc.hour < 10)


async def _generate_with_claim(row: dict[str, Any]) -> str:
    try:
        await record_material_generation_step(row, "prepare", "started")
        async with get_engine().begin() as connection:
            context_rows = await material_context_rows(connection, row, record_injection=True)
            adaptation_profile = await material_adaptation_profile(
                connection,
                learner_id=str(row["learner_id"]),
                objective_bundle=row["objective_bundle"],
            )
    except MaterialLeaseLostError:
        raise
    except Exception as exc:
        return await _handle_langgraph_generation_failure(row, exc, failed_node="prepare_context")
    with model_input_guard(lambda: check_material_sources(row)):
        return await _generate_langgraph_with_claim(
            row,
            contexts=tuple(context_rows),
            context_rows=context_rows,
            adaptation_profile=adaptation_profile,
        )
