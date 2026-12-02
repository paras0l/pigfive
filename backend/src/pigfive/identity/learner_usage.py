"""Per-learner model usage projection built from successful provider responses."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import ceil
from uuid import uuid4

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)
from pigfive.agent.runtime.provider_usage import ProviderUsage, read_provider_usage
from pigfive.agent.runtime.usage_context import current_model_usage_context, model_usage_scope
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import Settings, get_settings

_learner_id_context: ContextVar[str | None] = ContextVar("binnagent_learner_usage_id", default=None)
INTENSIVE_MODULE_LEDGER = "reading.analyze_selection.module.v1"
MAX_TOKEN_LIMIT = 2_147_483_647


def active_intensive_module_since(settings: Settings) -> datetime:
    return datetime.now(UTC) - timedelta(seconds=settings.annotation_analysis_timeout_seconds + 10)


def default_token_limit(account_type: str | None) -> int:
    settings = get_settings()
    if account_type == "guest":
        return settings.guest_usage_token_limit
    return settings.learner_usage_token_limit


class LearnerUsageView(BaseModel):
    learner_id: str
    token_limit: int
    input_tokens: int
    output_tokens: int
    used_tokens: int
    remaining_tokens: int
    remaining_percent: float
    cost_cny: Decimal
    reset_at: datetime | None


def set_learner_usage_context(learner_id: str) -> Token[str | None]:
    return _learner_id_context.set(learner_id)


def reset_learner_usage_context(token: Token[str | None]) -> None:
    _learner_id_context.reset(token)


@contextmanager
def learner_usage_scope(
    learner_id: str,
    *,
    workflow_run_id: str | None = None,
    invocation_key: str | None = None,
    workflow_budget_started_at: datetime | None = None,
) -> Iterator[None]:
    token = set_learner_usage_context(learner_id)
    try:
        if workflow_run_id is None:
            yield
        else:
            with model_usage_scope(
                workflow_run_id,
                invocation_key=invocation_key,
                workflow_budget_started_at=workflow_budget_started_at,
            ):
                yield
    finally:
        reset_learner_usage_context(token)


def _estimated_tokens(value: object) -> int:
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return max(1, ceil(len(serialized.encode("utf-8")) / 4))


def provider_token_usage(
    response_payload: object, *, request_payload: object, output: str
) -> tuple[int, int, str]:
    usage = (
        response_payload
        if isinstance(response_payload, ProviderUsage)
        else read_provider_usage(response_payload)
    )
    if usage.input_tokens is not None and usage.output_tokens is not None:
        return usage.input_tokens, usage.output_tokens, "provider"
    return (
        _estimated_tokens(request_payload),
        _estimated_tokens(output),
        "estimated",
    )


async def record_model_usage(
    *,
    provider: str,
    model: str,
    operation: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: Decimal,
    counting_method: str,
    requested_model: str | None = None,
) -> None:
    learner_id = _learner_id_context.get()
    if learner_id is None:
        return
    now = datetime.now(UTC)
    usd_to_cny_rate = get_settings().learner_usage_usd_to_cny_rate
    normalized_cost_usd = max(Decimal("0"), cost_usd)
    usage_context = current_model_usage_context()
    async with get_engine().begin() as connection:
        await connection.execute(
            pg_insert(tables.learner_model_usage_events)
            .values(
                event_id=f"usage_{uuid4().hex}",
                learner_id=learner_id,
                workflow_run_id=(
                    usage_context.workflow_run_id if usage_context is not None else None
                ),
                invocation_key=(
                    usage_context.invocation_key if usage_context is not None else None
                ),
                provider=provider,
                requested_model=requested_model or model,
                model=model,
                operation=operation,
                input_tokens=max(0, input_tokens),
                output_tokens=max(0, output_tokens),
                total_tokens=max(0, input_tokens) + max(0, output_tokens),
                cost_usd=normalized_cost_usd,
                usd_to_cny_rate=usd_to_cny_rate,
                cost_cny=normalized_cost_usd * usd_to_cny_rate,
                counting_method=counting_method,
                occurred_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=["invocation_key"],
                index_where=tables.learner_model_usage_events.c.invocation_key.is_not(None),
            )
        )


async def ensure_model_usage_available(
    *,
    request_payload: object | None = None,
    max_output_tokens: int = 0,
    reserve_module_tokens: bool = False,
) -> None:
    """Reject a learner's next provider call once the current allowance is exhausted."""

    learner_id = _learner_id_context.get()
    if learner_id is None:
        return
    requested_tokens = (
        _estimated_tokens(request_payload) if request_payload is not None else 0
    ) + max(0, max_output_tokens)
    usage_context = current_model_usage_context()
    if reserve_module_tokens:
        if usage_context is None or usage_context.invocation_key is None:
            raise RuntimeError("intensive_module_token_reservation_missing_context")
        await _reserve_intensive_module_tokens(
            learner_id=learner_id,
            workflow_run_id=usage_context.workflow_run_id,
            invocation_key=usage_context.invocation_key,
            requested_tokens=requested_tokens,
        )
        return

    usage = await learner_usage(learner_id)
    if usage.used_tokens >= usage.token_limit or (
        usage.used_tokens + requested_tokens > usage.token_limit
    ):
        raise LearnerBalanceInsufficientError(
            learner_id=learner_id,
            token_limit=usage.token_limit,
            used_tokens=usage.used_tokens,
        )
    if usage_context is None:
        return
    workflow_used = await workflow_token_usage(
        usage_context.workflow_run_id, since=usage_context.workflow_budget_started_at
    )
    workflow_limit = get_settings().model_max_tokens_per_workflow
    if workflow_used + requested_tokens > workflow_limit:
        raise WorkflowTokenBudgetExceededError(
            workflow_run_id=usage_context.workflow_run_id,
            token_limit=workflow_limit,
            used_tokens=workflow_used,
            requested_tokens=requested_tokens,
        )


async def lock_learner_usage(connection: AsyncConnection, learner_id: str) -> None:
    await connection.execute(
        sa.select(
            sa.func.pg_advisory_xact_lock(sa.func.hashtext(f"learner_model_tokens:{learner_id}"))
        )
    )


async def _reserve_intensive_module_tokens(
    *, learner_id: str, workflow_run_id: str, invocation_key: str, requested_tokens: int
) -> None:
    """Reserve a module's projected spend before either parallel provider call starts."""
    settings = get_settings()
    learner = tables.learners
    usage = tables.learner_model_usage_events
    ledger = tables.model_invocation_ledger
    runs = tables.workflow_runs
    account_type = (
        sa.select(learner.c.account_type)
        .where(learner.c.learner_id == learner_id)
        .scalar_subquery()
    )
    token_limit_override = (
        sa.select(learner.c.token_limit_override)
        .where(learner.c.learner_id == learner_id)
        .scalar_subquery()
    )
    reset_at = latest_learner_usage_reset(learner_id).scalar_subquery()
    learner_used = (
        sa.select(sa.func.coalesce(sa.func.sum(usage.c.total_tokens), 0))
        .where(
            usage.c.learner_id == learner_id,
            sa.or_(reset_at.is_(None), usage.c.occurred_at >= reset_at),
        )
        .scalar_subquery()
    )
    workflow_used = (
        sa.select(sa.func.coalesce(sa.func.sum(usage.c.total_tokens), 0))
        .where(usage.c.workflow_run_id == workflow_run_id)
        .scalar_subquery()
    )
    reservation_tokens = ledger.c.response_payload["reserved_tokens"].as_integer()
    active_since = active_intensive_module_since(settings)
    active_modules = sa.and_(
        ledger.c.tool_name == INTENSIVE_MODULE_LEDGER,
        ledger.c.status == "pending",
        ledger.c.updated_at >= active_since,
    )
    recorded = sa.exists().where(usage.c.invocation_key == ledger.c.invocation_key)
    # Read usage and reservations in a single snapshot. The provider can commit
    # its actual usage while the related module ledger row is still pending.
    totals = (
        sa.select(
            account_type,
            token_limit_override,
            learner_used,
            workflow_used,
            sa.func.coalesce(sa.func.sum(reservation_tokens), 0),
            sa.func.coalesce(
                sa.func.sum(reservation_tokens).filter(ledger.c.workflow_run_id == workflow_run_id),
                0,
            ),
        )
        .select_from(ledger.join(runs, runs.c.workflow_run_id == ledger.c.workflow_run_id))
        .where(
            active_modules,
            ledger.c.invocation_key != invocation_key,
            sa.or_(runs.c.learner_id == learner_id, ledger.c.workflow_run_id == workflow_run_id),
            ~recorded,
        )
    )
    async with get_engine().begin() as connection:
        await lock_learner_usage(connection, learner_id)
        account, override, learner_input, workflow_input, learner_reserved, workflow_reserved = (
            await connection.execute(totals)
        ).one()
        learner_limit = override if override is not None else default_token_limit(account)
        learner_total = int(learner_input) + int(learner_reserved)
        if learner_total >= learner_limit or learner_total + requested_tokens > learner_limit:
            raise LearnerBalanceInsufficientError(learner_id, learner_limit, learner_total)
        workflow_total = int(workflow_input) + int(workflow_reserved)
        workflow_limit = settings.model_max_tokens_per_workflow
        if workflow_total + requested_tokens > workflow_limit:
            raise WorkflowTokenBudgetExceededError(
                workflow_run_id, workflow_limit, workflow_total, requested_tokens
            )
        reservation = await connection.execute(
            ledger.update()
            .where(
                active_modules,
                ledger.c.invocation_key == invocation_key,
                ledger.c.workflow_run_id == workflow_run_id,
            )
            .values(response_payload={"reserved_tokens": requested_tokens})
        )
        if not reservation.rowcount:
            raise RuntimeError("intensive_module_token_reservation_missing_claim")


async def workflow_token_usage(workflow_run_id: str, *, since: datetime | None = None) -> int:
    usage = tables.learner_model_usage_events.c
    statement = sa.select(sa.func.coalesce(sa.func.sum(usage.total_tokens), 0)).where(
        usage.workflow_run_id == workflow_run_id
    )
    if since is not None:
        statement = statement.where(usage.occurred_at >= since)
    async with get_engine().connect() as connection:
        return int(await connection.scalar(statement) or 0)


def latest_learner_usage_reset(learner_id: str) -> sa.Select[tuple[datetime | None]]:
    resets = tables.learner_usage_resets
    return sa.select(sa.func.max(resets.c.reset_at).label("reset_at")).where(
        resets.c.learner_id == learner_id
    )


async def learner_usage(
    learner_id: str, *, connection: AsyncConnection | None = None
) -> LearnerUsageView:
    if connection is None:
        async with get_engine().connect() as read_connection:
            return await learner_usage(learner_id, connection=read_connection)

    learner = tables.learners
    usage = tables.learner_model_usage_events
    latest_reset = latest_learner_usage_reset(learner_id).subquery()
    totals = (
        sa.select(
            learner.c.account_type,
            learner.c.token_limit_override,
            latest_reset.c.reset_at,
            sa.func.coalesce(sa.func.sum(usage.c.input_tokens), 0),
            sa.func.coalesce(sa.func.sum(usage.c.output_tokens), 0),
            sa.func.coalesce(sa.func.sum(usage.c.total_tokens), 0),
            sa.func.coalesce(sa.func.sum(usage.c.cost_cny), 0),
        )
        .select_from(
            latest_reset.outerjoin(learner, learner.c.learner_id == learner_id).outerjoin(
                usage,
                sa.and_(
                    usage.c.learner_id == learner_id,
                    sa.or_(
                        latest_reset.c.reset_at.is_(None),
                        usage.c.occurred_at >= latest_reset.c.reset_at,
                    ),
                ),
            )
        )
        .group_by(learner.c.account_type, learner.c.token_limit_override, latest_reset.c.reset_at)
    )
    account_type, override, reset_at, input_tokens, output_tokens, total_tokens, cost_cny = (
        await connection.execute(totals)
    ).one()
    token_limit = override if override is not None else default_token_limit(account_type)
    used_tokens = int(total_tokens)
    remaining_tokens = max(0, token_limit - used_tokens)
    return LearnerUsageView(
        learner_id=learner_id,
        token_limit=token_limit,
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
        used_tokens=used_tokens,
        remaining_tokens=remaining_tokens,
        remaining_percent=round(remaining_tokens / token_limit * 100, 1),
        cost_cny=Decimal(str(cost_cny)),
        reset_at=reset_at,
    )


def usage_summary_subquery() -> sa.Subquery:
    latest_reset = (
        sa.select(
            tables.learner_usage_resets.c.learner_id.label("reset_learner_id"),
            sa.func.max(tables.learner_usage_resets.c.reset_at).label("reset_at"),
        )
        .group_by(tables.learner_usage_resets.c.learner_id)
        .subquery()
    )
    return (
        sa.select(
            tables.learners.c.learner_id.label("usage_learner_id"),
            latest_reset.c.reset_at,
            sa.func.coalesce(
                sa.func.sum(tables.learner_model_usage_events.c.total_tokens), 0
            ).label("used_tokens"),
            sa.func.coalesce(sa.func.sum(tables.learner_model_usage_events.c.cost_cny), 0).label(
                "usage_cost_cny"
            ),
        )
        .select_from(
            tables.learners.outerjoin(
                latest_reset,
                latest_reset.c.reset_learner_id == tables.learners.c.learner_id,
            ).outerjoin(
                tables.learner_model_usage_events,
                sa.and_(
                    tables.learner_model_usage_events.c.learner_id == tables.learners.c.learner_id,
                    sa.or_(
                        latest_reset.c.reset_at.is_(None),
                        tables.learner_model_usage_events.c.occurred_at >= latest_reset.c.reset_at,
                    ),
                ),
            )
        )
        .group_by(tables.learners.c.learner_id, latest_reset.c.reset_at)
        .subquery()
    )


async def reset_usage_periods(
    *, learner_ids: list[str], role: str, connection: AsyncConnection | None = None
) -> datetime:
    """Start new usage periods in a transaction holding each learner's usage lock."""
    if connection is None:
        async with get_engine().begin() as write_connection:
            for learner_id in sorted(set(learner_ids)):
                await lock_learner_usage(write_connection, learner_id)
            return await reset_usage_periods(
                learner_ids=learner_ids, role=role, connection=write_connection
            )

    reset_at = datetime.now(UTC)
    if not learner_ids:
        return reset_at
    resets = tables.learner_usage_resets
    previous_reset = await connection.scalar(
        sa.select(sa.func.max(resets.c.reset_at)).where(resets.c.learner_id.in_(learner_ids))
    )
    if previous_reset is not None:
        reset_at = max(reset_at, previous_reset + timedelta(microseconds=1))
    await connection.execute(
        resets.insert(),
        [
            {
                "reset_id": f"usage_reset_{uuid4().hex}",
                "learner_id": learner_id,
                "reset_by_role": role,
                "reset_at": reset_at,
            }
            for learner_id in learner_ids
        ],
    )
    return reset_at
