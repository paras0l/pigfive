"""Account-owned, paginated training history projected from workflow facts."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.materials.personalized_reading_content import is_personalized_content
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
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
    material_title: str | None = None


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
        matched_versions, material_titles = await _history_materials(
            connection, identity.learner_id, run_ids
        )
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
                material_title=material_titles.get(str(row["workflow_run_id"])),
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


async def _history_materials(
    connection: AsyncConnection, learner_id: str, run_ids: list[str]
) -> tuple[dict[str, str], dict[str, str | None]]:
    if not run_ids:
        return {}, {}
    refs = tables.run_task_refs
    assignments = tables.task_material_assignments
    materials = tables.personalized_training_materials
    read_version = sa.func.coalesce(assignments.c.content_version_id, refs.c.content_version_id)
    rows = (
        await connection.execute(
            sa.select(
                refs.c.workflow_run_id,
                refs.c.content_version_id,
                read_version.label("read_version"),
                materials.c.title,
            )
            .select_from(
                refs.outerjoin(assignments, assignments.c.task_id == refs.c.task_id).outerjoin(
                    materials,
                    sa.and_(
                        materials.c.material_id == read_version,
                        materials.c.learner_id == learner_id,
                    ),
                )
            )
            .where(
                refs.c.workflow_run_id.in_(run_ids),
                refs.c.role.in_(
                    stage.value
                    for stage in RunStage
                    if stage.learner_stage is RunStage.MATCHED_READING
                ),
            )
            .order_by(refs.c.assigned_at, refs.c.role, assignments.c.ordinal)
        )
    ).all()
    # A reading task can switch passages. Display the final assignment while retaining its match ID.
    latest = {str(row.workflow_run_id): row for row in rows}
    titles = {row.read_version: row.title for row in latest.values()}
    catalog_versions = {
        version
        for version, title in titles.items()
        if title is None and not is_personalized_content(version)
    }
    if catalog_versions:
        titles.update(await asyncio.to_thread(_catalog_titles, catalog_versions))
    return (
        {run_id: row.content_version_id for run_id, row in latest.items()},
        {run_id: titles[row.read_version] for run_id, row in latest.items()},
    )


def _catalog_titles(versions: set[str]) -> dict[str, str]:
    catalog = LocalContentCatalog()
    titles: dict[str, str] = {}
    for version in versions:
        try:
            title = catalog.learner_item(version).get("title")
        except DomainError:
            # A retired passage still has a valid history entry.
            continue
        if isinstance(title, str):
            titles[version] = title
    return titles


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
