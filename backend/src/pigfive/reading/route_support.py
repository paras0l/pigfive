import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.memory import MemoryAccessContext, MemoryQuery, MemoryRecord
from pigfive.agent.memory.agent_memory import obsidian_memory
from pigfive.agent.skills.catalog import LearningSkillContext, build_learning_skill_registry
from pigfive.agent.tools import (
    ToolActorType,
    ToolContext,
    ToolResult,
    ToolStatus,
    runtime_registry,
)
from pigfive.materials.personalized_reading_content import (
    grammar_challenge as personalized_grammar_challenge,
)
from pigfive.materials.personalized_reading_content import learner_item as personalized_learner_item
from pigfive.materials.personalized_reading_content import material_row_for_task
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask, Transition
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenge import GrammarChallenge
from pigfive.reading.grammar_challenges import (
    GrammarChallengeState,
    grammar_challenge_view,
    project_reading_paragraphs,
)
from pigfive.reading.models import ActorType, TaskType
from pigfive.reading.route_runtime import content_catalog, repository
from pigfive.reading.schemas import (
    AnnotationAnalysisRequest,
    AnnotationAnalysisView,
    AnnotationSpanView,
    AnnotationView,
    AttemptRequest,
    AttemptView,
    GrammarChallengeUpdateView,
    InterventionView,
    LearnerParagraphView,
    LearnerTaskView,
    RevisionView,
)

_learning_skill_registry = build_learning_skill_registry(runtime_registry)


def _model_tool_context(
    *,
    task: LearningTask,
    learner_id: str,
    expected_task_version: int,
    tool_name: str,
    request_digest: str,
    timeout_seconds: int,
    idempotency_key: str | None = None,
    annotation_guidance_requested: bool = False,
    intensive_reading_requested: bool = False,
    word_analysis_requested: bool = False,
) -> ToolContext:
    task_type = task.task_type.learner_type.value
    run_stage = task_type
    learning_skill = _learning_skill_registry.runtime_for(
        LearningSkillContext(
            task_kind=task_type,
            stage=run_stage,
            annotation_kinds=tuple(item.kind.value for item in task.current_annotations),
            attempt_count=len(task.current_attempts),
            intervention_count=len(task.interventions),
            revision_count=len(task.revisions),
            highest_hint_level=task.highest_hint_level,
            annotation_guidance_requested=annotation_guidance_requested,
            intensive_reading_requested=intensive_reading_requested,
            word_analysis_requested=word_analysis_requested,
        ),
        tool_name,
    )
    skill_identity = (
        f"{learning_skill.skill_id}@{learning_skill.version}"
        if learning_skill is not None
        else "none"
    )
    invocation_key = sha256(
        ":".join(
            (
                tool_name,
                task.workflow_run_id,
                task.task_id,
                str(expected_task_version),
                request_digest,
                skill_identity,
            )
        ).encode("utf-8")
    ).hexdigest()
    return ToolContext(
        trace_id=f"tool_trace_{uuid4().hex}",
        workflow_run_id=task.workflow_run_id,
        task_id=task.task_id,
        learner_id=learner_id,
        actor_type=ToolActorType.LEARNER,
        run_stage=run_stage,
        task_type=task_type,
        expected_task_version=expected_task_version,
        idempotency_key=idempotency_key,
        invocation_key=invocation_key,
        deadline_at=datetime.now(UTC) + timedelta(seconds=timeout_seconds),
        learning_skill=learning_skill,
    )


def _require_tool_success(result: ToolResult[object]) -> Any:
    if result.status is not ToolStatus.SUCCEEDED or result.data is None:
        raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, result.reason_codes[0])
    return result.data


async def _recall_agent_memory(
    context: ToolContext,
    *,
    agent_name: str,
    query: str,
    limit: int = 4,
) -> tuple[MemoryRecord, ...]:
    return await obsidian_memory.recall(
        MemoryAccessContext(
            learner_id=context.learner_id,
            agent_name=agent_name,
            invocation_key=context.invocation_key,
            workflow_run_id=context.workflow_run_id,
            task_id=context.task_id,
        ),
        MemoryQuery(text=query, limit=limit),
    )


async def _reading_grammar_challenge(
    connection: AsyncConnection, task: LearningTask
) -> GrammarChallenge:
    if task.task_type not in {TaskType.CALIBRATION_READING, TaskType.MATCHED_READING}:
        raise DomainError(
            PublicErrorCode.SAVE_NOT_CONFIRMED,
            "grammar_challenge_requires_reading_task",
            task.version,
        )
    personalized_row = await material_row_for_task(connection, task)
    return (
        personalized_grammar_challenge(personalized_row)
        if personalized_row is not None
        else content_catalog.grammar_challenge_for(
            task.task_id,
            task.current_material.content_version_id,
        )
    )


async def _grammar_challenge_update(
    connection: AsyncConnection,
    task: LearningTask,
    challenge: GrammarChallenge,
    state: GrammarChallengeState,
    *,
    verification_correct: bool | None = None,
    feedback: str | None = None,
) -> GrammarChallengeUpdateView:
    personalized_row = await material_row_for_task(connection, task)
    item = (
        personalized_learner_item(personalized_row)
        if personalized_row is not None
        else content_catalog.learner_item(task.current_material.content_version_id)
    )
    paragraphs = item.get("paragraphs")
    if not isinstance(paragraphs, list):
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "grammar_challenge_paragraphs_missing",
        )
    return GrammarChallengeUpdateView(
        paragraphs=[
            LearnerParagraphView(paragraph_id=paragraph_id, text=text)
            for paragraph_id, text in project_reading_paragraphs(
                paragraphs,
                challenge,
                state,
            )
        ],
        grammar_challenge=grammar_challenge_view(challenge, state),
        verification_correct=verification_correct,
        feedback=feedback,
    )


async def _save(
    connection: Any,
    previous: LearningTask,
    transition: Transition,
    idempotency_key: str,
    body: Any,
    command_name: str,
) -> tuple[LearningTask, bool]:
    return await repository.save(
        connection,
        previous,
        transition,
        idempotency_key=idempotency_key,
        request_hash=_request_hash(body),
        command_name=command_name,
        actor=ActorType.LEARNER,
    )


async def _find_replay(
    connection: Any,
    idempotency_key: str,
    body: Any,
    command_name: str,
) -> LearningTask | None:
    return await repository.find_replay(
        connection,
        idempotency_key=idempotency_key,
        request_hash=_request_hash(body),
        command_name=command_name,
    )


def learner_task_view(task: LearningTask, replayed: bool = False) -> LearnerTaskView:
    current_annotations = task.current_annotations
    current_attempts = task.current_attempts
    current_attempt_ids = {item.attempt_version_id for item in current_attempts}
    current_interventions = [
        item for item in task.interventions if item.input_attempt_version_id in current_attempt_ids
    ]
    current_revisions = [
        item
        for item in task.revisions
        if item.from_attempt_version_id in current_attempt_ids
        and item.to_attempt_version_id in current_attempt_ids
    ]
    return LearnerTaskView(
        task_id=task.task_id,
        workflow_run_id=task.workflow_run_id,
        task_type=task.task_type.learner_type.value,
        state=task.state.value,
        version=task.version,
        highest_hint_level=task.highest_hint_level,
        current_content_version_id=task.current_material.content_version_id,
        annotation_count=len(current_annotations),
        annotations=[
            AnnotationView(
                annotation_id=item.annotation_id,
                kind=item.kind.value,
                span=AnnotationSpanView(
                    paragraph_id=item.span.paragraph_id,
                    start=item.span.start,
                    end=item.span.end,
                    text_quote=item.span.text_quote,
                ),
                user_explanation=item.user_explanation,
                analysis=(
                    AnnotationAnalysisView.model_validate(item.analysis_snapshot)
                    if item.analysis_snapshot is not None
                    else None
                ),
                created_at=item.created_at,
            )
            for item in current_annotations
        ],
        attempts=[
            AttemptView(
                attempt_version_id=item.attempt_version_id,
                version=item.version,
                text=item.text,
                content_hash=item.content_hash,
                independence=item.independence.value,
                created_at=item.created_at,
            )
            for item in current_attempts
        ],
        interventions=[
            InterventionView(
                intervention_id=item.intervention_id,
                input_attempt_version_id=item.input_attempt_version_id,
                hint_level=item.hint_level,
                intervention_type=item.intervention_type.value,
                reason_code=item.reason_code,
                delivered_content=item.delivered_content,
                content_hash=item.content_hash,
                result_status=item.result_status.value,
                created_at=item.created_at,
            )
            for item in current_interventions
        ],
        revisions=[
            RevisionView(
                revision_event_id=item.revision_event_id,
                from_attempt_version_id=item.from_attempt_version_id,
                to_attempt_version_id=item.to_attempt_version_id,
                intervention_id=item.intervention_id,
                result_status=item.result_status.value,
                created_at=item.created_at,
            )
            for item in current_revisions
        ],
        intervention_count=len(task.interventions),
        revision_count=len(task.revisions),
        completion_gaps=list(task.completion_gaps()),
        replayed=replayed,
    )


def _request_hash(body: Any) -> str:
    # Excluding the newly optional field preserves hashes written by legacy
    # clients before the structured option contract existed.  A supplied option
    # remains part of the hash and therefore of idempotency conflict detection.
    if isinstance(body, AttemptRequest):
        payload = body.model_dump(mode="json", exclude_none=True)
    elif isinstance(body, AnnotationAnalysisRequest) and body.intensive_detail is None:
        payload = body.model_dump(mode="json", exclude={"intensive_detail"})
    else:
        payload = body.model_dump(mode="json")
    value = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return sha256(value.encode("utf-8")).hexdigest()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"
