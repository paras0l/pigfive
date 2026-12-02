"""Learner-owned training material queue endpoints."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

import sqlalchemy as sa
from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.agents.grammar_curriculum import build_objective_bundle
from pigfive.agent.memory import MemoryAccessContext, MemoryQuery
from pigfive.agent.memory.agent_memory import obsidian_memory
from pigfive.agent.memory.agent_working_memory import working_memory
from pigfive.agent.workflows import stable_thread_id
from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.integrations.obsidian.study_topic_schedule import StudyCardSelection
from pigfive.integrations.obsidian.study_topics import resolve_study_card
from pigfive.materials.content_quality import stable_content_hash
from pigfive.materials.generation_failures import (
    MaterialGenerationIssue,
    current_material_issue_event,
    current_material_issue_event_filter,
    material_generation_issue,
)
from pigfive.materials.generation_progress import (
    MaterialGenerationProgress,
    load_material_generation_progress,
)
from pigfive.materials.grammar_curriculum_service import plan_next_grammar_target
from pigfive.materials.personalized_operations import (
    material_adaptation_profile,
    material_memory_invocation_key,
    new_material_job,
)
from pigfive.materials.personalized_reading_content import (
    ARTICLE_IMPORT_VERSION,
    is_direct_article_import,
    is_reading_material_validated,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.errors import DomainError
from pigfive.reading.run_repository import latest_reading_run_id
from pigfive.reading.schemas import IMPORTED_EXERCISE_TEXT_LIMIT, ImportedExercise

training_material_router = APIRouter(prefix="/v1/training-materials", tags=["training-materials"])
_LOGGER = logging.getLogger(__name__)
_DEFAULT_IMPORT_GOAL = "理解文章并练习原文证据定位"


class PersonalizedTrainingMaterialView(BaseModel):
    material_id: str
    title: str
    paragraphs: list[str]
    focus_points: list[str]
    source_context_count: int
    source_kind: Literal["agent_generated", "imported"]
    request_origin: Literal["automatic_due", "learner_generated", "learner_imported"]
    imported_exercise_count: int | None = None
    training_eligible: bool
    start_block_reason: (
        Literal[
            "active_training",
            "material_not_ready",
            "quality_review_required",
        ]
        | None
    )
    status: str
    quality_status: str
    failure_reason: str | None
    generation_issue: MaterialGenerationIssue | None = None
    generation_elapsed_ms: int | None = None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TrainingMaterialPage(BaseModel):
    items: list[PersonalizedTrainingMaterialView]
    page: int
    page_size: int
    total_items: int
    total_pages: int


class PersonalizedMaterialGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(default="练习英语阅读与语法", max_length=240)
    kinds: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("goal")
    @classmethod
    def normalized_goal(cls, value: str) -> str:
        return " ".join(value.strip().split()) or "练习英语阅读与语法"

    @field_validator("kinds")
    @classmethod
    def valid_kinds(cls, values: list[str]) -> list[str]:
        allowed = {
            "vocabulary",
            "grammar",
            "writing_expression",
            "reading_skill",
            "exam_skill",
            "writing_skill",
        }
        if any(value not in allowed for value in values):
            raise ValueError("personalized_material_kind_invalid")
        return list(dict.fromkeys(values))


class ImportedArticleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=30_000)
    goal: str = Field(default=_DEFAULT_IMPORT_GOAL, max_length=240)
    exercises: list[ImportedExercise] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def normalized_title(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("imported_article_text_required")
        return normalized

    @field_validator("goal")
    @classmethod
    def normalized_goal(cls, value: str) -> str:
        return " ".join(value.strip().split()) or _DEFAULT_IMPORT_GOAL

    @field_validator("content")
    @classmethod
    def normalized_content(cls, value: str) -> str:
        normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            raise ValueError("imported_article_content_required")
        return normalized

    @field_validator("exercises")
    @classmethod
    def valid_exercise_list(cls, exercises: list[ImportedExercise]) -> list[ImportedExercise]:
        if len({exercise.number for exercise in exercises}) != len(exercises):
            raise ValueError("imported_exercise_duplicate_number")
        size = sum(
            len(exercise.prompt) + sum(len(option.text) for option in exercise.options)
            for exercise in exercises
        )
        if size > IMPORTED_EXERCISE_TEXT_LIMIT:
            raise ValueError("imported_exercise_text_too_long")
        return exercises


def _material_view(
    row: Mapping[str, Any],
    *,
    active_workflow_run_id: str | None,
    events: Mapping[str, Mapping[str, Any]] | None = None,
) -> PersonalizedTrainingMaterialView:
    owns_active_run = (
        active_workflow_run_id is not None
        and str(row["active_workflow_run_id"] or "") == active_workflow_run_id
    )
    material_status = str(row["status"])
    material_ready = material_status in {"ready", "in_progress", "completed"}
    validated = is_reading_material_validated(row)
    training_eligible = (
        material_ready and validated and (active_workflow_run_id is None or owns_active_run)
    )
    start_block_reason: (
        Literal[
            "active_training",
            "material_not_ready",
            "quality_review_required",
        ]
        | None
    ) = None
    if (
        material_status == "awaiting_review"
        or str(row["quality_status"]) == "semantic_review_required"
    ):
        start_block_reason = "quality_review_required"
    elif not material_ready:
        start_block_reason = "material_not_ready"
    elif not validated:
        start_block_reason = "quality_review_required"
    elif not training_eligible:
        start_block_reason = "active_training"
    result_events = events or {}
    issue_event = current_material_issue_event(row, result_events.values())
    issue = material_generation_issue(row, issue_event)
    failed = issue is not None and issue.retry_at is None
    finished_event = (
        result_events.get("semantic_review_approved")
        if material_ready
        else issue_event
        if failed
        else None
    )
    return PersonalizedTrainingMaterialView(
        material_id=str(row["material_id"]),
        title=str(row["title"]),
        paragraphs=list(row["paragraphs"]),
        focus_points=list(row["focus_points"]),
        source_context_count=len(row["source_context_ids"]),
        source_kind=str(row["source_kind"]),
        request_origin=str(row["request_origin"]),
        imported_exercise_count=(
            len(row["question_bank"]) if is_direct_article_import(row) else None
        ),
        training_eligible=training_eligible,
        start_block_reason=start_block_reason,
        status=material_status,
        quality_status=str(row["quality_status"]),
        failure_reason=issue.message if issue is not None and failed else None,
        generation_issue=issue,
        generation_elapsed_ms=_generation_elapsed_ms(
            row["created_at"], finished_event, result_events.get("manual_retry_requested")
        ),
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _generation_elapsed_ms(
    submitted_at: datetime,
    finished_event: Mapping[str, Any] | None,
    retry: Mapping[str, Any] | None,
) -> int | None:
    if finished_event is None:
        return None
    if retry is not None:
        submitted_at = retry["occurred_at"]
    finished_at = finished_event["occurred_at"]
    return (
        round((finished_at - submitted_at).total_seconds() * 1000)
        if finished_at >= submitted_at
        else None
    )


async def _latest_generation_events(
    connection: AsyncConnection,
    material_ids: list[str],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Collect persisted attempt endpoints for the learner's visible cards in one query."""
    if not material_ids:
        return {}
    event = tables.personalized_material_events
    material = tables.personalized_training_materials
    columns = event.c
    events = (
        (
            await connection.execute(
                sa.select(
                    columns.event_id,
                    columns.material_id,
                    columns.event_type,
                    columns.detail,
                    columns.occurred_at,
                )
                .select_from(event.join(material, columns.material_id == material.c.material_id))
                .where(
                    columns.material_id.in_(material_ids),
                    sa.or_(
                        columns.event_type.in_(
                            ("semantic_review_approved", "manual_retry_requested")
                        ),
                        current_material_issue_event_filter(),
                    ),
                )
                .distinct(columns.material_id, columns.event_type)
                .order_by(
                    columns.material_id,
                    columns.event_type,
                    columns.occurred_at.desc(),
                    columns.event_id.desc(),
                )
            )
        )
        .mappings()
        .all()
    )
    by_material: dict[str, dict[str, dict[str, Any]]] = {}
    for row in events:
        by_material.setdefault(str(row["material_id"]), {})[str(row["event_type"])] = dict(row)
    return by_material


async def _owned_material(
    connection: AsyncConnection, learner_id: str, material_id: str, *, for_update: bool = False
) -> sa.RowMapping:
    query = sa.select(tables.personalized_training_materials).where(
        tables.personalized_training_materials.c.material_id == material_id,
        tables.personalized_training_materials.c.learner_id == learner_id,
    )
    if for_update:
        query = query.with_for_update()
    row = (await connection.execute(query)).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="training_material_not_found")
    return row


def _visible_materials(learner_id: str) -> sa.Select:
    material = tables.personalized_training_materials
    return sa.select(material).where(
        material.c.learner_id == learner_id,
        sa.not_(
            sa.and_(
                material.c.request_origin == "automatic_due",
                material.c.status.in_(("generation_failed", "rejected")),
            )
        ),
    )


def _material_order() -> tuple[sa.ColumnElement, ...]:
    material = tables.personalized_training_materials
    return (
        sa.case(
            (material.c.status == "in_progress", 0),
            (material.c.status == "ready", 1),
            else_=2,
        ),
        material.c.created_at.desc(),
        material.c.material_id.desc(),
    )


async def _material_list_views(
    connection: AsyncConnection, learner_id: str, rows: list[sa.RowMapping]
) -> list[PersonalizedTrainingMaterialView]:
    if not rows:
        return []
    active_workflow_run_id = await latest_reading_run_id(connection, learner_id, completed=False)
    generation_events = await _latest_generation_events(
        connection, [str(row["material_id"]) for row in rows]
    )
    return [
        _material_view(
            row,
            active_workflow_run_id=active_workflow_run_id,
            events=generation_events.get(str(row["material_id"])),
        )
        for row in rows
    ]


@training_material_router.get("", response_model=list[PersonalizedTrainingMaterialView])
async def list_training_materials(
    request: Request,
    include_material_id: Annotated[list[str] | None, Query(max_length=30)] = None,
) -> list[PersonalizedTrainingMaterialView]:
    identity: LearnerIdentity = request.state.learner_identity
    material = tables.personalized_training_materials
    visible_materials = _visible_materials(identity.learner_id)
    async with get_engine().connect() as connection:
        await connection.execution_options(isolation_level="REPEATABLE READ")
        rows = list(
            (await connection.execute(visible_materials.order_by(*_material_order()).limit(30)))
            .mappings()
            .all()
        )
        extra_ids = set(include_material_id or ()) - {str(row["material_id"]) for row in rows}
        if extra_ids:
            extra = await connection.execute(
                visible_materials.where(material.c.material_id.in_(extra_ids))
            )
            rows.extend(extra.mappings().all())
        return await _material_list_views(connection, identity.learner_id, rows)


@training_material_router.get("/page", response_model=TrainingMaterialPage)
async def list_training_material_page(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=30)] = 10,
    q: Annotated[str, Query(max_length=160)] = "",
    locate_material_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
) -> TrainingMaterialPage:
    identity: LearnerIdentity = request.state.learner_identity
    material = tables.personalized_training_materials
    visible = _visible_materials(identity.learner_id)
    title_query = q.strip()
    if title_query:
        generated_title = sa.case(
            {
                "正在生成个性化阅读": "个性化阅读材料",
                "正在准备到期复习材料": "到期复习材料",
            },
            value=material.c.title,
            else_=material.c.title,
        )
        visible = visible.where(
            sa.or_(
                material.c.title.icontains(title_query, autoescape=True),
                sa.and_(
                    material.c.source_kind == "agent_generated",
                    generated_title.icontains(title_query, autoescape=True),
                ),
            )
        )
    order = _material_order()
    async with get_engine().connect() as connection:
        await connection.execution_options(isolation_level="REPEATABLE READ")
        total = (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(
                    visible.with_only_columns(material.c.material_id).subquery()
                )
            )
            or 0
        )
        total_pages = (total + page_size - 1) // page_size
        if locate_material_id is not None:
            ranked = visible.with_only_columns(
                material.c.material_id,
                sa.func.row_number().over(order_by=order).label("position"),
            ).subquery()
            position = await connection.scalar(
                sa.select(ranked.c.position).where(ranked.c.material_id == locate_material_id)
            )
            if position is None:
                raise HTTPException(status_code=404, detail="training_material_not_found")
            page = (position - 1) // page_size + 1
        page = min(page, max(1, total_pages))
        result = await connection.execute(
            visible.order_by(*order).offset((page - 1) * page_size).limit(page_size)
        )
        items = await _material_list_views(
            connection, identity.learner_id, list(result.mappings().all())
        )
    return TrainingMaterialPage(
        items=items, page=page, page_size=page_size, total_items=total, total_pages=total_pages
    )


@training_material_router.get("/{material_id}/progress", response_model=MaterialGenerationProgress)
async def get_material_generation_progress(
    material_id: str, request: Request
) -> MaterialGenerationProgress:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        progress = await load_material_generation_progress(
            connection, learner_id=identity.learner_id, material_id=material_id
        )
    if progress is None:
        raise HTTPException(status_code=404, detail="training_material_not_found")
    return progress


@training_material_router.api_route(
    "/{material_id}/status",
    methods=["POST", "PUT", "PATCH"],
    deprecated=True,
    include_in_schema=False,
)
async def reject_legacy_material_status_update(material_id: str, request: Request) -> None:
    """Turn stale-client 404s into an explicit reload instruction without mutating state."""
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        await _owned_material(connection, identity.learner_id, material_id)
    raise DomainError(
        PublicErrorCode.SESSION_CONFLICT,
        "legacy_training_material_client_must_reload",
    )


async def _enqueue_generated_material(
    connection: AsyncConnection,
    *,
    learner_id: str,
    material_id: str,
    goal: str,
    kinds: list[str],
    context_ids: list[str],
    objective_bundle: dict[str, Any] | None = None,
) -> PersonalizedTrainingMaterialView:
    now = datetime.now(UTC)
    await connection.execute(
        tables.personalized_training_materials.insert().values(
            {
                **new_material_job(
                    material_id=material_id,
                    learner_id=learner_id,
                    title="正在生成个性化阅读",
                    paragraphs=[],
                    focus_points=[f"目标: {goal}"],
                    goal=goal,
                    origin="learner_generated",
                    kinds=kinds,
                    context_ids=context_ids,
                    now=now,
                ),
                "objective_bundle": objective_bundle or {},
            }
        )
    )
    await connection.execute(
        tables.personalized_material_events.insert().values(
            material_id=material_id,
            event_type="generation_requested",
            stage="requested",
            attempt=None,
            message="学习者已请求 AI 生成阅读材料",
            detail={"source_context_count": len(context_ids), "requested_kinds": kinds},
            occurred_at=now,
        )
    )
    return _material_view(
        dict(await _owned_material(connection, learner_id, material_id)),
        active_workflow_run_id=await latest_reading_run_id(connection, learner_id, completed=False),
    )


async def _lock_generated_material(
    connection: AsyncConnection, learner_id: str, material_id: str
) -> sa.RowMapping | None:
    await connection.execute(
        sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(material_id, 0)))
    )
    materials = tables.personalized_training_materials.c
    return (
        (
            await connection.execute(
                sa.select(tables.personalized_training_materials).where(
                    materials.learner_id == learner_id, materials.material_id == material_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )


@training_material_router.post(
    "/personalized",
    response_model=PersonalizedTrainingMaterialView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_personalized_training_material(
    request: Request,
    body: PersonalizedMaterialGenerationRequest | None = None,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"
        ),
    ] = None,
) -> PersonalizedTrainingMaterialView:
    identity: LearnerIdentity = request.state.learner_identity
    owner = identity.learner_id
    generation = body or PersonalizedMaterialGenerationRequest()
    requested_kinds = frozenset(generation.kinds)
    if idempotency_key is None:
        material_key = uuid4()
    else:
        request_hash = stable_content_hash([owner, idempotency_key])
        material_key = uuid5(NAMESPACE_URL, f"pigfive:material-generation:{request_hash}")
    material_id = f"training_material_{material_key.hex}"
    async with get_engine().begin() as connection:
        if idempotency_key is not None:
            existing = await _lock_generated_material(connection, owner, material_id)
            if existing is not None:
                if (
                    existing["requested_goal"] != generation.goal
                    or frozenset(existing["requested_kinds"]) != requested_kinds
                ):
                    raise DomainError(
                        PublicErrorCode.SESSION_CONFLICT,
                        "idempotency_key_reused_with_different_material_request",
                    )
                events = await _latest_generation_events(connection, [material_id])
                return _material_view(
                    dict(existing),
                    events=events.get(material_id),
                    active_workflow_run_id=await latest_reading_run_id(
                        connection, owner, completed=False
                    ),
                )
        state = await working_memory.load(
            learner_id=owner,
            agent_name="personalized_reading.generate",
            scope="material_generation",
            connection=connection,
        )
        recent_ids = {
            value for value in (state or {}).get("recent_context_ids", []) if isinstance(value, str)
        }
        profile = await material_adaptation_profile(
            connection, learner_id=owner, objective_bundle={}
        )
        plan = await plan_next_grammar_target(
            connection,
            learner_id=owner,
            goal=generation.goal,
            adaptation_level=str(profile["overall_level"]),
        )
        memories = await obsidian_memory.recall(
            MemoryAccessContext(
                learner_id=owner,
                agent_name="personalized_reading.generate",
                invocation_key=material_memory_invocation_key(material_id, automatic_due=False),
            ),
            MemoryQuery(
                text=generation.goal,
                preferred_construction=plan.construction_id,
                kinds=requested_kinds,
                recently_used_memory_ids=frozenset(recent_ids),
                limit=6,
            ),
            connection=connection,
        )
        objective = build_objective_bundle(
            material_id=material_id,
            learner_id=owner,
            source_asset_ids=list(dict.fromkeys(m.asset_id for m in memories if m.asset_id))
            or [f"{material_id}_article"],
            goal=generation.goal,
            adaptation_profile=profile,
            plan=plan,
        )
        queued = await _enqueue_generated_material(
            connection,
            learner_id=owner,
            material_id=material_id,
            goal=generation.goal,
            kinds=generation.kinds,
            context_ids=[memory.memory_id for memory in memories],
            objective_bundle=objective.model_dump(mode="json"),
        )
    remembered_ids = list(
        dict.fromkeys([memory.memory_id for memory in memories] + list(recent_ids))
    )
    try:
        await working_memory.remember(
            learner_id=owner,
            agent_name="personalized_reading.generate",
            scope="material_generation",
            payload={
                "last_goal": generation.goal,
                "recent_context_ids": remembered_ids[:18],
                "last_material_id": material_id,
            },
        )
    except Exception:
        # Preserve the successful response if saving the next request's selection history fails.
        _LOGGER.warning("Could not remember the queued material selection", exc_info=True)
    return queued


@training_material_router.post(
    "/personalized/study-card",
    response_model=PersonalizedTrainingMaterialView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_from_study_card(
    body: StudyCardSelection, request: Request
) -> PersonalizedTrainingMaterialView:
    identity: LearnerIdentity = request.state.learner_identity
    owner = identity.learner_id
    material_key = uuid5(
        NAMESPACE_URL,
        f"pigfive:study-card:{owner}:{body.card_id}:{body.content_hash}:{body.request_id}",
    )
    material_id = f"training_material_{material_key.hex}"
    async with get_engine().begin() as connection:
        existing = await _lock_generated_material(connection, owner, material_id)
        if existing is not None:
            return _material_view(
                dict(existing),
                active_workflow_run_id=await latest_reading_run_id(
                    connection, owner, completed=False
                ),
            )
        card = await resolve_study_card(connection, owner, body)
        if card is None:
            raise HTTPException(status_code=404, detail="study_card_unavailable")
        try:
            context_ids = await obsidian_memory.recall_note_passages(
                connection,
                MemoryAccessContext(
                    learner_id=owner,
                    agent_name="personalized_reading.generate",
                    invocation_key=material_memory_invocation_key(material_id, automatic_due=False),
                ),
                [source.passage_id for source in card.sources[:6]],
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail="study_card_generation_disabled") from exc
        if not context_ids:
            raise HTTPException(status_code=404, detail="study_card_unavailable")
        if card.item.kind == "word":
            goal = "在新文章中使用这张卡里的目标词。用新的句子练习辨认词义与搭配。"
            kinds = ["vocabulary"]
        else:
            goal = "在新文章中练习这张卡涉及的阅读判断。依据新文章里的证据完成作答。"
            kinds = ["reading_skill", "exam_skill"] if card.example.question else []
        return await _enqueue_generated_material(
            connection,
            learner_id=owner,
            material_id=material_id,
            goal=goal,
            kinds=kinds,
            context_ids=context_ids,
        )


@training_material_router.post(
    "/imported",
    response_model=PersonalizedTrainingMaterialView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def import_training_article(
    request: Request,
    body: ImportedArticleRequest,
) -> PersonalizedTrainingMaterialView:
    """Save the supplied article and exercises as one ready-to-read material."""
    identity: LearnerIdentity = request.state.learner_identity
    paragraphs = [block.strip() for block in re.split(r"\n[ \t]*\n", body.content) if block.strip()]
    if not paragraphs:
        raise HTTPException(status_code=422, detail="imported_article_content_required")
    if not 3 <= len(paragraphs) <= 6 or any(len(paragraph) > 5_000 for paragraph in paragraphs):
        raise HTTPException(status_code=422, detail="imported_article_paragraphs_invalid")

    now = datetime.now(UTC)
    material_id = f"training_material_{uuid4().hex}"
    focus_points = [f"目标: {body.goal}", "来源: 学习者导入文章"]
    material = new_material_job(
        material_id=material_id,
        learner_id=identity.learner_id,
        title=body.title,
        paragraphs=paragraphs,
        focus_points=focus_points,
        goal=body.goal,
        origin="learner_imported",
        now=now,
    )
    material.update(
        status="ready",
        quality_status="structurally_validated",
        question_bank=[exercise.model_dump(mode="json") for exercise in body.exercises],
        next_generation_attempt_at=None,
        runtime_kind="explicit_state_machine",
        graph_thread_id=None,
        graph_version=ARTICLE_IMPORT_VERSION,
    )
    async with get_engine().begin() as connection:
        await connection.execute(tables.personalized_training_materials.insert().values(**material))
        await connection.execute(
            tables.personalized_material_events.insert().values(
                material_id=material_id,
                event_type="article_imported",
                stage="ready",
                attempt=None,
                message="学习者已导入文章",
                detail={"paragraph_count": len(paragraphs), "exercise_count": len(body.exercises)},
                occurred_at=now,
            )
        )
        row = await _owned_material(connection, identity.learner_id, material_id)
        active_workflow_run_id = await latest_reading_run_id(
            connection, identity.learner_id, completed=False
        )
    return _material_view(
        row,
        active_workflow_run_id=active_workflow_run_id,
    )


@training_material_router.post(
    "/{material_id}/retry",
    response_model=PersonalizedTrainingMaterialView,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_personalized_training_material(
    material_id: str,
    request: Request,
) -> PersonalizedTrainingMaterialView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        row = await _owned_material(connection, identity.learner_id, material_id, for_update=True)
        if row["status"] not in {"generation_failed", "rejected"}:
            raise HTTPException(status_code=409, detail="training_material_retry_not_allowed")
        graph_thread_id = (
            stable_thread_id(
                "personalized-content",
                f"{material_id}:retry:{uuid4().hex}",
            )
            if row["runtime_kind"] == "langgraph"
            else row["graph_thread_id"]
        )
        await connection.execute(
            tables.model_invocation_ledger.delete().where(
                tables.model_invocation_ledger.c.workflow_run_id == material_id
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
                quality_status="not_evaluated",
                quality_reports=[],
                objective_bundle={},
                question_bank=[],
                grammar_annotations=[],
                graph_thread_id=graph_thread_id,
                started_at=None,
                completed_at=None,
                updated_at=now,
            )
        )
        await connection.execute(
            tables.personalized_material_events.insert().values(
                material_id=material_id,
                event_type="manual_retry_requested",
                stage="requested",
                attempt=None,
                message="学习者已请求重新生成材料",
                detail={},
                occurred_at=now,
            )
        )
        updated = await _owned_material(connection, identity.learner_id, material_id)
        active_workflow_run_id = await latest_reading_run_id(
            connection, identity.learner_id, completed=False
        )
    return _material_view(
        updated,
        active_workflow_run_id=active_workflow_run_id,
    )
