import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import ColumnElement, FromClause, Select

from pigfive.identity.learner_auth import utc_now
from pigfive.materials.generation_failures import material_failure_code
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

JobKind = Literal["material", "assessment", "obsidian", "outbox"]
_EVENT_LIMIT = 30
_ERROR_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,95}")


class JobRow(BaseModel):
    job_id: str
    kind: JobKind
    status: str
    attempt_count: int
    created_at: datetime
    completed_at: datetime | None


class JobEvent(BaseModel):
    event_id: str
    name: str
    occurred_at: datetime
    stage: str | None = None
    attempt: int | None = None
    result: str | None = None
    reason_code: str | None = None


class JobDetail(JobRow):
    checked_at: datetime
    learner_id: str | None = None
    stage: str | None = None
    runtime_kind: str | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    next_attempt_at: datetime | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    max_attempts: int | None = None
    error_code: str | None = None
    trigger: str | None = None
    reference_id: str | None = None
    outcome: str | None = None
    events: list[JobEvent] = Field(default_factory=list)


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


def _job_projections() -> dict[JobKind, Select[Any]]:
    materials = tables.personalized_training_materials.c
    assessments = tables.learner_level_assessments.c
    obsidian = tables.obsidian_organizer_runs.c
    outbox = tables.outbox_messages.c
    return {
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


def job_source(kind: JobKind | None = None) -> FromClause:
    sources = _job_projections()
    if kind is not None:
        return sources[kind].subquery()
    return sa.union_all(*sources.values()).subquery()


def _detail_query(kind: JobKind, job_id: str | UUID) -> Select[Any]:
    summary = _job_projections()[kind]
    match kind:
        case "material":
            c = tables.personalized_training_materials.c
            return summary.add_columns(
                c.learner_id,
                c.runtime_kind,
                c.claimed_by,
                c.lease_expires_at,
                c.next_generation_attempt_at.label("next_attempt_at"),
                c.started_at,
                c.updated_at,
                c.generation_error_code.label("error_code"),
                c.request_origin.label("trigger"),
            ).where(c.material_id == job_id)
        case "assessment":
            c = tables.learner_level_assessments.c
            return summary.add_columns(
                c.learner_id,
                c.current_node.label("stage"),
                c.runtime_kind,
                c.claimed_by,
                c.lease_expires_at,
                c.next_attempt_at,
                c.updated_at,
                c.max_attempts,
                c.error_code,
                c.trigger_kind.label("trigger"),
                c.trigger_workflow_run_id.label("reference_id"),
                c.outcome_code.label("outcome"),
            ).where(c.assessment_id == job_id)
        case "obsidian":
            c = tables.obsidian_organizer_runs.c
            return summary.add_columns(
                c.learner_id,
                c.knowledge_status.label("stage"),
                c.runtime_kind,
                c.knowledge_claimed_by.label("claimed_by"),
                c.knowledge_lease_expires_at.label("lease_expires_at"),
                c.error_code,
                c.trigger_type.label("trigger"),
            ).where(c.run_id == job_id)
        case "outbox":
            outbox = tables.outbox_messages
            c = outbox.c
            delivery = tables.vault_delivery_commands
            return (
                summary.add_columns(
                    delivery.c.learner_id,
                    delivery.c.status.label("stage"),
                    delivery.c.lease_owner.label("claimed_by"),
                    delivery.c.lease_expires_at,
                    sa.case(
                        (
                            c.status.in_(("pending", "denoising"))
                            & delivery.c.lease_owner.is_(None),
                            c.available_at,
                        )
                    ).label("next_attempt_at"),
                    delivery.c.updated_at,
                    c.topic.label("trigger"),
                    c.aggregate_id.label("reference_id"),
                )
                .select_from(outbox.outerjoin(delivery, c.message_id == delivery.c.message_id))
                .where(c.message_id == job_id)
            )


def _event_query(kind: JobKind, job_id: str | UUID) -> Select[Any] | None:
    match kind:
        case "material":
            c = tables.personalized_material_events.c
            return (
                sa.select(
                    sa.cast(c.event_id, sa.String).label("event_id"),
                    c.event_type.label("name"),
                    c.occurred_at,
                    sa.func.coalesce(
                        sa.func.nullif(c.detail["failed_node"].astext, ""), c.stage
                    ).label("stage"),
                    c.attempt,
                    c.detail["phase"].astext.label("result"),
                    sa.func.coalesce(
                        c.detail["reason_code"].astext,
                        c.detail["issue_code"].astext,
                        c.detail["error_code"].astext,
                        sa.case((c.event_type == "lease_recovered", "generation_lease_expired")),
                    ).label("reason_code"),
                )
                .where(c.material_id == job_id)
                .order_by(c.occurred_at.desc(), c.event_id.desc())
            )
        case "assessment":
            c = tables.tool_usage_ledger.c
            return (
                sa.select(
                    c.invocation_key.label("event_id"),
                    c.tool_name.label("name"),
                    c.created_at.label("occurred_at"),
                )
                .where(c.workflow_run_id == job_id)
                .order_by(c.created_at.desc(), c.invocation_key.desc())
            )
        case "outbox":
            c = tables.vault_delivery_attempts.c
            return (
                sa.select(
                    sa.cast(c.attempt_id, sa.String).label("event_id"),
                    sa.literal("delivery_attempt").label("name"),
                    c.occurred_at,
                    c.attempt_number.label("attempt"),
                    c.result,
                    c.error_code.label("reason_code"),
                )
                .where(c.message_id == job_id)
                .order_by(c.attempt_number.desc(), c.attempt_id.desc())
            )
        case "obsidian":
            return None


def _job_error_code(kind: JobKind, reason: str | None) -> str | None:
    if not reason:
        return None
    if kind == "material":
        return material_failure_code(reason)
    # Older worker exceptions append arbitrary diagnostic text after the type.
    code = reason.partition(":")[0]
    return code if _ERROR_CODE.fullmatch(code) else "unknown"


async def _recent_events(
    connection: AsyncConnection, kind: JobKind, job_id: str | UUID
) -> list[JobEvent]:
    query = _event_query(kind, job_id)
    if query is None:
        return []
    rows = (await connection.execute(query.limit(_EVENT_LIMIT))).mappings()
    events = []
    for row in rows:
        events.append(
            JobEvent.model_validate(
                {**row, "reason_code": _job_error_code(kind, row.get("reason_code"))}
            )
        )
    return events


async def read_job_detail(kind: JobKind, job_id: str) -> JobDetail | None:
    key: str | UUID = job_id
    if kind == "outbox":
        try:
            key = UUID(job_id)
        except ValueError:
            return None

    async with get_engine().connect() as connection:
        # A worker can change the job and its events between reads.
        await connection.execution_options(isolation_level="REPEATABLE READ")
        checked_at = utc_now()
        row = (await connection.execute(_detail_query(kind, key))).mappings().one_or_none()
        if row is None:
            return None
        events = await _recent_events(connection, kind, key)

    error_code = _job_error_code(kind, row.get("error_code"))
    attempt_count = row["attempt_count"]
    stage = row.get("stage")
    if kind == "material" and events:
        stage = events[0].stage
        if events[0].occurred_at == row["updated_at"]:
            error_code = events[0].reason_code or error_code
    if kind == "outbox" and events:
        error_code = events[0].reason_code
        # Plugin claims are recorded directly on the delivery attempt ledger.
        attempt_count = max(attempt_count, events[0].attempt or 0)
    return JobDetail.model_validate(
        {
            **row,
            "checked_at": checked_at,
            "stage": stage,
            "attempt_count": attempt_count,
            "error_code": error_code,
            "events": events,
        }
    )
