"""Best-effort workflow telemetry, separate from learner quota accounting."""

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from pigfive.agent.runtime.provider_usage import ProviderAttempt
from pigfive.agent.runtime.usage_context import current_model_usage_context
from pigfive.persistence.database import get_engine
from pigfive.persistence.governance_tables import model_provider_attempts

logger = logging.getLogger(__name__)


async def record_provider_attempt(attempt: ProviderAttempt) -> None:
    context = current_model_usage_context()
    if context is None:
        return
    usage = asdict(attempt.usage)
    reported_model = usage.pop("model")
    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                model_provider_attempts.insert().values(
                    attempt_id=uuid4(),
                    workflow_run_id=context.workflow_run_id,
                    invocation_key=context.invocation_key,
                    provider=attempt.provider,
                    requested_model=attempt.requested_model[:160],
                    reported_model=reported_model,
                    operation=attempt.operation[:160],
                    attempt_number=attempt.attempt_number,
                    outcome=attempt.outcome,
                    wall_ms=attempt.wall_ms,
                    usage={key: value for key, value in usage.items() if value is not None},
                    occurred_at=datetime.now(UTC),
                )
            )
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        logger.warning("model_provider_attempt_write_failed error=%s", type(error).__name__)
