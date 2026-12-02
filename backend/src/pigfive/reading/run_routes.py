import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter, Header, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.tools import (
    ToolActorType,
    ToolContext,
    ToolExecutor,
    ToolResult,
    ToolStatus,
    runtime_registry,
)
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.agent.tools.tool_usage import SqlAlchemyToolUsagePort
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.learner_assessment.readings import record_reading_evidence
from pigfive.materials.personalized_reading_content import (
    is_direct_article_import,
    is_reading_material_validated,
    owned_material_row,
)
from pigfive.materials.personalized_reading_content import (
    material_ref as personalized_material_ref,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.learner_level_service import enqueue_level_assessment, latest_level_assessment
from pigfive.progress.learning_evidence_service import (
    record_personalized_run_evidence,
)
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask
from pigfive.reading.commands import CreateTask
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.matching import (
    ConservativeMaterialMatcher,
    MatchDecision,
    least_recent_material_candidates,
)
from pigfive.reading.models import (
    ActorType,
    LearnerProfileSnapshot,
    MaterialRef,
    TaskState,
    TaskType,
)
from pigfive.reading.repository import VerticalSliceRepository
from pigfive.reading.run import (
    AdvanceVerticalSliceRun,
    CompleteVerticalSliceRun,
    CreateVerticalSliceRun,
    RecordDifficultyFeedback,
    ReserveNextTask,
    RunLifecycle,
    RunStage,
    RunTransition,
    VerticalSliceRun,
)
from pigfive.reading.run_evidence import freeze_task_reading_evidence
from pigfive.reading.run_repository import (
    RunNotFoundError,
    VerticalSliceRunRepository,
    latest_reading_run_id,
)
from pigfive.reading.schemas import (
    AdvanceRunRequest,
    ContinueRunRequest,
    CreateRunRequest,
    DifficultyFeedbackRequest,
    LearnerResumeWorkspaceView,
    LearnerRunView,
    LearnerWorkspaceView,
    NextTaskPlaceholderRequest,
)
from pigfive.reading.workspace_projection import run_view, workspace_view

learner_run_router = APIRouter(prefix="/v1/runs", tags=["vertical-slice-runs"])
task_repository = VerticalSliceRepository()
run_repository = VerticalSliceRunRepository(task_repository)
content_catalog = LocalContentCatalog()
matcher = ConservativeMaterialMatcher()
workflow_tool_executor = ToolExecutor(runtime_registry)
RunIdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
]


@learner_run_router.post("", response_model=LearnerRunView, status_code=201)
async def create_run(
    request: Request,
    body: CreateRunRequest,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    identity: LearnerIdentity = request.state.learner_identity
    scoped_idempotency_key = _learner_idempotency_key(identity.learner_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, scoped_idempotency_key, body, "create_run")
        if replay is not None:
            return run_view(replay, replayed=True)
        now = datetime.now(UTC)
        await ensure_identity_learner(connection, identity, now)
        await _lock_training_successor(connection, identity.learner_id)
        active_id = await latest_reading_run_id(connection, identity.learner_id, completed=False)
        if active_id is not None:
            run = await run_repository.load(connection, active_id)
            await run_repository.record_idempotency(
                connection,
                scoped_idempotency_key,
                _request_hash(body),
                "create_run",
                active_id,
                now,
            )
            return run_view(run, replayed=True)
        predecessor = await _latest_completed_run(connection, identity.learner_id)
        run, replayed = await _start_catalog_reading(
            connection,
            identity.learner_id,
            predecessor,
            now,
            idempotency_key=scoped_idempotency_key,
            request_hash=_request_hash(body),
            command_name="create_run",
        )
    return run_view(run, replayed=replayed)


@learner_run_router.post(
    "/{workflow_run_id}/continue",
    response_model=LearnerRunView,
    status_code=201,
)
async def continue_run(
    workflow_run_id: str,
    body: ContinueRunRequest,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    idempotency_key = _run_idempotency_key(workflow_run_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "continue_run")
        if replay is not None:
            return run_view(replay, replayed=True)
        predecessor = await run_repository.load(connection, workflow_run_id)
        predecessor.require_version(body.expected_version)
        if predecessor.lifecycle is not RunLifecycle.COMPLETED:
            raise DomainError(
                PublicErrorCode.SESSION_CONFLICT,
                "practice_requires_completed_predecessor",
                predecessor.version,
            )
        await _lock_training_successor(connection, predecessor.learner_id)
        existing = await run_repository.load_successor(connection, workflow_run_id)
        if existing is not None:
            return run_view(existing, replayed=True)

        active_id = await latest_reading_run_id(connection, predecessor.learner_id, completed=False)
        if active_id is not None:
            active = await run_repository.load(connection, active_id)
            await run_repository.record_idempotency(
                connection,
                idempotency_key,
                _request_hash(body),
                "continue_run",
                active_id,
                datetime.now(UTC),
            )
            return run_view(active, replayed=True)

        run, replayed = await _start_catalog_reading(
            connection,
            predecessor.learner_id,
            predecessor,
            datetime.now(UTC),
            idempotency_key=idempotency_key,
            request_hash=_request_hash(body),
            command_name="continue_run",
        )
    return run_view(run, replayed=replayed)


@learner_run_router.post(
    "/personalized/{material_id}",
    response_model=LearnerWorkspaceView,
    status_code=201,
)
async def start_personalized_reading_run(
    material_id: str,
    request: Request,
    idempotency_key: RunIdempotencyKey,
) -> LearnerWorkspaceView:
    """Start generated content inside the standard matched-reading workflow."""
    identity: LearnerIdentity = request.state.learner_identity
    scoped_key = _learner_idempotency_key(identity.learner_id, idempotency_key)
    request_hash = sha256(f"start_personalized_reading:{material_id}".encode()).hexdigest()
    async with get_engine().begin() as connection:
        replay = await run_repository.find_replay(
            connection,
            idempotency_key=scoped_key,
            request_hash=request_hash,
            command_name="start_personalized_reading",
        )
        if replay is not None:
            return await workspace_view(connection, replay, task_repository, content_catalog)
        await _lock_training_successor(connection, identity.learner_id)
        row = await owned_material_row(connection, identity.learner_id, material_id)
        if row is None:
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_training_material_not_found",
            )
        if (
            row["status"] == "awaiting_review"
            or row["quality_status"] == "semantic_review_required"
        ):
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_training_material_quality_review_required",
            )
        if row["status"] not in {"ready", "in_progress", "completed"}:
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_training_material_not_ready",
            )
        direct_import = is_direct_article_import(row)
        if not direct_import and row["quality_status"] != "semantic_reviewed":
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_training_material_quality_review_required",
            )
        if not is_reading_material_validated(row):
            raise DomainError(
                PublicErrorCode.CONTENT_NOT_ELIGIBLE,
                "personalized_training_material_package_incomplete",
            )
        active_id = await latest_reading_run_id(connection, identity.learner_id, completed=False)
        if active_id is not None:
            active = await run_repository.load(connection, active_id)
            if row["active_workflow_run_id"] == active_id:
                await run_repository.record_idempotency(
                    connection,
                    scoped_key,
                    request_hash,
                    "start_personalized_reading",
                    active_id,
                    datetime.now(UTC),
                )
                return await workspace_view(connection, active, task_repository, content_catalog)
            raise DomainError(
                PublicErrorCode.SESSION_CONFLICT,
                "active_training_must_be_resumed_before_personalized_training",
                active.version,
            )

        now = datetime.now(UTC)
        predecessor = await _latest_completed_run(connection, identity.learner_id)
        profile = await _practice_profile(connection, identity.learner_id, predecessor, now)
        material = personalized_material_ref(row)
        decision = MatchDecision(
            decision_id=_id("match_decision"),
            learner_snapshot_id=profile.learner_snapshot_id,
            candidate_version_ids=(material.content_version_id,),
            selected_content_version_id=material.content_version_id,
            policy_version="learner_selected_personalized_reading_v1",
            conservative=True,
            reason_codes=(
                "learner_selected_queue_material",
                f"personalized_reading_{row['source_kind']}",
                "existing_reading_lab_reused",
            ),
            created_at=now,
        )
        run, _ = await _create_reading_run(
            connection,
            identity.learner_id,
            profile,
            material,
            now,
            predecessor_id=predecessor.workflow_run_id if predecessor else None,
            decision=decision,
            idempotency_key=scoped_key,
            request_hash=request_hash,
            command_name="start_personalized_reading",
            imported_reading=direct_import,
        )
        await connection.execute(
            tables.personalized_training_materials.update()
            .where(tables.personalized_training_materials.c.material_id == material_id)
            .values(
                status="in_progress",
                active_workflow_run_id=run.workflow_run_id,
                started_at=sa.func.coalesce(
                    tables.personalized_training_materials.c.started_at,
                    now,
                ),
                completed_at=None,
                updated_at=now,
            )
        )
        return await workspace_view(connection, run, task_repository, content_catalog)


@learner_run_router.get("/{workflow_run_id}", response_model=LearnerRunView)
async def get_run(workflow_run_id: str) -> LearnerRunView:
    async with get_engine().connect() as connection:
        run = await run_repository.load(connection, workflow_run_id)
    return run_view(run)


@learner_run_router.get("/{workflow_run_id}/workspace", response_model=LearnerWorkspaceView)
async def get_run_workspace(workflow_run_id: str) -> LearnerWorkspaceView:
    async with get_engine().connect() as connection:
        run = await run_repository.load(connection, workflow_run_id)
        return await workspace_view(connection, run, task_repository, content_catalog)


@learner_run_router.get(
    "/{workflow_run_id}/resume-workspace",
    response_model=LearnerResumeWorkspaceView,
)
async def get_resume_workspace(workflow_run_id: str) -> LearnerResumeWorkspaceView:
    """Resolve a disposable browser resume pointer without turning expiry into an HTTP error."""
    async with get_engine().connect() as connection:
        try:
            run = await run_repository.load(connection, workflow_run_id)
        except RunNotFoundError:
            return LearnerResumeWorkspaceView(available=False, workspace=None)
        return LearnerResumeWorkspaceView(
            available=True,
            workspace=await workspace_view(connection, run, task_repository, content_catalog),
        )


@learner_run_router.post("/{workflow_run_id}/advance", response_model=LearnerRunView)
async def advance_run(
    workflow_run_id: str,
    body: AdvanceRunRequest,
    request: Request,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    idempotency_key = _run_idempotency_key(workflow_run_id, idempotency_key)
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "advance_run")
        if replay is not None:
            return run_view(replay, replayed=True)
        run = await run_repository.load(connection, workflow_run_id)
        run.require_version(body.expected_version)
        current_ref = run.current_task
        if current_ref is None:
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "run_has_no_current_task_to_advance",
                run.version,
            )
        current_task = await task_repository.load(connection, current_ref.task_id)

        async def advance_workflow(_: ToolContext) -> ToolResult[object]:
            _require_completed_current_task(run, current_task)
            now = datetime.now(UTC)
            await freeze_task_reading_evidence(connection, run, current_task, content_catalog, now)
            run_transition = run.advance(
                AdvanceVerticalSliceRun(
                    expected_version=body.expected_version,
                    completed_task_id=current_task.task_id,
                    completed_task_version=current_task.version,
                    highest_hint_level=current_task.highest_hint_level,
                    now=now,
                    ended_early=current_task.state is TaskState.ENDED_EARLY,
                )
            )
            saved_run, replayed = await run_repository.save(
                connection,
                run,
                run_transition,
                idempotency_key=idempotency_key,
                request_hash=_request_hash(body),
                command_name="advance_run",
                actor=ActorType.LEARNER,
            )
            return ToolResult(
                status=ToolStatus.SUCCEEDED,
                data=run_view(saved_run, replayed=replayed),
                version_before=run.version,
                version_after=saved_run.version,
                side_effect_ids=[saved_run.workflow_run_id],
            )

        request_digest = _request_hash(body)
        tool_result = await workflow_tool_executor.execute(
            "workflow.advance.v1",
            ToolContext(
                trace_id=f"tool_trace_{uuid4().hex}",
                workflow_run_id=run.workflow_run_id,
                learner_id=identity.learner_id,
                actor_type=ToolActorType.SYSTEM,
                run_stage=run.stage.learner_stage.value,
                task_type=current_task.task_type.learner_type.value,
                expected_run_version=body.expected_version,
                idempotency_key=idempotency_key,
                invocation_key=sha256(
                    f"workflow.advance.v1:{run.workflow_run_id}:{body.expected_version}:{request_digest}".encode()
                ).hexdigest(),
                deadline_at=datetime.now(UTC) + timedelta(seconds=20),
            ),
            advance_workflow,
            payload=body.model_dump(mode="json"),
            usage_port=SqlAlchemyToolUsagePort(connection),
            audit_port=SqlAlchemyToolAuditPort(connection),
            policy_port=SqlAlchemyToolPolicyPort(connection),
        )
        if tool_result.status is not ToolStatus.SUCCEEDED or tool_result.data is None:
            raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, tool_result.reason_codes[0])
        return LearnerRunView.model_validate(tool_result.data)


@learner_run_router.post("/{workflow_run_id}/difficulty-feedback", response_model=LearnerRunView)
async def record_run_difficulty(
    workflow_run_id: str,
    body: DifficultyFeedbackRequest,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    idempotency_key = _run_idempotency_key(workflow_run_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "record_run_difficulty")
        if replay is not None:
            return run_view(replay, replayed=True)
        run = await run_repository.load(connection, workflow_run_id)
        transition = run.record_difficulty_feedback(
            RecordDifficultyFeedback(
                expected_version=body.expected_version,
                rating=body.rating,
                skipped=body.skipped,
                now=datetime.now(UTC),
            )
        )
        saved, replayed = await _save_run(
            connection,
            run,
            transition,
            idempotency_key,
            body,
            "record_run_difficulty",
        )
        if not replayed:
            await enqueue_level_assessment(
                connection,
                learner_id=saved.learner_id,
                workflow_run_id=saved.workflow_run_id,
                trigger_kind="difficulty_feedback",
                trigger_key=f"difficulty_feedback:{saved.workflow_run_id}",
                now=saved.updated_at,
            )
    return run_view(saved, replayed=replayed)


@learner_run_router.post("/{workflow_run_id}/next-task-placeholder", response_model=LearnerRunView)
async def reserve_run_next_task(
    workflow_run_id: str,
    body: NextTaskPlaceholderRequest,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    idempotency_key = _run_idempotency_key(workflow_run_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "reserve_run_next_task")
        if replay is not None:
            return run_view(replay, replayed=True)
        run = await run_repository.load(connection, workflow_run_id)
        transition = run.reserve_next_task(
            ReserveNextTask(
                expected_version=body.expected_version,
                placeholder_id=_id("next_task_placeholder"),
                planned_task_type=body.planned_task_type,
                reason_code=body.reason_code,
                now=datetime.now(UTC),
            )
        )
        saved, replayed = await _save_run(
            connection,
            run,
            transition,
            idempotency_key,
            body,
            "reserve_run_next_task",
        )
    return run_view(saved, replayed=replayed)


@learner_run_router.post("/{workflow_run_id}/complete", response_model=LearnerRunView)
async def complete_run(
    workflow_run_id: str,
    body: AdvanceRunRequest,
    idempotency_key: RunIdempotencyKey,
) -> LearnerRunView:
    idempotency_key = _run_idempotency_key(workflow_run_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "complete_run")
        if replay is not None:
            return run_view(replay, replayed=True)
        run = await run_repository.load(connection, workflow_run_id)
        transition = run.complete(
            CompleteVerticalSliceRun(body.expected_version, datetime.now(UTC))
        )
        saved, replayed = await _save_run(
            connection, run, transition, idempotency_key, body, "complete_run"
        )
        await record_personalized_run_evidence(
            connection,
            learner_id=saved.learner_id,
            run=saved,
        )
        await record_reading_evidence(connection, saved)
        await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.active_workflow_run_id
                == saved.workflow_run_id
            )
            .values(
                status="completed",
                completed_at=saved.updated_at,
                updated_at=saved.updated_at,
            )
        )
    return run_view(saved, replayed=replayed)


async def _start_catalog_reading(
    connection: AsyncConnection,
    learner_id: str,
    predecessor: VerticalSliceRun | None,
    now: datetime,
    *,
    idempotency_key: str,
    request_hash: str,
    command_name: str,
) -> tuple[VerticalSliceRun, bool]:
    profile = await _practice_profile(connection, learner_id, predecessor, now)
    candidates = content_catalog.candidates_for(TaskType.MATCHED_READING)
    if not candidates:
        raise DomainError(PublicErrorCode.CONTENT_NOT_ELIGIBLE, "no_eligible_reading_material")
    recent_versions = await run_repository.matched_content_history(connection, learner_id)
    selected_candidates = least_recent_material_candidates(candidates, recent_versions)
    exposure_reason = (
        "unseen_material_preferred"
        if selected_candidates[0].content_version_id not in recent_versions
        else "least_recent_material_reused"
    )
    previous_hint_level = (
        next(
            (
                ref.highest_hint_level
                for ref in reversed(predecessor.task_refs)
                if (
                    ref.role.learner_stage is RunStage.MATCHED_READING
                    and ref.completed_at is not None
                    and not ref.ended_early
                )
            ),
            None,
        )
        if predecessor is not None
        else None
    )
    decision = matcher.select(
        decision_id=_id("match_decision"),
        profile=profile,
        candidates=selected_candidates,
        now=now,
        previous_hint_level=previous_hint_level,
    )
    decision = replace(decision, reason_codes=(*decision.reason_codes, exposure_reason))
    return await _create_reading_run(
        connection,
        learner_id,
        profile,
        content_catalog.material_by_version(decision.selected_content_version_id),
        now,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        command_name=command_name,
        predecessor_id=predecessor.workflow_run_id if predecessor is not None else None,
        decision=decision,
    )


def _require_completed_current_task(run: VerticalSliceRun, task: LearningTask) -> None:
    if task.workflow_run_id != run.workflow_run_id or task.state not in {
        TaskState.COMPLETED,
        TaskState.ENDED_EARLY,
    }:
        raise DomainError(
            PublicErrorCode.SAVE_NOT_CONFIRMED,
            "current_run_task_is_not_completed",
            run.version,
        )


async def _create_reading_run(
    connection: AsyncConnection,
    learner_id: str,
    profile: LearnerProfileSnapshot,
    material: MaterialRef,
    now: datetime,
    *,
    idempotency_key: str,
    request_hash: str,
    command_name: str,
    predecessor_id: str | None = None,
    decision: MatchDecision,
    imported_reading: bool = False,
) -> tuple[VerticalSliceRun, bool]:
    run_id = _id("workflow_run")
    task_id = _id("task")
    task_transition = LearningTask.create(
        CreateTask(
            task_id=task_id,
            workflow_run_id=run_id,
            task_type=TaskType.MATCHED_READING,
            learner_profile=profile,
            material=material,
            assignment_id=_id("assignment"),
            now=now,
            imported_reading=imported_reading,
        )
    )
    run_transition = VerticalSliceRun.create(
        CreateVerticalSliceRun(
            workflow_run_id=run_id,
            learner_id=learner_id,
            learner_profile=profile,
            initial_task_id=task_id,
            initial_content_version_id=material.content_version_id,
            predecessor_run_id=predecessor_id,
            initial_match_decision=decision,
            now=now,
        )
    )
    return await run_repository.create_with_task(
        connection,
        run_transition,
        task_transition,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        command_name=command_name,
        actor=ActorType.LEARNER,
    )


async def _latest_completed_run(
    connection: AsyncConnection, learner_id: str
) -> VerticalSliceRun | None:
    predecessor_id = await latest_reading_run_id(connection, learner_id, completed=True)
    if predecessor_id is None:
        return None
    return await run_repository.load(connection, predecessor_id)


async def _practice_profile(
    connection: AsyncConnection,
    learner_id: str,
    predecessor: VerticalSliceRun | None,
    now: datetime,
) -> LearnerProfileSnapshot:
    evidence_count = 0
    if predecessor is not None:
        evidence_count = predecessor.learner_profile.evidence_count + sum(
            item.completed_at is not None and not item.ended_early for item in predecessor.task_refs
        )
    level_assessment = await latest_level_assessment(connection, learner_id)
    return LearnerProfileSnapshot(
        learner_snapshot_id=_id("learner_snapshot"),
        evidence_count=evidence_count,
        confidence_band=(
            level_assessment.confidence_band
            if level_assessment is not None
            else ("medium" if evidence_count >= 2 else "low")
        ),
        current_level=level_assessment.overall_level if level_assessment is not None else None,
        created_at=now,
    )


async def _lock_training_successor(connection: AsyncConnection, learner_id: str) -> None:
    """Serialize the learner's starts so they share one active reading session."""
    await connection.execute(
        sa.select(tables.learners.c.learner_id)
        .where(tables.learners.c.learner_id == learner_id)
        .with_for_update()
    )


async def _save_run(
    connection: AsyncConnection,
    previous: VerticalSliceRun,
    transition: RunTransition,
    idempotency_key: str,
    body: BaseModel,
    command_name: str,
) -> tuple[VerticalSliceRun, bool]:
    return await run_repository.save(
        connection,
        previous,
        transition,
        idempotency_key=idempotency_key,
        request_hash=_request_hash(body),
        command_name=command_name,
        actor=ActorType.LEARNER,
    )


async def _find_replay(
    connection: AsyncConnection,
    idempotency_key: str,
    body: BaseModel,
    command_name: str,
) -> VerticalSliceRun | None:
    return await run_repository.find_replay(
        connection,
        idempotency_key=idempotency_key,
        request_hash=_request_hash(body),
        command_name=command_name,
    )


def _request_hash(body: BaseModel) -> str:
    value = json.dumps(body.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    return sha256(value.encode("utf-8")).hexdigest()


def _learner_idempotency_key(learner_id: str, idempotency_key: str) -> str:
    digest = sha256(f"{learner_id}:{idempotency_key}".encode()).hexdigest()
    return f"learner-create:{digest}"


def _run_idempotency_key(workflow_run_id: str, idempotency_key: str) -> str:
    digest = sha256(f"{workflow_run_id}:{idempotency_key}".encode()).hexdigest()
    return f"reading-run:{digest}"


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"
