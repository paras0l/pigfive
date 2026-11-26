from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import NoReturn
from uuid import uuid4

from pigfive.public_errors import PublicErrorCode
from pigfive.reading.errors import DomainError
from pigfive.reading.events import DomainEvent
from pigfive.reading.matching import MatchDecision
from pigfive.reading.models import LearnerProfileSnapshot, TaskType


class RunStage(StrEnum):
    # Historic run and task reference rows still use the former reading stages.
    CALIBRATION_A = "calibration_a"
    CALIBRATION_B = "calibration_b"
    MATCHED_READING = "matched_reading"
    WRAP_UP = "wrap_up"
    COMPLETED = "completed"

    @property
    def learner_stage(self) -> "RunStage":
        if self in {RunStage.CALIBRATION_A, RunStage.CALIBRATION_B}:
            return RunStage.MATCHED_READING
        return self


class RunLifecycle(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    REVIEW_PENDING = "review_pending"
    COMPLETED = "completed"
    FAILED_RECOVERABLE = "failed_recoverable"
    FAILED_TERMINAL = "failed_terminal"


class RunKind(StrEnum):
    FIRST_EXPERIENCE = "first_experience"
    PRACTICE = "practice"


class DifficultyFeedbackStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    SKIPPED = "skipped"


class DifficultyRating(StrEnum):
    TOO_EASY = "too_easy"
    MATCHED = "matched"
    TOO_HARD = "too_hard"


@dataclass(frozen=True, slots=True)
class RunTaskRef:
    task_id: str
    role: RunStage
    task_type: TaskType
    content_version_id: str
    assigned_at: datetime
    completed_at: datetime | None = None
    completed_task_version: int | None = None
    highest_hint_level: int | None = None
    ended_early: bool = False


@dataclass(frozen=True, slots=True)
class NextTaskPlaceholder:
    placeholder_id: str
    planned_task_type: TaskType
    reason_code: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CreateVerticalSliceRun:
    workflow_run_id: str
    learner_id: str
    learner_profile: LearnerProfileSnapshot
    initial_task_id: str
    initial_content_version_id: str
    predecessor_run_id: str | None
    initial_match_decision: MatchDecision
    now: datetime


@dataclass(frozen=True, slots=True)
class AdvanceVerticalSliceRun:
    expected_version: int
    completed_task_id: str
    completed_task_version: int
    highest_hint_level: int
    now: datetime
    ended_early: bool = False


@dataclass(frozen=True, slots=True)
class RecordDifficultyFeedback:
    expected_version: int
    rating: DifficultyRating | None
    skipped: bool
    now: datetime


@dataclass(frozen=True, slots=True)
class ReserveNextTask:
    expected_version: int
    placeholder_id: str
    planned_task_type: TaskType
    reason_code: str
    now: datetime


@dataclass(frozen=True, slots=True)
class CompleteVerticalSliceRun:
    expected_version: int
    now: datetime


@dataclass(frozen=True, slots=True)
class RunTransition:
    run: "VerticalSliceRun"
    events: tuple[DomainEvent, ...]


@dataclass(frozen=True, slots=True)
class VerticalSliceRun:
    workflow_run_id: str
    learner_id: str
    learner_profile: LearnerProfileSnapshot
    run_kind: RunKind
    predecessor_run_id: str | None
    lifecycle: RunLifecycle
    stage: RunStage
    version: int
    task_refs: tuple[RunTaskRef, ...]
    match_decisions: tuple[MatchDecision, ...]
    difficulty_feedback_status: DifficultyFeedbackStatus
    difficulty_rating: DifficultyRating | None
    next_task_placeholder: NextTaskPlaceholder | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, command: CreateVerticalSliceRun) -> RunTransition:
        if (
            command.initial_match_decision.selected_content_version_id
            != command.initial_content_version_id
            or command.initial_match_decision.learner_snapshot_id
            != command.learner_profile.learner_snapshot_id
        ):
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "invalid_practice_initial_state",
            )
        initial = RunTaskRef(
            task_id=command.initial_task_id,
            role=RunStage.MATCHED_READING,
            task_type=TaskType.MATCHED_READING,
            content_version_id=command.initial_content_version_id,
            assigned_at=command.now,
        )
        run = cls(
            workflow_run_id=command.workflow_run_id,
            learner_id=command.learner_id,
            learner_profile=command.learner_profile,
            run_kind=RunKind.PRACTICE,
            predecessor_run_id=command.predecessor_run_id,
            lifecycle=RunLifecycle.RUNNING,
            stage=RunStage.MATCHED_READING,
            version=1,
            task_refs=(initial,),
            match_decisions=(command.initial_match_decision,),
            difficulty_feedback_status=DifficultyFeedbackStatus.PENDING,
            difficulty_rating=None,
            next_task_placeholder=None,
            created_at=command.now,
            updated_at=command.now,
        )
        return RunTransition(
            run,
            (
                run._event(
                    "vertical_slice_run_created",
                    command.now,
                    {
                        "run_kind": run.run_kind.value,
                        "predecessor_run_id": command.predecessor_run_id,
                    },
                ),
                run._event(
                    "material_match_decided",
                    command.now,
                    {
                        "decision_id": command.initial_match_decision.decision_id,
                        "selected_content_version_id": (
                            command.initial_match_decision.selected_content_version_id
                        ),
                        "policy_version": command.initial_match_decision.policy_version,
                        "conservative": command.initial_match_decision.conservative,
                    },
                ),
                run._event(
                    "run_task_assigned",
                    command.now,
                    {
                        "task_id": initial.task_id,
                        "role": initial.role.value,
                        "content_version_id": initial.content_version_id,
                    },
                ),
            ),
        )

    @property
    def current_task(self) -> RunTaskRef | None:
        if self.stage in {RunStage.WRAP_UP, RunStage.COMPLETED}:
            return None
        return self.task_refs[-1]

    def advance(self, command: AdvanceVerticalSliceRun) -> RunTransition:
        self._guard(command.expected_version, command.now)
        current = self.current_task
        if current is None or current.task_id != command.completed_task_id:
            self._invalid_state("completed_task_is_not_current_run_task")
        if current.completed_at is not None:
            self._invalid_state("run_task_completion_already_recorded")
        if command.completed_task_version < 1 or not 0 <= command.highest_hint_level <= 4:
            self._invalid("invalid_completed_task_fact")

        completed = replace(
            current,
            completed_at=command.now,
            completed_task_version=command.completed_task_version,
            highest_hint_level=command.highest_hint_level,
            ended_early=command.ended_early,
        )
        run = replace(
            self,
            stage=RunStage.WRAP_UP,
            version=self.version + 1,
            task_refs=(*self.task_refs[:-1], completed),
            updated_at=command.now,
        )
        event = run._event(
            (
                "run_task_ended_early_registered"
                if command.ended_early
                else "run_task_completion_registered"
            ),
            command.now,
            {
                "task_id": completed.task_id,
                "role": completed.role.value,
                "task_version": command.completed_task_version,
                "outcome": "ended_early" if command.ended_early else "completed",
            },
        )
        return RunTransition(run, (event,))

    def record_difficulty_feedback(self, command: RecordDifficultyFeedback) -> RunTransition:
        self._guard(command.expected_version, command.now)
        if self.stage is not RunStage.WRAP_UP:
            self._invalid_state("difficulty_feedback_only_allowed_during_wrap_up")
        if self.difficulty_feedback_status is not DifficultyFeedbackStatus.PENDING:
            self._invalid_state("difficulty_feedback_already_recorded")
        if command.skipped == (command.rating is not None):
            self._invalid("submit_rating_or_skip_exactly_once")
        status = (
            DifficultyFeedbackStatus.SKIPPED
            if command.skipped
            else DifficultyFeedbackStatus.SUBMITTED
        )
        run = replace(
            self,
            version=self.version + 1,
            difficulty_feedback_status=status,
            difficulty_rating=command.rating,
            updated_at=command.now,
        )
        return RunTransition(
            run,
            (
                run._event(
                    "difficulty_feedback_recorded",
                    command.now,
                    {
                        "status": status.value,
                        "rating": command.rating.value if command.rating else None,
                    },
                ),
            ),
        )

    def reserve_next_task(self, command: ReserveNextTask) -> RunTransition:
        self._guard(command.expected_version, command.now)
        if self.stage is not RunStage.WRAP_UP:
            self._invalid_state("next_task_only_allowed_during_wrap_up")
        if self.next_task_placeholder is not None:
            self._invalid_state("next_task_placeholder_already_exists")
        if command.planned_task_type is not TaskType.MATCHED_READING:
            self._invalid("next_task_must_be_matched_reading")
        if command.reason_code not in {"continue_matched_practice", "review_priority_gap"}:
            self._invalid("invalid_next_task_reason")
        placeholder = NextTaskPlaceholder(
            placeholder_id=command.placeholder_id,
            planned_task_type=command.planned_task_type,
            reason_code=command.reason_code,
            created_at=command.now,
        )
        run = replace(
            self,
            version=self.version + 1,
            next_task_placeholder=placeholder,
            updated_at=command.now,
        )
        return RunTransition(
            run,
            (
                run._event(
                    "next_task_placeholder_created",
                    command.now,
                    {
                        "placeholder_id": placeholder.placeholder_id,
                        "planned_task_type": placeholder.planned_task_type.value,
                        "reason_code": placeholder.reason_code,
                    },
                ),
            ),
        )

    def complete(self, command: CompleteVerticalSliceRun) -> RunTransition:
        self._guard(command.expected_version, command.now)
        gaps = self.completion_gaps()
        if gaps:
            self._invalid("run_completion_requirements_missing:" + ",".join(gaps))
        run = replace(
            self,
            lifecycle=RunLifecycle.COMPLETED,
            stage=RunStage.COMPLETED,
            version=self.version + 1,
            updated_at=command.now,
        )
        return RunTransition(
            run,
            (run._event("vertical_slice_run_completed", command.now),),
        )

    def completion_gaps(self) -> tuple[str, ...]:
        if self.lifecycle is RunLifecycle.COMPLETED:
            return ()
        gaps: list[str] = []
        if not any(
            item.completed_at is not None and item.role.learner_stage is RunStage.MATCHED_READING
            for item in self.task_refs
        ):
            gaps.append("matched_reading_completed")
        if self.difficulty_feedback_status is DifficultyFeedbackStatus.PENDING:
            gaps.append("difficulty_feedback_or_explicit_skip")
        if self.next_task_placeholder is None:
            gaps.append("next_task_placeholder")
        if self.stage is not RunStage.WRAP_UP:
            gaps.append("run_not_in_wrap_up")
        return tuple(gaps)

    def require_version(self, expected_version: int) -> None:
        if expected_version != self.version:
            raise DomainError(
                PublicErrorCode.SESSION_CONFLICT,
                "run_expected_version_mismatch",
                self.version,
            )

    def _guard(self, expected_version: int, now: datetime) -> None:
        self.require_version(expected_version)
        if self.lifecycle is RunLifecycle.COMPLETED:
            self._invalid_state("completed_run_is_immutable")
        if now <= self.updated_at:
            self._invalid("command_time_precedes_current_run_state")

    def _event(
        self,
        event_type: str,
        occurred_at: datetime,
        payload: dict[str, str | int | bool | None] | None = None,
        *,
        version: int | None = None,
    ) -> DomainEvent:
        return DomainEvent(
            event_id=f"event_{uuid4().hex}",
            event_type=event_type,
            aggregate_id=self.workflow_run_id,
            aggregate_version=version or self.version,
            occurred_at=occurred_at,
            payload=payload or {},
        )

    def _invalid(self, reason: str) -> NoReturn:
        raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, reason, self.version)

    def _invalid_state(self, reason: str) -> NoReturn:
        raise DomainError(PublicErrorCode.SESSION_CONFLICT, reason, self.version)
