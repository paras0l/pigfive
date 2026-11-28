"""Measure the answer delivered to a learner at the root of an intensive request."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    ProviderBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.errors import DomainError
from pigfive.reading.schemas import AnnotationAnalysisView

logger = structlog.get_logger(__name__)


def intensive_failure_reason(exc: Exception) -> str:
    if isinstance(exc, DomainError):
        return exc.reason
    if isinstance(exc, LearnerBalanceInsufficientError):
        return "learner_usage_limit_exhausted"
    if isinstance(exc, ProviderBalanceInsufficientError):
        return "provider_balance_insufficient"
    if isinstance(exc, WorkflowTokenBudgetExceededError):
        return "workflow_token_budget_exhausted"
    if isinstance(exc, TimeoutError):
        return "model_timeout"
    return "intensive_delivery_failed"


@dataclass(frozen=True, slots=True)
class IntensiveAnswerAttempt:
    task_id: str
    kind: Literal["initial", "follow_up"]
    event_id: UUID = field(default_factory=uuid4)

    async def record(
        self,
        connection: AsyncConnection,
        *,
        answer: AnnotationAnalysisView | None = None,
        failure_reason: str | None = None,
    ) -> None:
        skill = answer.agent_plan if answer is not None else None
        if failure_reason is None:
            if answer is None:
                raise ValueError("missing_intensive_answer_outcome")
            if answer.analysis_status == "abstained":
                failure_reason = answer.reason_code
            elif self.kind == "follow_up" and not answer.follow_up_answer:
                failure_reason = "follow_up_answer_missing"
            elif self.kind == "initial" and not (answer.translation and answer.translation_review):
                failure_reason = "intensive_feedback_missing"
        if failure_reason is not None and not re.fullmatch(r"[a-z][a-z0-9_]{0,95}", failure_reason):
            failure_reason = "intensive_delivery_failed"
        event = insert(tables.intensive_answer_events).values(
            event_id=self.event_id,
            task_id=self.task_id,
            answer_kind=self.kind,
            skill_id=skill.skill_id if skill else None,
            failure_reason=failure_reason,
            occurred_at=datetime.now(UTC),
        )
        # Commit with the answer, but isolate a telemetry write error from its delivery.
        try:
            async with connection.begin_nested():
                await connection.execute(event.on_conflict_do_nothing(index_elements=["event_id"]))
        except SQLAlchemyError:
            logger.exception("intensive_answer_recording_failed", event_id=str(self.event_id))

    async def record_failure(self, reason: str) -> None:
        # The tool transaction may have rolled back. Preserve its original error for the learner.
        try:
            async with get_engine().begin() as connection:
                await self.record(connection, failure_reason=reason)
        except Exception:
            logger.exception(
                "intensive_answer_failure_recording_failed", event_id=str(self.event_id)
            )
