import asyncio
import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa
from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)
from pigfive.identity.learner_usage import (
    INTENSIVE_MODULE_LEDGER,
    ensure_model_usage_available,
    learner_usage_scope,
    record_model_usage,
)
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


@pytest.mark.integration
@pytest.mark.asyncio
async def test_intensive_module_reserves_tokens_until_actual_usage_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not test_url or not (sa.make_url(test_url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")
    await dispose_engine()
    get_settings.cache_clear()
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", test_url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_MODEL_MAX_TOKENS_PER_WORKFLOW", "100")
    monkeypatch.setenv("PIGFIVE_LEARNER_USAGE_TOKEN_LIMIT", "1000")
    learner_id = uuid4().hex
    workflow_id, other_workflow = uuid4().hex, uuid4().hex
    first, second, third = (uuid4().hex for _ in range(3))
    now = datetime.now(UTC)

    async def reserve(workflow: str, invocation: str, tokens: int) -> None:
        with learner_usage_scope(learner_id, workflow_run_id=workflow, invocation_key=invocation):
            await ensure_model_usage_available(
                max_output_tokens=tokens,
                reserve_module_tokens=True,
            )

    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.learners.insert().values(
                    learner_id=learner_id,
                    nickname="Token reservation test",
                    email=f"{learner_id}@example.invalid",
                    invite_code=learner_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            for workflow in (workflow_id, other_workflow):
                await connection.execute(
                    tables.workflow_runs.insert().values(
                        workflow_run_id=workflow,
                        learner_id=learner_id,
                        run_kind="vertical_slice",
                        workflow_version="test",
                        state="active",
                        checkpoint_id=workflow,
                        model_call_count=0,
                        cost_usd=0,
                        version=1,
                        calibration_fallback_approved=False,
                        difficulty_feedback_status="pending",
                        created_at=now,
                        updated_at=now,
                    )
                )
            for workflow, invocation in (
                (workflow_id, first),
                (workflow_id, second),
                (other_workflow, third),
            ):
                await connection.execute(
                    tables.model_invocation_ledger.insert().values(
                        invocation_key=invocation,
                        tool_name=INTENSIVE_MODULE_LEDGER,
                        workflow_run_id=workflow,
                        task_id=workflow,
                        request_hash=invocation,
                        status="pending",
                        created_at=now,
                        updated_at=now,
                    )
                )

        results = await asyncio.gather(
            reserve(workflow_id, first, 70),
            reserve(workflow_id, second, 70),
            return_exceptions=True,
        )
        assert results.count(None) == 1
        assert any(isinstance(result, WorkflowTokenBudgetExceededError) for result in results)
        admitted, rejected = (first, second) if results[0] is None else (second, first)

        with learner_usage_scope(learner_id, workflow_run_id=workflow_id, invocation_key=admitted):
            await record_model_usage(
                provider="fixture",
                model="fixture",
                operation="intensive_reading_components",
                input_tokens=6,
                output_tokens=4,
                cost_usd=Decimal("0"),
                counting_method="provider",
            )
        await reserve(workflow_id, rejected, 80)

        monkeypatch.setenv("PIGFIVE_LEARNER_USAGE_TOKEN_LIMIT", "100")
        get_settings.cache_clear()
        with pytest.raises(LearnerBalanceInsufficientError):
            await reserve(other_workflow, third, 20)
        ledger = tables.model_invocation_ledger
        async with get_engine().begin() as connection:
            await connection.execute(
                ledger.update()
                .where(ledger.c.invocation_key == rejected)
                .values(status="completed", response_payload=sa.null())
            )
        await reserve(other_workflow, third, 20)

        learner = tables.learners
        async with get_engine().begin() as connection:
            await connection.execute(
                learner.update()
                .where(learner.c.learner_id == learner_id)
                .values(token_limit_override=25)
            )
        with pytest.raises(LearnerBalanceInsufficientError) as learner_error:
            await reserve(other_workflow, third, 20)
        assert learner_error.value.token_limit == 25

        async with get_engine().begin() as connection:
            await connection.execute(
                learner.update()
                .where(learner.c.learner_id == learner_id)
                .values(token_limit_override=1_000)
            )
        with pytest.raises(WorkflowTokenBudgetExceededError) as workflow_error:
            await reserve(other_workflow, third, 101)
        assert workflow_error.value.token_limit == 100
    finally:
        await dispose_engine()
        get_settings.cache_clear()
