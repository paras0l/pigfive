from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import ColumnElement, FromClause, Select

from pigfive.identity.learner_auth import utc_now
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

router = APIRouter()

JobKind = Literal["material", "assessment", "obsidian", "outbox"]
AccountType = Literal["registered", "experience", "guest"]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]
Limit = Annotated[int, Query(ge=1, le=100)]


class UserCounts(BaseModel):
    total: int
    registered: int
    experience: int
    guest: int
    active_sessions: int


class ModelUsage(BaseModel):
    events: int
    tokens: int


class JobCount(BaseModel):
    kind: JobKind
    status: str
    count: int


class Overview(BaseModel):
    status: Literal["ready"] = "ready"
    checked_at: datetime
    users: UserCounts
    model_usage_24h: ModelUsage
    job_counts: list[JobCount]


class UserRow(BaseModel):
    learner_id: str
    nickname: str
    account_type: AccountType
    created_at: datetime
    active_sessions: int


class JobRow(BaseModel):
    job_id: str
    kind: JobKind
    status: str
    attempt_count: int
    created_at: datetime
    completed_at: datetime | None


class Page[Item](BaseModel):
    items: list[Item]
    total: int
    offset: int
    limit: int


class SessionRevocation(BaseModel):
    learner_id: str
    revoked_sessions: int


def _unexpired_learner_session(now: datetime) -> ColumnElement[bool]:
    return sa.and_(
        tables.learner_sessions.c.revoked_at.is_(None),
        tables.learner_sessions.c.expires_at > now,
    )


def _active_learner_sessions(now: datetime) -> Select[Any]:
    learners = tables.learners
    sessions = tables.learner_sessions
    redemptions = tables.experience_code_redemptions
    codes = tables.experience_codes
    return (
        sa.select(sa.func.count().label("active_sessions"))
        .select_from(
            sessions.join(learners, learners.c.learner_id == sessions.c.learner_id)
            .outerjoin(redemptions, redemptions.c.learner_id == learners.c.learner_id)
            .outerjoin(codes, codes.c.code_id == redemptions.c.code_id)
        )
        .where(
            _unexpired_learner_session(now),
            sa.or_(
                learners.c.account_type.in_(("registered", "guest")),
                sa.and_(
                    learners.c.account_type == "experience",
                    codes.c.revoked_at.is_(None),
                    codes.c.expires_at > now,
                ),
            ),
        )
    )


def _job_projection(
    kind: JobKind,
    job_id: ColumnElement[Any],
    status: ColumnElement[Any],
    attempts: ColumnElement[Any],
    created: ColumnElement[Any],
    completed: ColumnElement[Any],
) -> Select[Any]:
    return sa.select(
        sa.cast(job_id, sa.String).label("job_id"),
        sa.literal(kind).label("kind"),
        status.label("status"),
        attempts.label("attempt_count"),
        created.label("created_at"),
        completed.label("completed_at"),
    )


def _job_source(kind: JobKind | None = None) -> FromClause:
    materials = tables.personalized_training_materials.c
    assessments = tables.learner_level_assessments.c
    obsidian = tables.obsidian_organizer_runs.c
    outbox = tables.outbox_messages.c
    sources = {
        "material": _job_projection(
            "material",
            materials.material_id,
            materials.status,
            materials.generation_attempt_count,
            materials.created_at,
            materials.completed_at,
        ),
        "assessment": _job_projection(
            "assessment",
            assessments.assessment_id,
            assessments.status,
            assessments.attempt_count,
            assessments.created_at,
            assessments.completed_at,
        ),
        "obsidian": _job_projection(
            "obsidian",
            obsidian.run_id,
            sa.case(
                (obsidian.status.in_(("completed", "failed", "noop")), obsidian.status),
                else_=obsidian.knowledge_status,
            ),
            obsidian.knowledge_attempt_count,
            obsidian.created_at,
            obsidian.completed_at,
        ),
        "outbox": _job_projection(
            "outbox",
            outbox.message_id,
            outbox.status,
            outbox.attempt_count,
            outbox.occurred_at,
            outbox.processed_at,
        ),
    }
    if kind is not None:
        return sources[kind].subquery()
    return sa.union_all(*sources.values()).subquery()


async def _read_page(
    connection: AsyncConnection,
    page: Select[Any],
    source: FromClause,
    *sort_keys: str,
    offset: int,
    limit: int,
) -> tuple[list[RowMapping], int]:
    total = sa.select(sa.func.count().label("total")).select_from(source).subquery()
    rows = page.offset(offset).limit(limit).subquery()
    result = (
        (
            await connection.execute(
                sa.select(total.c.total, *rows.c)
                .select_from(total.outerjoin(rows, sa.true()))
                .order_by(rows.c.created_at.desc(), *(rows.c[key].asc() for key in sort_keys))
            )
        )
        .mappings()
        .all()
    )
    return [row for row in result if row["created_at"] is not None], result[0]["total"]


@router.get("/v1/overview")
async def get_overview() -> Overview:
    now = utc_now()
    learners = tables.learners
    usage = tables.learner_model_usage_events
    jobs = _job_source()
    async with get_engine().connect() as connection:
        user_counts = (
            (
                await connection.execute(
                    sa.select(
                        sa.func.count().label("total"),
                        *(
                            sa.func.count().filter(learners.c.account_type == kind).label(kind)
                            for kind in ("registered", "experience", "guest")
                        ),
                        _active_learner_sessions(now).scalar_subquery().label("active_sessions"),
                    ).select_from(learners)
                )
            )
            .mappings()
            .one()
        )
        usage_counts = (
            (
                await connection.execute(
                    sa.select(
                        sa.func.count().label("events"),
                        sa.func.coalesce(sa.func.sum(usage.c.total_tokens), 0).label("tokens"),
                    ).where(usage.c.occurred_at.between(now - timedelta(hours=24), now))
                )
            )
            .mappings()
            .one()
        )
        job_counts = (
            (
                await connection.execute(
                    sa.select(jobs.c.kind, jobs.c.status, sa.func.count().label("count"))
                    .group_by(jobs.c.kind, jobs.c.status)
                    .order_by(jobs.c.kind, jobs.c.status)
                )
            )
            .mappings()
            .all()
        )
    return Overview(
        checked_at=now,
        users=UserCounts.model_validate(user_counts),
        model_usage_24h=ModelUsage.model_validate(usage_counts),
        job_counts=[JobCount.model_validate(row) for row in job_counts],
    )


@router.get("/v1/users")
async def list_users(
    offset: Offset = 0,
    limit: Limit = 25,
    q: Annotated[str, Query(max_length=255, pattern=r"^[^\x00]*$")] = "",
    account_type: AccountType | None = None,
    session_status: Literal["active", "inactive"] | None = None,
) -> Page[UserRow]:
    learners = tables.learners
    session_owner = tables.learner_sessions.c.learner_id
    counts = (
        _active_learner_sessions(utc_now())
        .add_columns(session_owner)
        .group_by(session_owner)
        .cte("valid_session_counts")
    )
    query = sa.select(
        learners.c.learner_id,
        learners.c.nickname,
        learners.c.account_type,
        learners.c.created_at,
        sa.func.coalesce(counts.c.active_sessions, 0).label("active_sessions"),
    ).select_from(learners.outerjoin(counts, counts.c.learner_id == learners.c.learner_id))
    term = q.strip()
    if term:
        query = query.where(
            sa.or_(
                learners.c.learner_id.icontains(term, autoescape=True),
                learners.c.nickname.icontains(term, autoescape=True),
                sa.and_(
                    learners.c.account_type == "registered",
                    learners.c.email.icontains(term, autoescape=True),
                ),
            )
        )
    if account_type is not None:
        query = query.where(learners.c.account_type == account_type)
    if session_status is not None:
        present = counts.c.learner_id.is_not(None)
        query = query.where(present if session_status == "active" else ~present)

    users = query.subquery()
    page = sa.select(users).order_by(users.c.created_at.desc(), users.c.learner_id)
    async with get_engine().connect() as connection:
        rows, total = await _read_page(
            connection, page, users, "learner_id", offset=offset, limit=limit
        )
    return Page[UserRow](
        items=[UserRow.model_validate(row) for row in rows], total=total, offset=offset, limit=limit
    )


@router.get("/v1/jobs")
async def list_jobs(
    offset: Offset = 0, limit: Limit = 25, kind: JobKind | None = None
) -> Page[JobRow]:
    jobs = _job_source(kind)
    page = sa.select(jobs).order_by(jobs.c.created_at.desc(), jobs.c.kind, jobs.c.job_id)
    async with get_engine().connect() as connection:
        rows, total = await _read_page(
            connection, page, jobs, "kind", "job_id", offset=offset, limit=limit
        )
    return Page[JobRow](
        items=[JobRow.model_validate(row) for row in rows], total=total, offset=offset, limit=limit
    )


@router.post("/v1/users/{learner_id}/revoke-sessions")
async def revoke_sessions(learner_id: Annotated[str, Path(max_length=128)]) -> SessionRevocation:
    learners = tables.learners
    sessions = tables.learner_sessions
    async with get_engine().begin() as connection:
        existing = await connection.scalar(
            sa.select(learners.c.learner_id)
            .where(learners.c.learner_id == learner_id)
            .with_for_update()
        )
        if existing is None:
            raise HTTPException(status_code=404, detail="learner_not_found")
        now = utc_now()
        updated = await connection.execute(
            sessions.update()
            .where(sessions.c.learner_id == learner_id, _unexpired_learner_session(now))
            .values(revoked_at=now)
        )
        await connection.execute(
            tables.control_audit_events.insert().values(
                audit_event_id=uuid4().hex,
                actor="local_operator",
                action="revoke_learner_sessions",
                target_id=learner_id,
                affected_count=updated.rowcount,
                created_at=now,
            )
        )
    return SessionRevocation(learner_id=learner_id, revoked_sessions=updated.rowcount)
