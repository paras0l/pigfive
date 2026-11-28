"""Persist annotation model outcomes and shared per-run usage."""

from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.policies.budget import ModelBudget
from pigfive.agent.runtime.model import AnnotationAnalysisResult
from pigfive.identity.learner_usage import INTENSIVE_MODULE_LEDGER, active_intensive_module_since
from pigfive.persistence import tables
from pigfive.reading.route_support import _id
from pigfive.settings import Settings

ANNOTATION_TOOL = "reading.analyze_selection.v1"


async def lock_annotation_budget(connection: AsyncConnection, workflow_run_id: str) -> None:
    scope = f"{workflow_run_id}:{ANNOTATION_TOOL}"
    await connection.execute(sa.select(sa.func.pg_advisory_xact_lock(sa.func.hashtext(scope))))


async def annotation_budget(
    connection: AsyncConnection,
    workflow_run_id: str,
    settings: Settings,
    estimate_usd: Decimal,
    *,
    include_pending: bool = True,
) -> ModelBudget:
    runs = tables.workflow_runs
    row = (
        await connection.execute(
            sa.select(runs.c.model_call_count, runs.c.cost_usd).where(
                runs.c.workflow_run_id == workflow_run_id
            )
        )
    ).one()
    ledger = tables.model_invocation_ledger
    pending = 0
    if include_pending:
        pending = int(
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(ledger)
                .where(
                    ledger.c.workflow_run_id == workflow_run_id,
                    ledger.c.tool_name == INTENSIVE_MODULE_LEDGER,
                    ledger.c.status == "pending",
                    ledger.c.updated_at >= active_intensive_module_since(settings),
                )
            )
            or 0
        )
    return ModelBudget(
        call_count=int(row.model_call_count) + pending,
        cost_usd=Decimal(str(row.cost_usd)) + pending * estimate_usd,
        max_calls=settings.annotation_analysis_max_calls_per_slice,
        max_cost_usd=settings.annotation_analysis_max_cost_usd_per_slice,
    )


async def record_annotation_invocation(
    connection: AsyncConnection,
    result: AnnotationAnalysisResult,
    *,
    invocation_key: str,
    workflow_run_id: str,
    task_id: str,
    request_digest: str,
    purpose: str = "annotation_confusion_analysis",
) -> None:
    now = datetime.now(UTC)
    await connection.execute(
        tables.model_invocations.insert().values(
            invocation_id=_id("model_invocation"),
            invocation_key=invocation_key,
            workflow_run_id=workflow_run_id,
            task_id=task_id,
            input_attempt_version_id=f"annotation_analysis_{request_digest[:48]}",
            purpose=purpose,
            adapter=result.adapter,
            prompt_version=result.prompt_version,
            outcome=result.outcome.value,
            is_remote=result.used_remote_call,
            estimated_cost_usd=result.estimated_cost_usd,
            actual_cost_usd=result.actual_cost_usd,
            latency_ms=result.latency_ms,
            output_hash=result.output_hash,
            focus=result.focus,
            evidence_start=result.evidence_start,
            evidence_end=result.evidence_end,
            evidence_hash=result.evidence_hash,
            rejection_code=result.rejection_code,
            created_at=now,
        )
    )
    if result.used_remote_call:
        await connection.execute(
            tables.workflow_runs.update()
            .where(tables.workflow_runs.c.workflow_run_id == workflow_run_id)
            .values(
                model_call_count=tables.workflow_runs.c.model_call_count + 1,
                cost_usd=tables.workflow_runs.c.cost_usd + result.actual_cost_usd,
                updated_at=now,
            )
        )
