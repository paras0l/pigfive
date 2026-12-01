from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.materials.personalized_reading_content import (
    approved_hint as personalized_approved_hint,
)
from pigfive.materials.personalized_reading_content import material_ref as personalized_material_ref
from pigfive.materials.personalized_reading_content import material_row_for_task
from pigfive.materials.personalized_reading_content import (
    reading_question as personalized_reading_question,
)
from pigfive.persistence.database import get_engine
from pigfive.progress.learning_evidence_service import record_structured_reading_answer
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.aggregate import LearningTask
from pigfive.reading.commands import (
    CompleteTask,
    EndTaskEarly,
    PauseTask,
    RecordIntervention,
    RecordRevision,
    ReplaceMaterial,
    ResumeTask,
    SaveAttempt,
)
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenges import load_grammar_challenge_state
from pigfive.reading.models import (
    ActorType,
    InterventionResult,
    InterventionType,
    TaskType,
)
from pigfive.reading.route_runtime import (
    IdempotencyKey,
    content_catalog,
    learner_router,
    repository,
)
from pigfive.reading.route_support import (
    _find_replay,
    _id,
    _reading_grammar_challenge,
    _request_hash,
    _save,
    learner_task_view,
)
from pigfive.reading.schemas import (
    AttemptRequest,
    CompleteTaskRequest,
    HintRequest,
    ImportedExercise,
    LearnerTaskView,
    RevisionRequest,
    VersionedCommandRequest,
)


@learner_router.post("/tasks/{task_id}/attempts", response_model=LearnerTaskView)
async def save_attempt(
    task_id: str, body: AttemptRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "save_attempt")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        now = datetime.now(UTC)
        attempt_version_id = _id("attempt_version")
        reading_question = await _validated_reading_answer_question(
            connection, previous, body.selected_option_id
        )
        transition = previous.save_attempt(
            SaveAttempt(
                expected_version=body.expected_version,
                attempt_version_id=attempt_version_id,
                text=body.text,
                independence=body.independence,
                now=now,
            )
        )
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "save_attempt"
        )
        if reading_question is not None and not replayed:
            await record_structured_reading_answer(
                connection,
                task_id=task.task_id,
                aggregate_version=task.version,
                attempt_version_id=attempt_version_id,
                question_artifact_id=str(reading_question["question_id"]),
                selected_option_id=str(body.selected_option_id),
                independence=body.independence.value,
                occurred_at=now,
            )
    return learner_task_view(task, replayed)


async def _validated_reading_answer_question(
    connection: AsyncConnection,
    task: LearningTask,
    selected_option_id: str | None,
) -> dict[str, Any] | None:
    if selected_option_id is None:
        return None
    if task.task_type not in {TaskType.CALIBRATION_READING, TaskType.MATCHED_READING}:
        raise DomainError(
            PublicErrorCode.SAVE_NOT_CONFIRMED,
            "selected_option_requires_reading_task",
            task.version,
        )
    personalized_row = await material_row_for_task(connection, task)
    question = (
        personalized_reading_question(personalized_row)
        if personalized_row is not None
        else content_catalog.reading_question_for(
            task.current_material.content_version_id,
            task.task_id,
            task.learner_profile,
        )
    )
    raw_options = question.get("options")
    option_ids = (
        {
            str(option.get("option_id"))
            for option in raw_options
            if isinstance(option, dict) and option.get("option_id")
        }
        if isinstance(raw_options, list)
        else set()
    )
    if selected_option_id not in option_ids:
        raise DomainError(
            PublicErrorCode.SAVE_NOT_CONFIRMED,
            "selected_option_not_in_current_question",
            task.version,
        )
    question_id = question.get("question_id")
    if not isinstance(question_id, str) or not question_id:
        raise DomainError(
            PublicErrorCode.CONTENT_NOT_ELIGIBLE,
            "reading_question_identity_missing",
            task.version,
        )
    return question


@learner_router.post("/tasks/{task_id}/hints/h1", response_model=LearnerTaskView)
async def request_h1_hint(
    task_id: str, body: HintRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    return await _request_reading_hint(task_id, 1, body, idempotency_key)


@learner_router.post("/tasks/{task_id}/hints/{hint_level}", response_model=LearnerTaskView)
async def request_reading_hint(
    task_id: str,
    hint_level: int,
    body: HintRequest,
    idempotency_key: IdempotencyKey,
) -> LearnerTaskView:
    return await _request_reading_hint(task_id, hint_level, body, idempotency_key)


async def _request_reading_hint(
    task_id: str,
    hint_level: int,
    body: HintRequest,
    idempotency_key: str,
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    if hint_level not in {1, 2, 3, 4}:
        raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, "unsupported_reading_hint_level")
    command_name = f"learner_requested_h{hint_level}"
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, command_name)
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        if not previous.current_attempts:
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "learner_attempt_required_before_intervention",
            )
        expected_level = min(previous.highest_hint_level + 1, 4)
        if hint_level != expected_level or (hint_level == 4 and previous.highest_hint_level == 4):
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "reading_hint_must_escalate_one_level_at_a_time",
            )
        personalized_row = await material_row_for_task(connection, previous)
        delivered_content = (
            personalized_approved_hint(personalized_row, hint_level)
            if personalized_row is not None
            else content_catalog.approved_reading_hint(
                previous.current_material.content_version_id,
                previous.task_id,
                previous.learner_profile,
                hint_level,
            )
        )
        intervention_types = {
            1: InterventionType.TASK_RESTATEMENT,
            2: InterventionType.LOCAL_HINT,
            3: InterventionType.CANDIDATE_COMPARISON,
            4: InterventionType.MINIMAL_EXAMPLE,
        }
        transition = previous.record_intervention(
            RecordIntervention(
                expected_version=body.expected_version,
                intervention_id=_id("intervention"),
                input_attempt_version_id=body.input_attempt_version_id,
                hint_level=hint_level,
                intervention_type=intervention_types[hint_level],
                model_adapter="approved_content_fixture",
                prompt_version=f"prompt_reading_h{hint_level}_v1",
                reason_code=command_name,
                delivered_content=delivered_content,
                result_status=InterventionResult.DELIVERED,
                now=datetime.now(UTC),
            )
        )
        task, replayed = await repository.save(
            connection,
            previous,
            transition,
            idempotency_key=idempotency_key,
            request_hash=_request_hash(body),
            command_name=command_name,
            actor=ActorType.SYSTEM,
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/revisions", response_model=LearnerTaskView)
async def record_revision(
    task_id: str, body: RevisionRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "record_revision")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        transition = previous.record_revision(
            RecordRevision(
                expected_version=body.expected_version,
                revision_event_id=_id("revision_event"),
                from_attempt_version_id=body.from_attempt_version_id,
                to_attempt_version_id=body.to_attempt_version_id,
                intervention_id=body.intervention_id,
                result_status=body.result_status,
                now=datetime.now(UTC),
            )
        )
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "record_revision"
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/material-seen", response_model=LearnerTaskView)
async def report_material_seen(
    task_id: str, body: VersionedCommandRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "report_material_seen")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        transition = previous.replace_material(
            ReplaceMaterial(
                expected_version=body.expected_version,
                assignment_id=_id("assignment"),
                replacement=content_catalog.replacement_for(
                    previous.task_type,
                    previous.current_material.content_version_id,
                ),
                reason_code="material_seen",
                now=datetime.now(UTC),
            )
        )
        task, replayed = await _save(
            connection,
            previous,
            transition,
            idempotency_key,
            body,
            "report_material_seen",
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/pause", response_model=LearnerTaskView)
async def pause_task(
    task_id: str, body: VersionedCommandRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "pause_task")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        transition = previous.pause(PauseTask(body.expected_version, datetime.now(UTC)))
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "pause_task"
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/resume", response_model=LearnerTaskView)
async def resume_task(
    task_id: str, body: VersionedCommandRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "resume_task")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        personalized_row = await material_row_for_task(connection, previous)
        current_material = (
            personalized_material_ref(personalized_row)
            if personalized_row is not None
            else content_catalog.current(previous.current_material.content_version_id)
        )
        transition = previous.resume(
            ResumeTask(
                body.expected_version,
                current_material.rights_status.value,
                datetime.now(UTC),
            )
        )
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "resume_task"
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/complete", response_model=LearnerTaskView)
async def complete_task(
    task_id: str, body: CompleteTaskRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "complete_task")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        if body.imported_answers and previous.is_imported_reading:
            row = await material_row_for_task(connection, previous)
            exercises = (
                [ImportedExercise.model_validate(item) for item in row["question_bank"]]
                if row is not None
                else []
            )
            valid_answers = {
                (str(exercise.number), option.option_id)
                for exercise in exercises
                for option in exercise.options
            }
            if not valid_answers.issuperset(body.imported_answers.items()):
                raise DomainError(
                    PublicErrorCode.SAVE_NOT_CONFIRMED,
                    "invalid_imported_exercise_answer",
                    previous.version,
                )
        if not previous.is_imported_reading and previous.task_type in {
            TaskType.CALIBRATION_READING,
            TaskType.MATCHED_READING,
        }:
            challenge = await _reading_grammar_challenge(connection, previous)
            challenge_state = await load_grammar_challenge_state(
                connection,
                previous.task_id,
                previous.current_material.content_version_id,
                challenge.challenge_id,
            )
            if not challenge_state.resolved:
                raise DomainError(
                    PublicErrorCode.SAVE_NOT_CONFIRMED,
                    "grammar_challenge_not_resolved",
                    previous.version,
                )
        transition = previous.complete(
            CompleteTask(body.expected_version, datetime.now(UTC), body.imported_answers)
        )
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "complete_task"
        )
    return learner_task_view(task, replayed)


@learner_router.post("/tasks/{task_id}/end-early", response_model=LearnerTaskView)
async def end_task_early(
    task_id: str, body: VersionedCommandRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = _task_idempotency_key(task_id, idempotency_key)
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "end_task_early")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        transition = previous.end_early(EndTaskEarly(body.expected_version, datetime.now(UTC)))
        task, replayed = await _save(
            connection, previous, transition, idempotency_key, body, "end_task_early"
        )
    return learner_task_view(task, replayed)


def _task_idempotency_key(task_id: str, idempotency_key: str) -> str:
    digest = sha256(f"{task_id}:{idempotency_key}".encode()).hexdigest()
    return f"reading-task:{digest}"
