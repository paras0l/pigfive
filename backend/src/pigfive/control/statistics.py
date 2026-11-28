"""Aggregated generation and answer outcomes for the developer cockpit."""

from collections import Counter, defaultdict
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel, Field, computed_field
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.contracts.teaching import IntensiveDetailKind, IntensiveDetailMode
from pigfive.control.agent import SKILL_CATALOG
from pigfive.identity.learner_auth import utc_now
from pigfive.materials.generation_failures import material_failure_code
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

router = APIRouter()


class Outcomes(BaseModel):
    succeeded: int = 0
    failed: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def success_rate(self) -> float | None:
        settled = self.succeeded + self.failed
        return self.succeeded / settled if settled else None


class MaterialCause(BaseModel):
    reason: str
    terminal: int = 0
    retry: int = 0
    repair: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def count(self) -> int:
        return self.terminal + self.retry + self.repair


class StageFailures(BaseModel):
    stage: str
    count: int
    causes: list[MaterialCause]


class Materials(Outcomes):
    pending: int
    failures: list[StageFailures]


class ReasonCount(BaseModel):
    reason: str
    count: int


class SkillCount(BaseModel):
    skill_id: str | None
    name: str | None
    count: int


class DetailUsage(BaseModel):
    kind: IntensiveDetailKind
    mode: IntensiveDetailMode
    offered: int
    opened: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def open_rate(self) -> float:
        return self.opened / self.offered


class Answers(Outcomes):
    initial: Outcomes
    follow_up: Outcomes
    skills: list[SkillCount]
    failures: list[ReasonCount]
    optional_details: list[DetailUsage] = Field(default_factory=list)


class Statistics(BaseModel):
    checked_at: datetime
    materials: Materials
    intensive_reading: Answers


_MATERIAL_EVENTS = {
    "generation_failed": "terminal",
    "semantic_review_rejected": "terminal",
    "generation_retry_scheduled": "retry",
    "lease_recovered": "retry",
    "reading_candidate_retried": "repair",
    "reading_cache_rejected": "repair",
    "assessment_deterministic_fallback": "repair",
    "semantic_repair_requested": "repair",
}


async def _material_failures(connection: AsyncConnection) -> list[StageFailures]:
    events = tables.personalized_material_events.c
    jobs = tables.personalized_training_materials.c
    reviewed = events.event_type == "semantic_review_rejected"
    stage = sa.case(
        (reviewed, "review"),
        (events.event_type == "semantic_repair_requested", "review"),
        (events.event_type.in_(("reading_candidate_retried", "reading_cache_rejected")), "article"),
        (events.event_type == "assessment_deterministic_fallback", "assessment"),
        (events.event_type == "lease_recovered", "worker"),
        else_=sa.func.coalesce(
            sa.func.nullif(events.detail["failed_node"].astext, ""),
            sa.case(
                (
                    events.stage.in_(
                        ("article", "question", "language", "quality", "review", "publish")
                    ),
                    events.stage,
                )
            ),
            "unknown",
        ),
    )
    reason = sa.func.coalesce(
        events.detail["reason_code"].astext,
        events.detail["issue_code"].astext,
        events.detail["error_code"].astext,
        events.detail["reason_type"].astext,
        sa.case(
            (events.event_type == "lease_recovered", "generation_lease_expired"),
            (
                reviewed
                & (events.detail["reviewer_id"].astext == "personalized_content_review_agent"),
                "automated_quality_review_rejected",
            ),
            (
                reviewed & events.detail["reviewer_id"].astext.is_not(None),
                "human_semantic_review_rejected",
            ),
            (reviewed, "review_rejected"),
        ),
    )
    recorded = sa.select(
        events.event_type.label("event_type"), stage.label("stage"), reason.label("reason")
    ).where(events.event_type.in_(_MATERIAL_EVENTS))
    # Some older jobs have only a terminal status. Use it once when that event is absent.
    terminal_event = sa.case(
        (jobs.status == "rejected", "semantic_review_rejected"), else_="generation_failed"
    )
    legacy = sa.select(
        terminal_event,
        sa.case((jobs.status == "rejected", "review"), else_="unknown"),
        jobs.generation_error_code,
    ).where(
        jobs.status.in_(("generation_failed", "rejected")),
        ~sa.exists().where(
            events.material_id == jobs.material_id, events.event_type == terminal_event
        ),
    )
    values = sa.union_all(recorded, legacy).subquery()
    rows = await connection.execute(sa.select(*values.c, sa.func.count()).group_by(*values.c))
    counts: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    for event_type, failed_stage, raw_reason, count in rows:
        disposition = _MATERIAL_EVENTS[event_type]
        counts[failed_stage][material_failure_code(raw_reason)][disposition] += count

    stages = []
    for failed_stage, reasons in counts.items():
        causes = [
            MaterialCause(reason=code, **counts_by_kind) for code, counts_by_kind in reasons.items()
        ]
        stages.append(
            StageFailures(
                stage=failed_stage,
                count=sum(item.count for item in causes),
                causes=sorted(causes, key=lambda item: (-item.count, item.reason)),
            )
        )
    return sorted(stages, key=lambda item: (-item.count, item.stage))


async def _materials(connection: AsyncConnection) -> Materials:
    jobs = tables.personalized_training_materials.c
    statuses = dict(
        (await connection.execute(sa.select(jobs.status, sa.func.count()).group_by(jobs.status)))
        .tuples()
        .all()
    )
    succeeded = sum(statuses.get(state, 0) for state in ("ready", "in_progress", "completed"))
    failed = sum(statuses.get(state, 0) for state in ("generation_failed", "rejected"))
    return Materials(
        succeeded=succeeded,
        failed=failed,
        pending=sum(statuses.values()) - succeeded - failed,
        failures=await _material_failures(connection),
    )


async def _answers(connection: AsyncConnection) -> Answers:
    events = tables.intensive_answer_events.c
    dimensions = (events.answer_kind, events.skill_id, events.failure_reason)
    rows = await connection.execute(sa.select(*dimensions, sa.func.count()).group_by(*dimensions))
    kinds = {"initial": Outcomes(), "follow_up": Outcomes()}
    skills: Counter[str | None] = Counter()
    failures: Counter[str] = Counter()
    for kind, skill_id, reason, count in rows:
        skills[skill_id] += count
        if reason is None:
            kinds[kind].succeeded += count
        else:
            kinds[kind].failed += count
            failures[reason] += count
    names = {entry.skill_id: entry.name for entry in SKILL_CATALOG}
    offers = tables.intensive_detail_usage.c
    details = await connection.execute(
        sa.select(
            offers.detail_kind, offers.delivery_mode, sa.func.count(),
            sa.func.count(offers.first_opened_at),
        ).group_by(offers.detail_kind, offers.delivery_mode)
        .order_by(offers.detail_kind, offers.delivery_mode)
    )
    return Answers(
        succeeded=sum(item.succeeded for item in kinds.values()),
        failed=sum(item.failed for item in kinds.values()),
        initial=kinds["initial"],
        follow_up=kinds["follow_up"],
        optional_details=[
            DetailUsage(kind=kind, mode=mode, offered=offered, opened=opened)
            for kind, mode, offered, opened in details
        ],
        skills=[
            SkillCount(
                skill_id=skill_id, name=names.get(skill_id) if skill_id else None, count=count
            )
            for skill_id, count in sorted(
                skills.items(), key=lambda pair: (-pair[1], pair[0] or "")
            )
        ],
        failures=[
            ReasonCount(reason=reason, count=count)
            for reason, count in sorted(failures.items(), key=lambda pair: (-pair[1], pair[0]))
        ],
    )


@router.get("/v1/statistics")
async def get_statistics() -> Statistics:
    async with get_engine().connect() as connection:
        await connection.execution_options(isolation_level="REPEATABLE READ")
        return Statistics(
            checked_at=utc_now(),
            materials=await _materials(connection),
            intensive_reading=await _answers(connection),
        )
