from datetime import datetime
from typing import Annotated
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Path
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.control.operations import AccountType
from pigfive.identity.learner_auth import utc_now
from pigfive.identity.learner_usage import (
    MAX_TOKEN_LIMIT,
    default_token_limit,
    latest_learner_usage_reset,
    learner_usage,
    lock_learner_usage,
    reset_usage_periods,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

router = APIRouter(prefix="/v1/users/{learner_id}/usage")

LearnerId = Annotated[str, Path(max_length=128)]
TokenLimit = Annotated[int, Field(strict=True, ge=1, le=MAX_TOKEN_LIMIT)]
_ACTOR = "local_operator"


class _Learner(BaseModel):
    learner_id: str
    nickname: str
    account_type: AccountType
    token_limit_override: int | None


class ControlLearnerUsage(_Learner):
    used_tokens: int
    remaining_tokens: int
    token_limit: int
    default_token_limit: int
    reset_at: datetime | None


class TokenLimitUpdate(BaseModel):
    token_limit: TokenLimit | None
    expected_limit_override: TokenLimit | None


class UsageReset(BaseModel):
    expected_reset_at: AwareDatetime | None


async def _read_learner(
    connection: AsyncConnection, learner_id: str, *, lock: bool = False
) -> _Learner:
    learners = tables.learners
    query = sa.select(
        learners.c.learner_id,
        learners.c.nickname,
        learners.c.account_type,
        learners.c.token_limit_override,
    ).where(learners.c.learner_id == learner_id)
    if lock:
        await lock_learner_usage(connection, learner_id)
        query = query.with_for_update()
    row = (await connection.execute(query)).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="learner_not_found")
    return _Learner.model_validate(row)


async def _usage_view(connection: AsyncConnection, learner: _Learner) -> ControlLearnerUsage:
    usage = await learner_usage(learner.learner_id, connection=connection)
    return ControlLearnerUsage(
        learner_id=learner.learner_id,
        nickname=learner.nickname,
        account_type=learner.account_type,
        token_limit_override=learner.token_limit_override,
        used_tokens=usage.used_tokens,
        remaining_tokens=usage.remaining_tokens,
        token_limit=usage.token_limit,
        default_token_limit=default_token_limit(learner.account_type),
        reset_at=usage.reset_at,
    )


async def _record_audit(
    connection: AsyncConnection, learner_id: str, action: str, now: datetime
) -> None:
    await connection.execute(
        tables.control_audit_events.insert().values(
            audit_event_id=uuid4().hex,
            actor=_ACTOR,
            action=action,
            target_id=learner_id,
            affected_count=1,
            created_at=now,
        )
    )


@router.get("")
async def read_usage(learner_id: LearnerId) -> ControlLearnerUsage:
    async with get_engine().connect() as connection:
        await connection.execution_options(isolation_level="REPEATABLE READ")
        learner = await _read_learner(connection, learner_id)
        return await _usage_view(connection, learner)


@router.put("/limit")
async def update_token_limit(learner_id: LearnerId, body: TokenLimitUpdate) -> ControlLearnerUsage:
    async with get_engine().begin() as connection:
        learner = await _read_learner(connection, learner_id, lock=True)
        if learner.token_limit_override != body.expected_limit_override:
            raise HTTPException(status_code=409, detail="learner_token_limit_changed")
        if learner.token_limit_override != body.token_limit:
            learners = tables.learners
            now = utc_now()
            await connection.execute(
                learners.update()
                .where(learners.c.learner_id == learner_id)
                .values(token_limit_override=body.token_limit, updated_at=now)
            )
            learner.token_limit_override = body.token_limit
            action = (
                "clear_learner_token_limit"
                if body.token_limit is None
                else "set_learner_token_limit"
            )
            await _record_audit(connection, learner_id, action, now)
        return await _usage_view(connection, learner)


@router.post("/reset")
async def reset_usage(learner_id: LearnerId, body: UsageReset) -> ControlLearnerUsage:
    async with get_engine().begin() as connection:
        learner = await _read_learner(connection, learner_id, lock=True)
        current_reset_at = await connection.scalar(latest_learner_usage_reset(learner_id))
        if current_reset_at != body.expected_reset_at:
            raise HTTPException(status_code=409, detail="learner_usage_reset_changed")
        reset_at = await reset_usage_periods(
            learner_ids=[learner_id], role=_ACTOR, connection=connection
        )
        await _record_audit(connection, learner_id, "reset_learner_usage", reset_at)
        return await _usage_view(connection, learner)
