"""Learner-owned progress, full-reading entry, and server-scored review."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.learner_assessment.catalog import (
    ERROR_LABELS,
    PILOT_VERSION,
    POINTS,
    SHORT_QUESTIONS,
    articles,
)
from pigfive.learner_assessment.domain import Projection, project
from pigfive.learner_assessment.readings import pilot_material_id, prepare_reading
from pigfive.learner_assessment.storage import (
    TOPIC,
    EvidenceWrite,
    evidence_from_row,
    exclusions,
    in_scope,
    lock_key,
    pilot_setting,
    record,
)
from pigfive.learner_assessment.tables import evidence, quiz, state
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine

router = APIRouter(prefix="/v1/learner-assessment", tags=["learner-assessment"])


class QuizStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    point_ids: list[str] = Field(min_length=1, max_length=2)

    @field_validator("point_ids")
    @classmethod
    def valid_points(cls, points: list[str]) -> list[str]:
        if len(set(points)) != len(points) or any(point not in POINTS for point in points):
            raise ValueError("assessment_points_invalid")
        return points


class QuizSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict[str, Literal["A", "B"]] = Field(min_length=1, max_length=2)


def _learner_id(request: Request) -> str:
    return str(request.state.learner_identity.learner_id)


async def _require_enabled(connection: AsyncConnection) -> None:
    enabled, _ = await pilot_setting(connection)
    if not enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "assessment_pilot_paused")


async def _projections(
    connection: AsyncConnection, learner_id: str
) -> dict[tuple[str, str], Projection]:
    rows = (
        await connection.execute(sa.select(state).where(state.c.learner_id == learner_id))
    ).mappings()
    return {
        (row["point_id"], row["scene"]): Projection.model_validate(row["projection"])
        for row in rows
    }


def _evidence_view(row: RowMapping) -> dict[str, Any]:
    return {
        "id": row["evidence_id"],
        "point_id": row["point_id"],
        "scene": row["scene"],
        "outcome": row["outcome"],
        "observed_at": row["observed_at"],
        "error": ERROR_LABELS.get(row["error_key"]),
        "title": row["detail"].get("title"),
        "quote": row["detail"].get("quote"),
        "response": row["detail"].get("response"),
        "explanation": row["detail"].get("explanation"),
    }


def _short_offer(reading: Projection, short: Projection, now: datetime) -> tuple[str, str | None]:
    if short.phase in ("weak", "check"):
        return short.phase, short.error_key
    if reading.phase in ("weak", "check") and (
        short.latest_at is None
        or (reading.latest_at is not None and short.latest_at < reading.latest_at)
    ):
        return reading.phase, reading.error_key
    if short.next_review_at is not None and short.next_review_at <= now:
        return "due", None
    return ("practice" if short.measured else "untested"), None


def _projection_view(projection: Projection, now: datetime) -> dict[str, Any]:
    return {
        **projection.model_dump(mode="json"),
        "review_due": projection.next_review_at is not None and projection.next_review_at <= now,
    }


@router.get("")
async def get_progress(request: Request) -> dict[str, Any]:
    learner_id = _learner_id(request)
    now = datetime.now(UTC)
    recent_evidence = (
        sa.select(
            evidence,
            sa.func.row_number()
            .over(
                partition_by=evidence.c.point_id,
                order_by=(evidence.c.observed_at.desc(), evidence.c.evidence_id.desc()),
            )
            .label("position"),
        )
        .where(evidence.c.learner_id == learner_id, in_scope())
        .subquery()
    )
    async with get_engine().connect() as connection:
        enabled, _ = await pilot_setting(connection)
        projections = await _projections(connection, learner_id)
        disabled = await exclusions(connection)
        outbox = tables.outbox_messages
        pending = bool(
            await connection.scalar(
                sa.select(
                    sa.exists().where(
                        outbox.c.aggregate_id == learner_id,
                        outbox.c.topic == TOPIC,
                        outbox.c.status == "pending",
                    )
                )
            )
        )
        if not enabled and not projections and not pending:
            return {
                "enabled": False,
                "coverage": 0,
                "total": len(POINTS),
                "points": [],
                "next_reading": None,
                "pending": False,
                "catalog_version": PILOT_VERSION,
            }
        rows = (
            (
                await connection.execute(
                    sa.select(recent_evidence)
                    .where(
                        recent_evidence.c.position <= 6,
                    )
                    .order_by(recent_evidence.c.observed_at.desc())
                )
            )
            .mappings()
            .all()
        )
        materials = tables.personalized_training_materials
        ids = [pilot_material_id(learner_id, key) for key in articles()]
        finished = set(
            (
                await connection.scalars(
                    sa.select(materials.c.material_id).where(
                        materials.c.learner_id == learner_id,
                        materials.c.material_id.in_(ids),
                        materials.c.status == "completed",
                    )
                )
            ).all()
        )
    coverage = 0
    points = []
    for point_id, point in POINTS.items():
        reading = projections.get((point_id, "reading"), Projection())
        short = projections.get((point_id, "quiz"), Projection())
        coverage += int(reading.measured or short.measured)
        mode, _ = _short_offer(reading, short, now)
        points.append(
            {
                "id": point_id,
                "title": point.title,
                "can_do": point.can_do,
                "related": point.related,
                "reading": _projection_view(reading, now),
                "quiz": _projection_view(short, now),
                "short_offer": mode,
                "can_review": enabled
                and any(
                    q.point_id == point_id and q.item_id not in disabled
                    for q in SHORT_QUESTIONS.values()
                ),
                "recent_evidence": [
                    _evidence_view(row) for row in rows if row["point_id"] == point_id
                ],
            }
        )
    next_reading = next(
        (
            {"key": item.key, "title": item.title}
            for item in articles().values()
            if enabled
            and pilot_material_id(learner_id, item.key) not in finished
            and item.reading_item_id not in disabled
            and item.grammar_item_id not in disabled
        ),
        None,
    )
    return {
        "enabled": enabled,
        "catalog_version": PILOT_VERSION,
        "total": len(POINTS),
        "coverage": coverage,
        "points": points,
        "next_reading": next_reading,
        "pending": pending or any(row["processed_at"] is None for row in rows),
    }


@router.get("/runs/{run_id}")
async def get_run_changes(run_id: str, request: Request) -> dict[str, Any]:
    learner_id = _learner_id(request)
    async with get_engine().connect() as connection:
        rows = (
            (
                await connection.execute(
                    sa.select(evidence).where(
                        evidence.c.learner_id == learner_id,
                        evidence.c.run_id == run_id,
                        in_scope(),
                    )
                )
            )
            .mappings()
            .all()
        )
        if not rows:
            return {"status": "none", "changes": []}
        if any(row["processed_at"] is None for row in rows):
            return {"status": "pending", "changes": []}
        changes = []
        for row in rows:
            earlier = (
                (
                    await connection.execute(
                        sa.select(evidence).where(
                            evidence.c.learner_id == learner_id,
                            evidence.c.point_id == row["point_id"],
                            evidence.c.scene == "reading",
                            in_scope(),
                            sa.tuple_(evidence.c.observed_at, evidence.c.evidence_id)
                            < sa.tuple_(row["observed_at"], row["evidence_id"]),
                        )
                    )
                )
                .mappings()
                .all()
            )
            trail = [evidence_from_row(entry) for entry in earlier]
            before = project(trail)
            after = project([*trail, evidence_from_row(row)])
            changes.append(
                {
                    **_evidence_view(row),
                    "point_title": POINTS[row["point_id"]].title,
                    "before": before.phase,
                    "after": after.phase,
                    "first_independent": before.first_independent_at is None
                    and after.first_independent_at is not None,
                }
            )
    return {"status": "ready", "changes": changes}


@router.post("/readings/{key}")
async def create_pilot_reading(key: str, request: Request) -> dict[str, str]:
    item = articles().get(key)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "assessment_reading_unknown")
    async with get_engine().begin() as connection:
        await _require_enabled(connection)
        disabled = await exclusions(connection)
        if item.reading_item_id in disabled or item.grammar_item_id in disabled:
            raise HTTPException(status.HTTP_409_CONFLICT, "assessment_reading_under_review")
        material_id = await prepare_reading(
            connection, _learner_id(request), key, datetime.now(UTC)
        )
    return {"material_id": material_id}


def _quiz_view(row: RowMapping) -> dict[str, Any]:
    selected = row["answers"]
    questions = []
    for item in row["items"]:
        question = SHORT_QUESTIONS[item["item_id"]]
        view = {
            "id": question.item_id,
            "point_id": question.point_id,
            "title": POINTS[question.point_id].title,
            "prompt": question.prompt,
            "options": {"A": question.options[0], "B": question.options[1]},
        }
        if selected is not None:
            view["feedback"] = {
                "correct": selected[question.item_id] == question.answer,
                "answer": question.answer,
                "explanation": question.explanation,
            }
        questions.append(view)
    return {
        "id": row["quiz_id"],
        "questions": questions,
        "completed": row["completed_at"] is not None,
    }


@router.post("/quizzes")
async def start_quiz(body: QuizStart, request: Request) -> dict[str, Any]:
    learner_id = _learner_id(request)
    quiz_id = sha256(f"{learner_id}:{body.request_id}".encode()).hexdigest()
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        await lock_key(connection, f"assessment-quiz:{learner_id}")
        scope = (quiz.c.learner_id == learner_id, quiz.c.quiz_id == quiz_id)
        existing = (
            (await connection.execute(sa.select(quiz).where(*scope))).mappings().one_or_none()
        )
        if existing:
            if [item["point_id"] for item in existing["items"]] != body.point_ids:
                raise HTTPException(status.HTTP_409_CONFLICT, "assessment_quiz_request_conflict")
            return _quiz_view(existing)
        await _require_enabled(connection)
        disabled = await exclusions(connection)
        projections = await _projections(connection, learner_id)
        used = dict(
            (
                await connection.execute(
                    sa.select(
                        evidence.c.item_id,
                        sa.func.count(),
                    )
                    .where(evidence.c.learner_id == learner_id, evidence.c.scene == "quiz")
                    .group_by(evidence.c.item_id)
                )
            )
            .tuples()
            .all()
        )
        items = []
        for point_id in body.point_ids:
            candidates = [
                q
                for q in SHORT_QUESTIONS.values()
                if q.point_id == point_id and q.item_id not in disabled
            ]
            if not candidates:
                raise HTTPException(status.HTTP_409_CONFLICT, "assessment_question_unavailable")
            question = min(candidates, key=lambda item: used.get(item.item_id, 0))
            mode, error_key = _short_offer(
                projections.get((point_id, "reading"), Projection()),
                projections.get((point_id, "quiz"), Projection()),
                now,
            )
            items.append(
                {
                    "item_id": question.item_id,
                    "point_id": point_id,
                    "mode": mode,
                    "predicted_error": error_key if error_key == question.error_key else None,
                }
            )
        saved = (
            (
                await connection.execute(
                    quiz.insert()
                    .values(
                        quiz_id=quiz_id,
                        learner_id=learner_id,
                        items=items,
                        started_at=now,
                    )
                    .returning(quiz)
                )
            )
            .mappings()
            .one()
        )
    return _quiz_view(saved)


@router.post("/quizzes/{quiz_id}/submit")
async def submit_quiz(quiz_id: str, body: QuizSubmit, request: Request) -> dict[str, Any]:
    learner_id = _learner_id(request)
    async with get_engine().begin() as connection:
        scope = (quiz.c.learner_id == learner_id, quiz.c.quiz_id == quiz_id)
        row = (
            (await connection.execute(sa.select(quiz).where(*scope).with_for_update()))
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "assessment_quiz_not_found")
        if row["answers"] is not None:
            if row["answers"] != body.answers:
                raise HTTPException(status.HTTP_409_CONFLICT, "assessment_quiz_already_submitted")
            return _quiz_view(row)
        item_ids = {entry["item_id"] for entry in row["items"]}
        if body.answers.keys() != item_ids:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "assessment_quiz_answers_incomplete"
            )
        for item_id in sorted(item_ids):
            await lock_key(connection, f"assessment-item:{item_id}")
        if (await exclusions(connection)) & item_ids:
            raise HTTPException(status.HTTP_409_CONFLICT, "assessment_question_under_review")
        now = datetime.now(UTC)
        for item in row["items"]:
            question = SHORT_QUESTIONS[item["item_id"]]
            selected = body.answers[question.item_id]
            correct = selected == question.answer
            await record(
                connection,
                EvidenceWrite(
                    learner_id,
                    question.point_id,
                    "quiz",
                    question.item_id,
                    question.item_id,
                    f"{quiz_id}:{question.item_id}",
                    "independent" if correct else "missed",
                    now,
                    error_key=None if correct else question.error_key,
                    detail={
                        "title": "复习短测",
                        "quote": question.prompt,
                        "explanation": question.explanation,
                        "first_answer": selected,
                        "response": question.options[0 if selected == "A" else 1],
                        "mapping_version": PILOT_VERSION,
                    },
                ),
                now=now,
            )
        saved = (
            (
                await connection.execute(
                    quiz.update()
                    .where(*scope)
                    .values(
                        answers=body.answers,
                        completed_at=now,
                    )
                    .returning(quiz)
                )
            )
            .mappings()
            .one()
        )
    return _quiz_view(saved)
