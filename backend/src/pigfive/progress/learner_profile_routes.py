"""Learner-owned views and corrections for the existing level-assessment aggregate."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.assessment_domain import (
    READING_ASSESSMENT_DIMENSIONS,
    reading_recommendation_constraint,
    reading_recommendation_dimensions,
)
from pigfive.progress.learner_level_repository import (
    LearnerLevelRepository,
    LearnerLevelRepositoryError,
)

learner_profile_router = APIRouter(prefix="/v1/profile", tags=["learner-profile"])
_level_repository = LearnerLevelRepository()

LegacyProfileStatus = Literal["insufficient_evidence", "ready"]
LearnerAssessmentStatus = Literal[
    "not_started",
    "queued",
    "running",
    "awaiting_review",
    "needs_more_evidence",
    "completed",
    "failed",
    "cancelled",
    "superseded",
]
CorrectionKind = Literal[
    "projection_disputed",
    "dimension_disputed",
    "evidence_disputed",
    "source_invalid",
]
AssessmentDimensionName = Literal[
    "reading_comprehension",
    "vocabulary",
    "grammar",
    "written_expression",
]


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceWatermarkView(BaseModel):
    evidence_kind: str
    sequence: int = Field(ge=0)
    observed_through: datetime | None = None


class NextEvidenceConstraintView(BaseModel):
    target_dimensions: list[str] = Field(default_factory=list)
    allowed_difficulty_tiers: list[str] = Field(default_factory=list)
    allowed_question_types: list[str] = Field(default_factory=list)
    independence_requirement: str | None = None
    minimum_delay_hours: int = Field(default=0, ge=0)
    require_unseen_material: bool = True
    reason_codes: list[str] = Field(default_factory=list)


class DimensionChangeView(BaseModel):
    dimension: str
    before: str | None
    after: str


class ChangeSummaryView(BaseModel):
    overall_before: str | None
    overall_after: str
    dimension_changes: list[DimensionChangeView] = Field(default_factory=list)


class CurrentLevelView(BaseModel):
    # These six fields are the original response contract and remain unchanged.
    status: LegacyProfileStatus
    overall_level: str | None
    dimensions: dict[str, str]
    confidence_band: str
    evidence_count: int
    reason_codes: list[str] = Field(default_factory=list)

    assessment_id: str | None = None
    latest_assessment_id: str | None = None
    assessment_status: LearnerAssessmentStatus = "not_started"
    assessment_policy_version: str | None = None
    record_version: int | None = None
    latest_record_version: int | None = None
    updated_at: datetime | None = None
    evidence_snapshot_hash: str | None = None
    evidence_watermark: list[EvidenceWatermarkView] = Field(default_factory=list)
    evidence_replayable: bool = False
    evidence_ref_count: int = 0
    missing_dimensions: list[str] = Field(default_factory=list)
    next_evidence_constraint: NextEvidenceConstraintView | None = None
    reason_summary: list[str] = Field(default_factory=list)
    change_summary: ChangeSummaryView | None = None


class LevelAssessmentHistoryItemView(BaseModel):
    assessment_id: str
    assessment_status: LearnerAssessmentStatus
    outcome_code: str | None
    overall_level: str | None
    dimensions: dict[str, str]
    confidence_band: str | None
    evidence_count: int
    evidence_ref_count: int
    evidence_snapshot_hash: str | None
    evidence_watermark: list[EvidenceWatermarkView] = Field(default_factory=list)
    evidence_replayable: bool
    assessment_policy_version: str
    record_version: int
    missing_dimensions: list[str] = Field(default_factory=list)
    next_evidence_constraint: NextEvidenceConstraintView | None = None
    reason_summary: list[str] = Field(default_factory=list)
    change_summary: ChangeSummaryView | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class LevelAssessmentHistoryPageView(BaseModel):
    items: list[LevelAssessmentHistoryItemView]
    page: int
    page_size: int
    total_items: int
    total_pages: int


class AssessmentEvidenceRefView(BaseModel):
    evidence_type: str
    reference_id: str
    observed_at: datetime
    source_version: str
    contract_level: str
    availability: str
    content_version: str | None = None
    scorer_version: str | None = None
    difficulty_tier: str | None = None
    independence: str
    seen_before: bool | None = None


class AssessmentEvidenceView(BaseModel):
    assessment_id: str
    assessment_status: LearnerAssessmentStatus
    assessment_policy_version: str
    record_version: int
    evidence_snapshot_hash: str | None
    evidence_watermark: list[EvidenceWatermarkView] = Field(default_factory=list)
    evidence_replayable: bool
    evidence_refs: list[AssessmentEvidenceRefView] = Field(default_factory=list)


class ProfileCorrectionRequest(_StrictRequest):
    assessment_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    dimension: AssessmentDimensionName | None = None
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=180)
    correction_kind: CorrectionKind
    rationale: str = Field(min_length=1, max_length=1000)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def target_matches_kind(self) -> ProfileCorrectionRequest:
        if self.correction_kind == "dimension_disputed" and self.dimension is None:
            raise ValueError("correction_dimension_required")
        if (
            self.correction_kind in {"evidence_disputed", "source_invalid"}
            and not self.evidence_ref
        ):
            raise ValueError("correction_evidence_ref_required")
        return self


class ProfileCorrectionView(BaseModel):
    correction_id: str
    assessment_id: str
    queued_assessment_id: str
    status: Literal["recorded"] = "recorded"
    created_at: datetime


@learner_profile_router.get("/current-level", response_model=CurrentLevelView)
async def get_current_level(request: Request) -> CurrentLevelView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        projection = await _level_repository.current_projection(
            connection, learner_id=identity.learner_id
        )
        latest = await _latest_assessment(connection, identity.learner_id)

    if projection is None:
        return CurrentLevelView(
            status="insufficient_evidence",
            overall_level=None,
            dimensions={},
            confidence_band="low",
            evidence_count=0,
            assessment_id=(str(latest["assessment_id"]) if latest is not None else None),
            assessment_status=_learner_status(latest),
            latest_assessment_id=(str(latest["assessment_id"]) if latest is not None else None),
            assessment_policy_version=(
                str(latest["assessment_policy_version"]) if latest is not None else None
            ),
            record_version=(int(latest["record_version"]) if latest is not None else None),
            latest_record_version=(int(latest["record_version"]) if latest is not None else None),
            updated_at=(latest["updated_at"] if latest is not None else None),
            evidence_snapshot_hash=(
                _optional_string(latest["evidence_snapshot_hash"]) if latest is not None else None
            ),
            evidence_watermark=(
                _watermark_views(latest["evidence_watermark"]) if latest is not None else []
            ),
            evidence_replayable=(_evidence_replayable(latest) if latest is not None else False),
            evidence_ref_count=(
                len(_json_list(latest["evidence_refs"])) if latest is not None else 0
            ),
            missing_dimensions=(
                reading_recommendation_dimensions(latest["missing_dimensions"])
                if latest is not None
                else []
            ),
            next_evidence_constraint=(
                _constraint_view(latest["next_evidence_constraint"]) if latest is not None else None
            ),
            reason_summary=(
                _reason_summary(_string_list(latest["reason_codes"])) if latest is not None else []
            ),
        )

    metadata = projection
    latest_status = _learner_status(latest or projection)
    evidence_need = (
        latest if latest is not None and latest_status == "needs_more_evidence" else projection
    )
    return CurrentLevelView(
        status="ready",
        overall_level=_optional_string(projection["overall_level"]),
        dimensions=_reading_level_dimensions(projection["dimensions"]),
        confidence_band=str(projection["confidence_band"]),
        evidence_count=int(projection["evidence_count"]),
        reason_codes=_string_list(projection["reason_codes"]),
        assessment_id=str(projection["assessment_id"]),
        latest_assessment_id=(
            str(latest["assessment_id"]) if latest is not None else str(projection["assessment_id"])
        ),
        assessment_status=latest_status,
        assessment_policy_version=str(metadata["assessment_policy_version"]),
        record_version=int(metadata["record_version"]),
        latest_record_version=(
            int(latest["record_version"]) if latest is not None else int(metadata["record_version"])
        ),
        updated_at=metadata["updated_at"],
        evidence_snapshot_hash=_optional_string(metadata["evidence_snapshot_hash"]),
        evidence_watermark=_watermark_views(metadata["evidence_watermark"]),
        evidence_replayable=_evidence_replayable(metadata),
        evidence_ref_count=len(_json_list(metadata["evidence_refs"])),
        missing_dimensions=reading_recommendation_dimensions(evidence_need["missing_dimensions"]),
        next_evidence_constraint=_constraint_view(evidence_need["next_evidence_constraint"]),
        reason_summary=_reason_summary(_string_list(metadata["reason_codes"])),
        change_summary=_change_summary(metadata["change_set"]),
    )


@learner_profile_router.get("/current-level/history", response_model=LevelAssessmentHistoryPageView)
async def get_current_level_history(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> LevelAssessmentHistoryPageView:
    identity: LearnerIdentity = request.state.learner_identity
    assessment = tables.learner_level_assessments
    async with get_engine().connect() as connection:
        total_items = int(
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(assessment)
                .where(
                    assessment.c.learner_id == identity.learner_id,
                    assessment.c.runtime_kind != "shadow",
                )
            )
            or 0
        )
        rows = (
            (
                await connection.execute(
                    sa.select(assessment)
                    .where(
                        assessment.c.learner_id == identity.learner_id,
                        assessment.c.runtime_kind != "shadow",
                    )
                    .order_by(assessment.c.trigger_sequence.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .mappings()
            .all()
        )
    return LevelAssessmentHistoryPageView(
        items=[_history_item(row) for row in rows],
        page=page,
        page_size=page_size,
        total_items=total_items,
        total_pages=math.ceil(total_items / page_size) if total_items else 0,
    )


@learner_profile_router.get(
    "/current-level/{assessment_id}/evidence", response_model=AssessmentEvidenceView
)
async def get_level_assessment_evidence(
    assessment_id: str, request: Request
) -> AssessmentEvidenceView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().connect() as connection:
        row = await _owned_assessment(connection, identity.learner_id, assessment_id)
    return AssessmentEvidenceView(
        assessment_id=assessment_id,
        assessment_status=_learner_status(row),
        assessment_policy_version=str(row["assessment_policy_version"]),
        record_version=int(row["record_version"]),
        evidence_snapshot_hash=_optional_string(row["evidence_snapshot_hash"]),
        evidence_watermark=_watermark_views(row["evidence_watermark"]),
        evidence_replayable=_evidence_replayable(row),
        evidence_refs=[
            view
            for item in _json_list(row["evidence_refs"])
            if (view := _evidence_ref_view(item)) is not None
        ],
    )


@learner_profile_router.post(
    "/current-level/corrections",
    response_model=ProfileCorrectionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_profile_correction(
    body: ProfileCorrectionRequest, request: Request
) -> ProfileCorrectionView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        assessment = await _owned_assessment(
            connection,
            identity.learner_id,
            body.assessment_id,
            lock=True,
        )
        if int(assessment["record_version"]) != body.expected_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="assessment_expected_version_conflict",
            )
        if body.evidence_ref is not None and body.evidence_ref not in {
            str(item.get("entity_id"))
            for item in _json_list(assessment["evidence_refs"])
            if isinstance(item, dict) and item.get("entity_id") is not None
        }:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment_evidence_ref_not_found",
            )

        correction_id = f"profile_correction_{uuid4().hex}"
        try:
            correction = await _level_repository.record_profile_correction(
                connection,
                correction_id=correction_id,
                assessment_id=body.assessment_id,
                learner_id=identity.learner_id,
                dimension=body.dimension,
                evidence_ref=body.evidence_ref,
                correction_kind=body.correction_kind,
                rationale=body.rationale,
                idempotency_key=body.idempotency_key,
                now=now,
            )
            queued = await _level_repository.enqueue(
                connection,
                assessment_id=f"level_assessment_{uuid4().hex}",
                learner_id=identity.learner_id,
                trigger_workflow_run_id=str(correction["correction_id"]),
                trigger_kind="profile_correction",
                trigger_key=f"profile_correction:{correction['correction_id']}",
                now=now,
            )
        except LearnerLevelRepositoryError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return ProfileCorrectionView(
        correction_id=str(correction["correction_id"]),
        assessment_id=str(correction["assessment_id"]),
        queued_assessment_id=str(queued["assessment_id"]),
        created_at=correction["created_at"],
    )


async def _latest_assessment(connection: AsyncConnection, learner_id: str) -> RowMapping | None:
    return (
        (
            await connection.execute(
                sa.select(tables.learner_level_assessments)
                .where(
                    tables.learner_level_assessments.c.learner_id == learner_id,
                    tables.learner_level_assessments.c.runtime_kind != "shadow",
                )
                .order_by(tables.learner_level_assessments.c.trigger_sequence.desc())
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )


async def _owned_assessment(
    connection: AsyncConnection,
    learner_id: str,
    assessment_id: str,
    *,
    lock: bool = False,
) -> RowMapping:
    statement = sa.select(tables.learner_level_assessments).where(
        tables.learner_level_assessments.c.assessment_id == assessment_id,
        tables.learner_level_assessments.c.learner_id == learner_id,
        tables.learner_level_assessments.c.runtime_kind != "shadow",
    )
    if lock:
        statement = statement.with_for_update()
    row = (await connection.execute(statement)).mappings().one_or_none()
    if row is None:
        # Deliberately does not distinguish absent resources from another learner's resource.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="resource_not_found")
    return row


def _learner_status(row: RowMapping | dict[str, Any] | None) -> LearnerAssessmentStatus:
    if row is None:
        return "not_started"
    run_status = str(row["status"])
    if run_status == "retry_scheduled":
        return "running"
    if run_status == "completed" and row["outcome_code"] == "needs_more_evidence":
        return "needs_more_evidence"
    if run_status in {
        "queued",
        "running",
        "awaiting_review",
        "completed",
        "failed",
        "cancelled",
        "superseded",
    }:
        return run_status  # type: ignore[return-value]
    return "failed"


def _history_item(row: RowMapping) -> LevelAssessmentHistoryItemView:
    return LevelAssessmentHistoryItemView(
        assessment_id=str(row["assessment_id"]),
        assessment_status=_learner_status(row),
        outcome_code=_optional_string(row["outcome_code"]),
        overall_level=_optional_string(row["overall_level"]),
        dimensions=_reading_level_dimensions(row["dimensions"]),
        confidence_band=_optional_string(row["confidence_band"]),
        evidence_count=int(row["evidence_count"]),
        evidence_ref_count=len(_json_list(row["evidence_refs"])),
        evidence_snapshot_hash=_optional_string(row["evidence_snapshot_hash"]),
        evidence_watermark=_watermark_views(row["evidence_watermark"]),
        evidence_replayable=_evidence_replayable(row),
        assessment_policy_version=str(row["assessment_policy_version"]),
        record_version=int(row["record_version"]),
        missing_dimensions=reading_recommendation_dimensions(row["missing_dimensions"]),
        next_evidence_constraint=_constraint_view(row["next_evidence_constraint"]),
        reason_summary=_reason_summary(_string_list(row["reason_codes"])),
        change_summary=_change_summary(row["change_set"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def _evidence_ref_view(value: object) -> AssessmentEvidenceRefView | None:
    if not isinstance(value, dict):
        return None
    required = ("evidence_kind", "entity_id", "observed_at", "source_version")
    if any(value.get(key) is None for key in required):
        return None
    try:
        return AssessmentEvidenceRefView(
            evidence_type=str(value["evidence_kind"]),
            reference_id=str(value["entity_id"]),
            observed_at=value["observed_at"],
            source_version=str(value["source_version"]),
            contract_level=str(value.get("contract_level", "legacy_text_parser_v1")),
            availability=str(value.get("availability", "unavailable")),
            content_version=_optional_string(value.get("content_version")),
            scorer_version=_optional_string(value.get("scorer_version")),
            difficulty_tier=_optional_string(value.get("difficulty_tier")),
            independence=str(value.get("independence", "not_applicable")),
            seen_before=(
                bool(value["seen_before"]) if value.get("seen_before") is not None else None
            ),
        )
    except (TypeError, ValueError):
        return None


def _watermark_views(value: object) -> list[EvidenceWatermarkView]:
    if not isinstance(value, dict) or value.get("legacy_unversioned_evidence") is True:
        return []
    nested = value.get("watermarks")
    source: list[Any] = nested if isinstance(nested, list) else list(value.values())
    views: list[EvidenceWatermarkView] = []
    for item in source:
        if not isinstance(item, dict) or item.get("evidence_kind") is None:
            continue
        try:
            views.append(
                EvidenceWatermarkView(
                    evidence_kind=str(item["evidence_kind"]),
                    sequence=int(item["sequence"]),
                    observed_through=item.get("observed_through"),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return views


def _evidence_replayable(row: RowMapping | dict[str, Any]) -> bool:
    watermark = row["evidence_watermark"]
    return bool(
        row["evidence_snapshot_hash"]
        and isinstance(watermark, dict)
        and watermark.get("legacy_unversioned_evidence") is not True
        and _watermark_views(watermark)
    )


def _constraint_view(value: object) -> NextEvidenceConstraintView | None:
    constraint = reading_recommendation_constraint(value)
    if constraint is None:
        return None
    return NextEvidenceConstraintView(
        target_dimensions=constraint["target_dimensions"],
        allowed_difficulty_tiers=_string_list(constraint.get("allowed_difficulty_tiers")),
        allowed_question_types=_string_list(constraint.get("allowed_question_types")),
        independence_requirement=_optional_string(constraint.get("independence_requirement")),
        minimum_delay_hours=int(constraint.get("minimum_delay_hours", 0)),
        require_unseen_material=bool(constraint.get("require_unseen_material", True)),
        reason_codes=_string_list(constraint.get("reason_codes")),
    )


def _change_summary(value: object) -> ChangeSummaryView | None:
    if not isinstance(value, dict) or value.get("overall_after") is None:
        return None
    changes = []
    for item in _json_list(value.get("dimension_changes")):
        if not isinstance(item, dict) or item.get("after") is None:
            continue
        dimension = item.get("dimension")
        if not isinstance(dimension, str) or dimension not in READING_ASSESSMENT_DIMENSIONS:
            continue
        changes.append(
            DimensionChangeView(
                dimension=dimension,
                before=_optional_string(item.get("before")),
                after=str(item["after"]),
            )
        )
    return ChangeSummaryView(
        overall_before=_optional_string(value.get("overall_before")),
        overall_after=str(value["overall_after"]),
        dimension_changes=changes,
    )


_REASON_SUMMARIES = {
    "no_new_evidence": "暂时没有新的可评分证据。",
    "insufficient_evidence_coverage": "当前证据覆盖不足。需要继续观察。",
    "reading_evidence_missing": "还缺少可评分的阅读证据。",
    "vocabulary_not_directly_measured": "词汇维度尚未直接测量。",
    "writing_not_rubric_scored": "书面表达未评估。",
    "more_evidence_required": "需要在新材料中补充证据。",
    "user_correction_pending": "你的纠正已记录。正在复核。",
    "projection_updated": "画像已根据新证据更新。",
    "projection_unchanged": "新证据未改变当前画像。",
}


def _reason_summary(reason_codes: list[str]) -> list[str]:
    return [
        summary for code in reason_codes if (summary := _REASON_SUMMARIES.get(code)) is not None
    ]


def _json_list(value: object) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _string_list(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _reading_level_dimensions(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        key: str(level)
        for key, level in value.items()
        if isinstance(key, str) and key in READING_ASSESSMENT_DIMENSIONS
    }


def _optional_string(value: object) -> str | None:
    return None if value is None else str(value)
