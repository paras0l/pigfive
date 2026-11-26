"""Account-owned, paginated training history projected from workflow facts."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.run import RunStage

learner_history_router = APIRouter(prefix="/v1/training-history", tags=["training-history"])


class TrainingHistoryItemView(BaseModel):
    workflow_run_id: str
    run_version: int
    run_kind: str
    completed_at: datetime
    difficulty_rating: str | None
    completed_task_count: int
    supported_task_count: int
    matched_content_version_id: str | None


class TrainingHistorySummaryView(BaseModel):
    completed_sessions: int
    independent_sessions: int
    completed_tasks: int
    supported_tasks: int
    completed_last_7_days: int


class TrainingHistoryPageView(BaseModel):
    items: list[TrainingHistoryItemView]
    page: int
    page_size: int
    total_items: int
    total_pages: int
    summary: TrainingHistorySummaryView


@learner_history_router.get("", response_model=TrainingHistoryPageView)
async def get_training_history(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=5, ge=1, le=20),
) -> TrainingHistoryPageView:
    identity: LearnerIdentity = request.state.learner_identity
    completed_runs = (
        sa.select(tables.workflow_runs.c.workflow_run_id)
        .where(
            tables.workflow_runs.c.learner_id == identity.learner_id,
            tables.workflow_runs.c.state == "completed",
        )
        .subquery()
    )
    async with get_engine().connect() as connection:
        total_items = int(
            await connection.scalar(sa.select(sa.func.count()).select_from(completed_runs)) or 0
        )
        rows = (
            (
                await connection.execute(
                    sa.select(tables.workflow_runs)
                    .where(
                        tables.workflow_runs.c.learner_id == identity.learner_id,
                        tables.workflow_runs.c.state == "completed",
                    )
                    .order_by(
                        tables.workflow_runs.c.updated_at.desc(),
                        tables.workflow_runs.c.workflow_run_id.desc(),
                    )
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .mappings()
            .all()
        )
        run_ids = [str(row["workflow_run_id"]) for row in rows]
        task_stats = await _task_stats(connection, run_ids)
        matched_versions = await _matched_versions(connection, run_ids)
        completed_tasks, supported_tasks, independent_sessions = await _all_task_stats(
            connection, identity.learner_id
        )
        completed_last_7_days = int(
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(tables.workflow_runs)
                .where(
                    tables.workflow_runs.c.learner_id == identity.learner_id,
                    tables.workflow_runs.c.state == "completed",
                    tables.workflow_runs.c.updated_at >= datetime.now(UTC) - timedelta(days=7),
                )
            )
            or 0
        )
    total_pages = math.ceil(total_items / page_size) if total_items else 0
    return TrainingHistoryPageView(
        items=[
            TrainingHistoryItemView(
                workflow_run_id=str(row["workflow_run_id"]),
                run_version=int(row["version"]),
                run_kind="practice",
                completed_at=row["updated_at"],
                difficulty_rating=(
                    str(row["difficulty_rating"]) if row["difficulty_rating"] is not None else None
                ),
                completed_task_count=task_stats.get(str(row["workflow_run_id"]), (0, 0))[0],
                supported_task_count=task_stats.get(str(row["workflow_run_id"]), (0, 0))[1],
                matched_content_version_id=matched_versions.get(str(row["workflow_run_id"])),
            )
            for row in rows
        ],
        page=page,
        page_size=page_size,
        total_items=total_items,
        total_pages=total_pages,
        summary=TrainingHistorySummaryView(
            completed_sessions=total_items,
            independent_sessions=independent_sessions,
            completed_tasks=completed_tasks,
            supported_tasks=supported_tasks,
            completed_last_7_days=completed_last_7_days,
        ),
    )


async def _task_stats(
    connection: AsyncConnection, run_ids: list[str]
) -> dict[str, tuple[int, int]]:
    if not run_ids:
        return {}
    rows = (
        await connection.execute(
            sa.select(
                tables.run_task_completion_events.c.workflow_run_id,
                sa.func.count().label("completed"),
                sa.func.count()
                .filter(tables.run_task_completion_events.c.highest_hint_level > 0)
                .label("supported"),
            )
            .join(
                tables.learning_tasks,
                tables.learning_tasks.c.task_id == tables.run_task_completion_events.c.task_id,
            )
            .where(
                tables.run_task_completion_events.c.workflow_run_id.in_(run_ids),
                tables.learning_tasks.c.state == "completed",
            )
            .group_by(tables.run_task_completion_events.c.workflow_run_id)
        )
    ).all()
    return {str(row.workflow_run_id): (int(row.completed), int(row.supported)) for row in rows}


async def _matched_versions(connection: AsyncConnection, run_ids: list[str]) -> dict[str, str]:
    if not run_ids:
        return {}
    rows = (
        await connection.execute(
            sa.select(
                tables.run_task_refs.c.workflow_run_id,
                tables.run_task_refs.c.content_version_id,
            )
            .where(
                tables.run_task_refs.c.workflow_run_id.in_(run_ids),
                tables.run_task_refs.c.role.in_(
                    stage.value
                    for stage in RunStage
                    if stage.learner_stage is RunStage.MATCHED_READING
                ),
            )
            .order_by(tables.run_task_refs.c.assigned_at)
        )
    ).all()
    return {str(row.workflow_run_id): str(row.content_version_id) for row in rows}


async def _all_task_stats(connection: AsyncConnection, learner_id: str) -> tuple[int, int, int]:
    events = tables.run_task_completion_events
    tasks = tables.learning_tasks
    runs = tables.workflow_runs
    per_run = (
        sa.select(
            events.c.workflow_run_id,
            sa.func.count().filter(tasks.c.state == "completed").label("completed"),
            sa.func.count()
            .filter(tasks.c.state == "completed", events.c.highest_hint_level > 0)
            .label("supported"),
            sa.func.bool_and(
                sa.and_(tasks.c.state == "completed", events.c.highest_hint_level == 0)
            ).label("independent"),
        )
        .select_from(
            events.join(runs, runs.c.workflow_run_id == events.c.workflow_run_id).join(
                tasks, tasks.c.task_id == events.c.task_id
            )
        )
        .where(runs.c.learner_id == learner_id, runs.c.state == "completed")
        .group_by(events.c.workflow_run_id)
        .subquery()
    )
    row = (
        await connection.execute(
            sa.select(
                sa.func.coalesce(sa.func.sum(per_run.c.completed), 0),
                sa.func.coalesce(sa.func.sum(per_run.c.supported), 0),
                sa.func.count().filter(per_run.c.independent),
            )
        )
    ).one()
    return int(row[0]), int(row[1]), int(row[2])
