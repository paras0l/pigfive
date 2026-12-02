"""Pilot measurement and audited controls mounted behind the cockpit token."""

from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.learner_assessment.catalog import PILOT_VERSION, POINTS, SHORT_QUESTIONS, item_titles
from pigfive.learner_assessment.domain import RULE_VERSION, ProjectionReplay
from pigfive.learner_assessment.storage import (
    TOPIC,
    enqueue_projection,
    evidence_from_row,
    exclusions,
    lock_key,
    pilot_setting,
)
from pigfive.learner_assessment.tables import (
    evidence,
    excluded_item,
    observation,
    pilot,
    quiz,
    state,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

router = APIRouter(prefix="/v1/assessment-pilot", tags=["control-assessment"])

Metric = Literal[
    "attribution",
    "coverage",
    "diagnosis",
    "diagnosis_seconds",
    "transfer",
    "understanding",
    "projection",
]
METRICS: tuple[Metric, ...] = (
    "attribution",
    "coverage",
    "diagnosis",
    "diagnosis_seconds",
    "transfer",
    "understanding",
    "projection",
)


class PilotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    expected_version: int = Field(ge=0, lt=2_147_483_647)


class ObservationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    metric: Metric
    kind: Literal["baseline", "target", "sample"]
    period_from: date
    period_through: date
    numerator: float | None = Field(default=None, ge=0, le=1e12)
    denominator: int | None = Field(default=None, ge=1, le=1_000_000_000)
    note: str = Field(min_length=1, max_length=1500)

    @model_validator(mode="after")
    def validate_interval_and_values(self) -> "ObservationInput":
        if self.period_through < self.period_from:
            raise ValueError("assessment_observation_period_invalid")
        if (self.numerator is None) != (self.denominator is None):
            raise ValueError("assessment_observation_sample_incomplete")
        if (
            self.numerator is not None
            and self.denominator is not None
            and self.metric != "diagnosis_seconds"
            and self.numerator > self.denominator
        ):
            raise ValueError("assessment_observation_ratio_invalid")
        return self


class ItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: bool
    reason: str = Field(min_length=1, max_length=800)


def _measurement(numerator: float | int, denominator: int) -> dict[str, float | int | None]:
    return {"numerator": numerator if denominator else None, "denominator": denominator}


@router.get("")
async def get_pilot(days: Annotated[int, Query(ge=1, le=90)] = 30) -> dict[str, Any]:
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    async with get_engine().connect() as connection:
        enabled, version = await pilot_setting(connection)
        disabled = await exclusions(connection)
        rows = (
            (
                await connection.execute(
                    sa.select(evidence)
                    .where(
                        evidence.c.observed_at <= now,
                    )
                    .order_by(evidence.c.observed_at, evidence.c.evidence_id)
                )
            )
            .mappings()
            .all()
        )
        sessions = (
            (
                await connection.execute(
                    sa.select(quiz).where(quiz.c.started_at >= since, quiz.c.started_at <= now)
                )
            )
            .mappings()
            .all()
        )
        recent_observations = (
            (
                await connection.execute(
                    sa.select(observation)
                    .order_by(
                        observation.c.created_at.desc(),
                        observation.c.observation_id.desc(),
                    )
                    .limit(50)
                )
            )
            .mappings()
            .all()
        )
        pending = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(tables.outbox_messages)
            .where(
                tables.outbox_messages.c.topic == TOPIC,
                tables.outbox_messages.c.status == "pending",
            )
        )
        due = await connection.scalar(
            sa.select(sa.func.count()).select_from(state).where(state.c.due_at <= now)
        )
    participants = set()
    covered = set()
    readings = Counter[str]()
    point_counts: dict[str, Counter[str]] = defaultdict(Counter)
    projected = 0
    total_received = 0
    latency_total = 0.0
    transfer_numerator = 0
    transfer_denominator = 0
    replays: dict[tuple[str, str], ProjectionReplay] = defaultdict(ProjectionReplay)
    for row in rows:
        if row["item_id"] in disabled:
            continue
        point_id = row["point_id"]
        learner_id = row["learner_id"]
        recent = row["observed_at"] >= since
        if recent:
            participants.add(learner_id)
            if row["outcome"] != "exposure":
                covered.add((learner_id, point_id))
                readings[row["scene"]] += 1
                point_counts[point_id][row["scene"]] += 1
        if row["created_at"] >= since:
            total_received += 1
            if row["processed_at"] is not None:
                projected += 1
                latency_total += max(0, (row["processed_at"] - row["created_at"]).total_seconds())
        if row["scene"] == "reading":
            replay = replays[(learner_id, point_id)]
            item = evidence_from_row(row)
            if recent and replay.offers_delayed_validation(item):
                transfer_denominator += 1
                transfer_numerator += int(item.outcome == "independent")
            replay.apply(item)

    offered = tested = confirmed = diagnostic_sessions = 0
    diagnostic_seconds = 0.0
    for session in sessions:
        diagnostic = [
            item
            for item in session["items"]
            if item["predicted_error"] and item["item_id"] not in disabled
        ]
        offered += len(diagnostic)
        if not diagnostic or session["completed_at"] is None:
            continue
        diagnostic_sessions += 1
        diagnostic_seconds += (session["completed_at"] - session["started_at"]).total_seconds()
        for item in diagnostic:
            question = SHORT_QUESTIONS[item["item_id"]]
            tested += 1
            confirmed += int(
                session["answers"][question.item_id] != question.answer
                and question.error_key == item["predicted_error"]
            )

    return {
        "enabled": enabled,
        "version": version,
        "catalog_version": PILOT_VERSION,
        "rule_version": RULE_VERSION,
        "days": days,
        "since": since,
        "as_of": now,
        "participants": len(participants),
        "reading_answers": readings["reading"],
        "short_answers": readings["quiz"],
        "due": due,
        "pending_events": pending,
        "diagnostic_open_items": offered - tested,
        "mean_projection_seconds": latency_total / projected if projected else None,
        "measurements": {
            "attribution": _measurement(0, 0),
            "coverage": _measurement(len(covered), len(participants) * len(POINTS)),
            "diagnosis": _measurement(confirmed, tested),
            "diagnosis_seconds": _measurement(diagnostic_seconds, diagnostic_sessions),
            "transfer": _measurement(transfer_numerator, transfer_denominator),
            "understanding": _measurement(0, 0),
            "projection": _measurement(projected, total_received),
        },
        "points": [
            {
                "id": key,
                "title": point.title,
                "reading": point_counts[key]["reading"],
                "quiz": point_counts[key]["quiz"],
            }
            for key, point in POINTS.items()
        ],
        "items": [
            {"id": key, "title": title, "enabled": key not in disabled}
            for key, title in item_titles().items()
        ],
        "observations": [dict(row) for row in recent_observations],
    }


async def _audit(
    connection: AsyncConnection, action: str, target: str, now: datetime, count: int = 1
) -> None:
    await connection.execute(
        tables.control_audit_events.insert().values(
            audit_event_id=f"control_audit_{uuid4().hex}",
            actor="local_operator",
            action=action,
            target_id=target,
            affected_count=count,
            created_at=now,
        )
    )


@router.put("")
async def change_pilot(body: PilotUpdate) -> dict[str, Any]:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await lock_key(connection, PILOT_VERSION)
        enabled, version = await pilot_setting(connection)
        if version != body.expected_version:
            raise HTTPException(status.HTTP_409_CONFLICT, "assessment_pilot_version_conflict")
        if enabled == body.enabled:
            return {"enabled": enabled, "version": version}
        upsert = pg_insert(pilot).values(
            pilot_id=PILOT_VERSION, enabled=body.enabled, version=version + 1, updated_at=now
        )
        await connection.execute(
            upsert.on_conflict_do_update(
                index_elements=[pilot.c.pilot_id],
                set_={
                    "enabled": body.enabled,
                    "version": version + 1,
                    "updated_at": now,
                },
            )
        )
        await _audit(
            connection,
            "enable_assessment_pilot" if body.enabled else "pause_assessment_pilot",
            PILOT_VERSION,
            now,
        )
    return {"enabled": body.enabled, "version": version + 1}


@router.post("/observations")
async def add_observation(body: ObservationInput) -> dict[str, str]:
    now = datetime.now(UTC)
    observation_id = body.request_id.hex
    fields = body.model_dump(exclude={"request_id"})
    async with get_engine().begin() as connection:
        inserted = await connection.scalar(
            pg_insert(observation)
            .values(
                observation_id=observation_id,
                created_at=now,
                **fields,
            )
            .on_conflict_do_nothing(index_elements=[observation.c.observation_id])
            .returning(observation.c.observation_id)
        )
        if inserted:
            await _audit(connection, "record_assessment_observation", observation_id, now)
        else:
            saved = (
                (
                    await connection.execute(
                        sa.select(observation).where(observation.c.observation_id == observation_id)
                    )
                )
                .mappings()
                .one()
            )
            if any(saved[key] != value for key, value in fields.items()):
                raise HTTPException(
                    status.HTTP_409_CONFLICT, "assessment_observation_request_conflict"
                )
    return {"observation_id": observation_id}


@router.put("/items/{item_id}")
async def change_item(item_id: str, body: ItemUpdate) -> dict[str, int]:
    if item_id not in item_titles():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "assessment_item_unknown")
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await lock_key(connection, f"assessment-item:{item_id}")
        disabled = item_id in await exclusions(connection)
        if disabled == (not body.enabled):
            return {"requeued": 0}
        if body.enabled:
            await connection.execute(
                excluded_item.delete().where(excluded_item.c.item_id == item_id)
            )
        else:
            await connection.execute(
                excluded_item.insert().values(item_id=item_id, reason=body.reason, created_at=now)
            )
        affected = (
            await connection.execute(
                sa.select(
                    evidence.c.learner_id,
                    evidence.c.point_id,
                    evidence.c.scene,
                )
                .where(evidence.c.item_id == item_id)
                .distinct()
            )
        ).all()
        for learner_id, point_id, scene in affected:
            await enqueue_projection(connection, learner_id, point_id, scene, now)
        await _audit(
            connection,
            "restore_assessment_item" if body.enabled else "exclude_assessment_item",
            item_id,
            now,
            len(affected),
        )
    return {"requeued": len(affected)}
