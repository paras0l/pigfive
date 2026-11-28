"""Read-only Learning Skill projection for the existing learner task journey."""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, status

from pigfive.agent.skills.catalog import (
    LearningSkill,
    LearningSkillContext,
    LearningSkillSummary,
    build_learning_skill_registry,
)
from pigfive.agent.tools import runtime_registry
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.models import AnnotationKind
from pigfive.reading.repository import VerticalSliceRepository
from pigfive.reading.vocabulary_dictionary import dictionary_word

learning_skill_router = APIRouter(prefix="/v1", tags=["learning-skills"])

_task_repository = VerticalSliceRepository()
_skill_registry = build_learning_skill_registry(runtime_registry)


@learning_skill_router.get(
    "/tasks/{task_id}/learning-skill",
    response_model=LearningSkillSummary | None,
)
async def recommend_learning_skill(task_id: str) -> LearningSkillSummary | None:
    async with get_engine().connect() as connection:
        task = await _task_repository.load(connection, task_id)
        stage = await connection.scalar(
            sa.select(tables.workflow_runs.c.stage).where(
                tables.workflow_runs.c.workflow_run_id == task.workflow_run_id
            )
        )
    if not isinstance(stage, str):
        return None
    annotations = task.current_annotations
    latest = annotations[-1] if annotations else None
    return _skill_registry.recommend(
        LearningSkillContext(
            task_kind=task.task_type.value,
            stage=stage,
            annotation_kinds=tuple(item.kind.value for item in annotations),
            word_analysis_requested=(
                latest is not None
                and latest.kind is AnnotationKind.VOCABULARY
                and dictionary_word(latest.span.text_quote) is not None
            ),
            attempt_count=len(task.current_attempts),
            intervention_count=len(task.interventions),
            revision_count=len(task.revisions),
            highest_hint_level=task.highest_hint_level,
        )
    )


@learning_skill_router.get(
    "/learning-skills/{skill_id}/versions/{version}",
    response_model=LearningSkill,
)
async def learning_skill_detail(skill_id: str, version: str) -> LearningSkill:
    try:
        return _skill_registry.published(skill_id, version)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="learning_skill_version_not_found",
        ) from exc


__all__ = ["learning_skill_router"]
