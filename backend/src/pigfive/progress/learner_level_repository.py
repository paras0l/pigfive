"""PostgreSQL repository for the learner-level assessment business aggregate.

The business row owns queue, lease, review, retry, and projection state.  A
LangGraph checkpoint may resume execution, but it never decides these states.
Every mutating method expects a caller-managed short transaction.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence import tables
from pigfive.progress.assessment_domain import (
    ANCHORED_HEURISTIC_POLICY_VERSION,
    LEVEL_ASSESSMENT_GRAPH_VERSION,
    AssessmentOutcomeCode,
    AssessmentRunStatus,
    ReviewDecision,
    require_valid_status_transition,
)

LEVEL_ASSESSMENT_RESUME_TOPIC = "learner_level_assessment.resume.v1"


class LearnerLevelRepositoryError(RuntimeError):
    """Base error with a stable machine-readable message."""


class AssessmentNotFoundError(LearnerLevelRepositoryError):
    pass


class AssessmentExpectedVersionError(LearnerLevelRepositoryError):
    pass


class AssessmentLeaseLostError(LearnerLevelRepositoryError):
    pass


class AssessmentTransitionError(LearnerLevelRepositoryError):
    pass


def _row_dict(row: RowMapping) -> dict[str, Any]:
    return dict(row)


def _watermark_sequences(value: object) -> dict[str, int]:
    """Normalize the T0 watermark tuple or a kind-keyed persisted projection."""

    if isinstance(value, dict):
        if value.get("legacy_unversioned_evidence") is True:
            return {}
        nested = value.get("watermarks")
        if isinstance(nested, list):
            return _watermark_sequences(nested)
        normalized: dict[str, int] = {}
        for key, item in value.items():
            if isinstance(item, int) and not isinstance(item, bool):
                normalized[str(key)] = item
            elif isinstance(item, dict) and isinstance(item.get("sequence"), int):
                normalized[str(key)] = int(item["sequence"])
        return normalized
    if isinstance(value, list):
        normalized = {}
        for item in value:
            if not isinstance(item, dict):
                continue
            kind = item.get("evidence_kind")
            sequence = item.get("sequence")
            if isinstance(kind, str) and isinstance(sequence, int):
                normalized[kind] = sequence
        return normalized
    return {}


def _watermark_dominates(candidate: object, current: object) -> bool:
    current_sequences = _watermark_sequences(current)
    if not current_sequences:
        return True
    candidate_sequences = _watermark_sequences(candidate)
    return all(
        candidate_sequences.get(kind, -1) >= sequence
        for kind, sequence in current_sequences.items()
    )


class LearnerLevelRepository:
    async def enqueue(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        learner_id: str,
        trigger_workflow_run_id: str,
        trigger_kind: str,
        trigger_key: str,
        now: datetime,
        runtime_kind: str = "langgraph",
        graph_version: str = LEVEL_ASSESSMENT_GRAPH_VERSION,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        """Create one idempotent trigger in the existing assessment aggregate."""

        graph_thread_id = f"level-assessment:{assessment_id}"
        inserted = (
            pg_insert(tables.learner_level_assessments)
            .values(
                assessment_id=assessment_id,
                learner_id=learner_id,
                trigger_workflow_run_id=trigger_workflow_run_id,
                trigger_kind=trigger_kind,
                trigger_key=trigger_key,
                status=AssessmentRunStatus.QUEUED.value,
                runtime_kind=runtime_kind,
                graph_thread_id=graph_thread_id,
                graph_version=graph_version,
                current_node="observe_trigger",
                claimed_by=None,
                lease_expires_at=None,
                next_attempt_at=now,
                max_attempts=max_attempts,
                evidence_summary={},
                evidence_refs=[],
                evidence_watermark={},
                evidence_snapshot_hash=None,
                assessment_policy_version=ANCHORED_HEURISTIC_POLICY_VERSION,
                decision_trace=[],
                outcome_code=None,
                overall_level=None,
                dimensions={},
                confidence_band=None,
                evidence_count=0,
                reason_codes=[],
                missing_dimensions=[],
                change_set=None,
                next_evidence_constraint=None,
                projection_applied=False,
                commit_idempotency_key=None,
                record_version=1,
                attempt_count=0,
                error_code=None,
                created_at=now,
                updated_at=now,
                completed_at=None,
            )
            .on_conflict_do_nothing(index_elements=["trigger_key"])
            .returning(tables.learner_level_assessments)
        )
        row = (await connection.execute(inserted)).mappings().one_or_none()
        if row is None:
            row = (
                (
                    await connection.execute(
                        sa.select(tables.learner_level_assessments).where(
                            tables.learner_level_assessments.c.trigger_key == trigger_key
                        )
                    )
                )
                .mappings()
                .one()
            )
            if (
                str(row["learner_id"]) != learner_id
                or str(row["trigger_kind"]) != trigger_kind
                or str(row["trigger_workflow_run_id"]) != trigger_workflow_run_id
            ):
                raise LearnerLevelRepositoryError("assessment_trigger_idempotency_conflict")
        return _row_dict(row)

    async def claim_next(
        self,
        connection: AsyncConnection,
        *,
        worker_id: str,
        now: datetime,
        lease_duration: timedelta,
        runtime_kinds: tuple[str, ...] = (
            "explicit_state_machine",
            "shadow",
            "langgraph",
        ),
    ) -> dict[str, Any] | None:
        """Claim one run with SKIP LOCKED plus a learner-scoped advisory lock."""

        assessment = tables.learner_level_assessments
        review = tables.learner_level_assessment_reviews
        eligible_status = sa.or_(
            assessment.c.status == AssessmentRunStatus.QUEUED.value,
            sa.and_(
                assessment.c.status == AssessmentRunStatus.RETRY_SCHEDULED.value,
                assessment.c.next_attempt_at <= now,
            ),
            sa.and_(
                assessment.c.status == AssessmentRunStatus.AWAITING_REVIEW.value,
                sa.exists(
                    sa.select(sa.literal(1)).where(
                        review.c.assessment_id == assessment.c.assessment_id,
                        review.c.resumed_at.is_(None),
                    )
                ),
            ),
        )
        newer = assessment.alias("newer_assessment")
        newer_unstarted = sa.exists(
            sa.select(sa.literal(1)).where(
                newer.c.learner_id == assessment.c.learner_id,
                newer.c.trigger_sequence > assessment.c.trigger_sequence,
                sa.or_(
                    newer.c.status == AssessmentRunStatus.QUEUED.value,
                    newer.c.status == AssessmentRunStatus.RETRY_SCHEDULED.value,
                ),
            )
        )
        other_active = assessment.alias("other_active")
        no_other_active = ~sa.exists(
            sa.select(sa.literal(1)).where(
                other_active.c.learner_id == assessment.c.learner_id,
                other_active.c.assessment_id != assessment.c.assessment_id,
                other_active.c.status.in_(
                    [
                        AssessmentRunStatus.RUNNING.value,
                        AssessmentRunStatus.AWAITING_REVIEW.value,
                    ]
                ),
            )
        )
        row = (
            (
                await connection.execute(
                    sa.select(assessment)
                    .where(
                        eligible_status,
                        assessment.c.runtime_kind.in_(runtime_kinds),
                        assessment.c.attempt_count < assessment.c.max_attempts,
                        no_other_active,
                        sa.or_(
                            assessment.c.status == AssessmentRunStatus.AWAITING_REVIEW.value,
                            sa.not_(newer_unstarted),
                        ),
                    )
                    .order_by(assessment.c.created_at, assessment.c.trigger_sequence)
                    .with_for_update(skip_locked=True)
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None

        await connection.execute(
            sa.select(
                sa.func.pg_advisory_xact_lock(sa.func.hashtextextended(str(row["learner_id"]), 0))
            )
        )

        before = AssessmentRunStatus(str(row["status"]))
        require_valid_status_transition(before, AssessmentRunStatus.RUNNING)
        assessment_id = str(row["assessment_id"])
        if before is AssessmentRunStatus.QUEUED:
            await connection.execute(
                assessment.update()
                .where(
                    assessment.c.learner_id == row["learner_id"],
                    assessment.c.status == AssessmentRunStatus.QUEUED.value,
                    assessment.c.trigger_sequence < row["trigger_sequence"],
                )
                .values(
                    status=AssessmentRunStatus.SUPERSEDED.value,
                    error_code="superseded_by_newer_trigger",
                    record_version=assessment.c.record_version + 1,
                    updated_at=now,
                    next_attempt_at=None,
                )
            )

        claimed = (
            (
                await connection.execute(
                    assessment.update()
                    .where(
                        assessment.c.assessment_id == assessment_id,
                        assessment.c.record_version == row["record_version"],
                        assessment.c.status == before.value,
                    )
                    .values(
                        status=AssessmentRunStatus.RUNNING.value,
                        claimed_by=worker_id,
                        lease_expires_at=now + lease_duration,
                        next_attempt_at=None,
                        attempt_count=assessment.c.attempt_count + 1,
                        record_version=assessment.c.record_version + 1,
                        error_code=None,
                        updated_at=now,
                    )
                    .returning(assessment)
                )
            )
            .mappings()
            .one_or_none()
        )
        if claimed is None:
            raise AssessmentExpectedVersionError("assessment_claim_version_conflict")
        if before is AssessmentRunStatus.AWAITING_REVIEW:
            await connection.execute(
                review.update()
                .where(review.c.assessment_id == assessment_id, review.c.resumed_at.is_(None))
                .values(resumed_at=now)
            )
        return _row_dict(claimed)

    async def reroute_unstarted_to_explicit(
        self, connection: AsyncConnection, *, now: datetime
    ) -> int:
        """Rollback only never-started graph rows; checkpointed retries remain preserved."""

        result = await connection.execute(
            tables.learner_level_assessments.update()
            .where(
                tables.learner_level_assessments.c.status == AssessmentRunStatus.QUEUED.value,
                tables.learner_level_assessments.c.attempt_count == 0,
                tables.learner_level_assessments.c.runtime_kind.in_(("langgraph", "shadow")),
            )
            .values(
                runtime_kind="explicit_state_machine",
                current_node="observe_trigger",
                record_version=tables.learner_level_assessments.c.record_version + 1,
                updated_at=now,
            )
        )
        return int(result.rowcount or 0)

    async def heartbeat(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        now: datetime,
        lease_duration: timedelta,
    ) -> bool:
        result = await connection.execute(
            tables.learner_level_assessments.update()
            .where(
                tables.learner_level_assessments.c.assessment_id == assessment_id,
                tables.learner_level_assessments.c.status == AssessmentRunStatus.RUNNING.value,
                tables.learner_level_assessments.c.claimed_by == worker_id,
                tables.learner_level_assessments.c.lease_expires_at > now,
            )
            .values(lease_expires_at=now + lease_duration, updated_at=now)
        )
        return bool(result.rowcount)

    async def reclaim_expired(self, connection: AsyncConnection, *, now: datetime) -> int:
        """Recover crashed Workers without consulting checkpoint state."""

        assessment = tables.learner_level_assessments
        retryable = await connection.execute(
            assessment.update()
            .where(
                assessment.c.status == AssessmentRunStatus.RUNNING.value,
                assessment.c.lease_expires_at <= now,
                assessment.c.attempt_count < assessment.c.max_attempts,
            )
            .values(
                status=AssessmentRunStatus.RETRY_SCHEDULED.value,
                claimed_by=None,
                lease_expires_at=None,
                next_attempt_at=now,
                error_code="worker_lease_expired",
                record_version=assessment.c.record_version + 1,
                updated_at=now,
            )
        )
        failed = await connection.execute(
            assessment.update()
            .where(
                assessment.c.status == AssessmentRunStatus.RUNNING.value,
                assessment.c.lease_expires_at <= now,
                assessment.c.attempt_count >= assessment.c.max_attempts,
            )
            .values(
                status=AssessmentRunStatus.FAILED.value,
                claimed_by=None,
                lease_expires_at=None,
                next_attempt_at=None,
                error_code="assessment_attempts_exhausted",
                record_version=assessment.c.record_version + 1,
                updated_at=now,
            )
        )
        return int(retryable.rowcount or 0) + int(failed.rowcount or 0)

    async def schedule_retry(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        expected_version: int,
        error_code: str,
        next_attempt_at: datetime,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        self._require_lease(row, worker_id, now)
        terminal = int(row["attempt_count"]) >= int(row["max_attempts"])
        after = AssessmentRunStatus.FAILED if terminal else AssessmentRunStatus.RETRY_SCHEDULED
        return await self._transition_locked(
            connection,
            row=row,
            after=after,
            now=now,
            values={
                "claimed_by": None,
                "lease_expires_at": None,
                "next_attempt_at": None if terminal else next_attempt_at,
                "error_code": "assessment_attempts_exhausted" if terminal else error_code,
            },
        )

    async def fail(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        expected_version: int,
        error_code: str,
        current_node: str,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        self._require_lease(row, worker_id, now)
        return await self._transition_locked(
            connection,
            row=row,
            after=AssessmentRunStatus.FAILED,
            now=now,
            values={
                "current_node": current_node,
                "claimed_by": None,
                "lease_expires_at": None,
                "next_attempt_at": None,
                "error_code": error_code,
            },
        )

    async def persist_runtime_state(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        expected_version: int,
        current_node: str,
        evidence_summary: dict[str, Any],
        evidence_refs: list[dict[str, Any]],
        evidence_watermark: dict[str, Any],
        evidence_snapshot_hash: str,
        decision_trace: list[dict[str, Any]],
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        self._require_lease(row, worker_id, now)
        return await self._update_locked(
            connection,
            row=row,
            now=now,
            values={
                "current_node": current_node,
                "evidence_summary": evidence_summary,
                "evidence_refs": evidence_refs,
                "evidence_watermark": evidence_watermark,
                "evidence_snapshot_hash": evidence_snapshot_hash,
                "decision_trace": decision_trace,
            },
        )

    async def await_review(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        expected_version: int,
        current_node: str,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        self._require_lease(row, worker_id, now)
        return await self._transition_locked(
            connection,
            row=row,
            after=AssessmentRunStatus.AWAITING_REVIEW,
            now=now,
            values={
                "current_node": current_node,
                "claimed_by": None,
                "lease_expires_at": None,
                "next_attempt_at": None,
            },
        )

    async def record_review_decision(
        self,
        connection: AsyncConnection,
        *,
        decision: ReviewDecision,
        now: datetime,
    ) -> dict[str, Any]:
        existing = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessment_reviews).where(
                        tables.learner_level_assessment_reviews.c.idempotency_key
                        == decision.idempotency_key
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                str(existing["assessment_id"]) != decision.assessment_id
                or str(existing["reviewer_ref"]) != decision.reviewer_ref
                or str(existing["decision"]) != decision.decision.value
                or str(existing["reason_code"]) != decision.reason_code.value
                or str(existing["rationale"]) != decision.rationale
            ):
                raise LearnerLevelRepositoryError("assessment_review_idempotency_conflict")
            return _row_dict(existing)

        assessment = await self._locked(connection, decision.assessment_id)
        self._require_version(assessment, decision.expected_record_version)
        if str(assessment["status"]) != AssessmentRunStatus.AWAITING_REVIEW.value:
            raise AssessmentTransitionError("assessment_not_awaiting_review")
        message_id = uuid4()
        review_values = {
            "review_id": decision.review_id,
            "assessment_id": decision.assessment_id,
            "expected_record_version": decision.expected_record_version,
            "reviewer_ref": decision.reviewer_ref,
            "decision": decision.decision.value,
            "reason_code": decision.reason_code.value,
            "rationale": decision.rationale,
            "idempotency_key": decision.idempotency_key,
            "decided_at": decision.decided_at,
            "resume_message_id": message_id,
            "resumed_at": None,
        }
        await connection.execute(
            tables.learner_level_assessment_reviews.insert().values(**review_values)
        )
        await connection.execute(
            tables.outbox_messages.insert().values(
                message_id=message_id,
                topic=LEVEL_ASSESSMENT_RESUME_TOPIC,
                aggregate_id=decision.assessment_id,
                payload={
                    "assessment_id": decision.assessment_id,
                    "review_id": decision.review_id,
                    "graph_thread_id": str(assessment["graph_thread_id"]),
                    "idempotency_key": f"resume:{decision.assessment_id}:{decision.review_id}",
                },
                status="pending",
                attempt_count=0,
                occurred_at=now,
                available_at=now,
                processed_at=None,
            )
        )
        await self._update_locked(connection, row=assessment, now=now, values={})
        return review_values

    async def record_profile_correction(
        self,
        connection: AsyncConnection,
        *,
        correction_id: str,
        assessment_id: str,
        learner_id: str,
        dimension: str | None,
        evidence_ref: str | None,
        correction_kind: str,
        rationale: str,
        idempotency_key: str,
        now: datetime,
    ) -> dict[str, Any]:
        existing = (
            (
                await connection.execute(
                    sa.select(tables.learner_profile_corrections).where(
                        tables.learner_profile_corrections.c.idempotency_key == idempotency_key
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                str(existing["assessment_id"]) != assessment_id
                or str(existing["learner_id"]) != learner_id
                or existing["dimension"] != dimension
                or existing["evidence_ref"] != evidence_ref
                or str(existing["correction_kind"]) != correction_kind
                or str(existing["rationale"]) != rationale
            ):
                raise LearnerLevelRepositoryError("profile_correction_idempotency_conflict")
            return _row_dict(existing)
        owner = await connection.scalar(
            sa.select(tables.learner_level_assessments.c.learner_id).where(
                tables.learner_level_assessments.c.assessment_id == assessment_id
            )
        )
        if owner is None:
            raise AssessmentNotFoundError("learner_level_assessment_not_found")
        if str(owner) != learner_id:
            raise LearnerLevelRepositoryError("profile_correction_learner_mismatch")
        values = {
            "correction_id": correction_id,
            "assessment_id": assessment_id,
            "learner_id": learner_id,
            "dimension": dimension,
            "evidence_ref": evidence_ref,
            "correction_kind": correction_kind,
            "rationale": rationale,
            "idempotency_key": idempotency_key,
            "created_at": now,
        }
        await connection.execute(tables.learner_profile_corrections.insert().values(**values))
        return values

    async def cancel(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        expected_version: int,
        now: datetime,
    ) -> dict[str, Any]:
        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        return await self._transition_locked(
            connection,
            row=row,
            after=AssessmentRunStatus.CANCELLED,
            now=now,
            values={
                "claimed_by": None,
                "lease_expires_at": None,
                "next_attempt_at": None,
                "error_code": "assessment_cancelled",
            },
        )

    async def complete(
        self,
        connection: AsyncConnection,
        *,
        assessment_id: str,
        worker_id: str,
        expected_version: int,
        idempotency_key: str,
        outcome_code: AssessmentOutcomeCode,
        overall_level: str | None,
        dimensions: dict[str, str],
        confidence_band: str | None,
        evidence_count: int,
        reason_codes: list[str],
        missing_dimensions: list[str],
        change_set: dict[str, Any] | None,
        next_evidence_constraint: dict[str, Any] | None,
        now: datetime,
        current_node: str = "end",
        evidence_summary: dict[str, Any] | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
        evidence_watermark: dict[str, Any] | None = None,
        evidence_snapshot_hash: str | None = None,
        decision_trace: list[dict[str, Any]] | None = None,
        projection_write_enabled: bool = True,
    ) -> dict[str, Any]:
        existing = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessments).where(
                        tables.learner_level_assessments.c.commit_idempotency_key == idempotency_key
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                str(existing["assessment_id"]) != assessment_id
                or str(existing["outcome_code"]) != outcome_code.value
                or existing["overall_level"] != overall_level
                or dict(existing["dimensions"]) != dimensions
                or existing["confidence_band"] != confidence_band
            ):
                raise LearnerLevelRepositoryError("assessment_commit_idempotency_conflict")
            return _row_dict(existing)

        row = await self._locked(connection, assessment_id)
        self._require_version(row, expected_version)
        self._require_lease(row, worker_id, now)
        projection_applied = False
        if outcome_code is AssessmentOutcomeCode.PROJECTION_UPDATED and projection_write_enabled:
            if overall_level is None or confidence_band is None:
                raise LearnerLevelRepositoryError("assessment_projection_result_required")
            current = (
                (
                    await connection.execute(
                        sa.select(tables.learner_level_assessments)
                        .where(
                            tables.learner_level_assessments.c.learner_id == row["learner_id"],
                            tables.learner_level_assessments.c.projection_applied.is_(True),
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            candidate_watermark = (
                evidence_watermark if evidence_watermark is not None else row["evidence_watermark"]
            )
            projection_applied = current is None or (
                int(row["trigger_sequence"]) > int(current["trigger_sequence"])
                and _watermark_dominates(candidate_watermark, current["evidence_watermark"])
            )
            if projection_applied and current is not None:
                await connection.execute(
                    tables.learner_level_assessments.update()
                    .where(
                        tables.learner_level_assessments.c.assessment_id == current["assessment_id"]
                    )
                    .values(projection_applied=False)
                )

        return await self._transition_locked(
            connection,
            row=row,
            after=AssessmentRunStatus.COMPLETED,
            now=now,
            values={
                "current_node": current_node,
                "claimed_by": None,
                "lease_expires_at": None,
                "next_attempt_at": None,
                "outcome_code": outcome_code.value,
                "overall_level": overall_level,
                "dimensions": dimensions,
                "confidence_band": confidence_band,
                "evidence_count": evidence_count,
                "reason_codes": reason_codes,
                "missing_dimensions": missing_dimensions,
                "change_set": change_set,
                "next_evidence_constraint": next_evidence_constraint,
                **({"evidence_summary": evidence_summary} if evidence_summary is not None else {}),
                **({"evidence_refs": evidence_refs} if evidence_refs is not None else {}),
                **(
                    {"evidence_watermark": evidence_watermark}
                    if evidence_watermark is not None
                    else {}
                ),
                **(
                    {"evidence_snapshot_hash": evidence_snapshot_hash}
                    if evidence_snapshot_hash is not None
                    else {}
                ),
                **({"decision_trace": decision_trace} if decision_trace is not None else {}),
                "projection_applied": projection_applied,
                "commit_idempotency_key": idempotency_key,
                "completed_at": now,
                "error_code": None,
            },
        )

    async def current_projection(
        self, connection: AsyncConnection, *, learner_id: str
    ) -> dict[str, Any] | None:
        row = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessments).where(
                        tables.learner_level_assessments.c.learner_id == learner_id,
                        tables.learner_level_assessments.c.projection_applied.is_(True),
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else _row_dict(row)

    async def _locked(self, connection: AsyncConnection, assessment_id: str) -> RowMapping:
        row = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessments)
                    .where(tables.learner_level_assessments.c.assessment_id == assessment_id)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AssessmentNotFoundError("learner_level_assessment_not_found")
        return row

    def _require_version(self, row: RowMapping, expected_version: int) -> None:
        if int(row["record_version"]) != expected_version:
            raise AssessmentExpectedVersionError("assessment_expected_version_conflict")

    def _require_lease(self, row: RowMapping, worker_id: str, now: datetime) -> None:
        lease_expires_at = row["lease_expires_at"]
        if (
            str(row["status"]) != AssessmentRunStatus.RUNNING.value
            or row["claimed_by"] != worker_id
            or lease_expires_at is None
            or lease_expires_at <= now
        ):
            raise AssessmentLeaseLostError("assessment_worker_lease_lost")

    async def _transition_locked(
        self,
        connection: AsyncConnection,
        *,
        row: RowMapping,
        after: AssessmentRunStatus,
        now: datetime,
        values: dict[str, Any],
    ) -> dict[str, Any]:
        before = AssessmentRunStatus(str(row["status"]))
        try:
            require_valid_status_transition(before, after)
        except ValueError as exc:
            raise AssessmentTransitionError(str(exc)) from exc
        return await self._update_locked(
            connection,
            row=row,
            now=now,
            values={"status": after.value, **values},
        )

    async def _update_locked(
        self,
        connection: AsyncConnection,
        *,
        row: RowMapping,
        now: datetime,
        values: dict[str, Any],
    ) -> dict[str, Any]:
        updated = (
            (
                await connection.execute(
                    tables.learner_level_assessments.update()
                    .where(
                        tables.learner_level_assessments.c.assessment_id == row["assessment_id"],
                        tables.learner_level_assessments.c.record_version == row["record_version"],
                    )
                    .values(
                        **values,
                        record_version=tables.learner_level_assessments.c.record_version + 1,
                        updated_at=now,
                    )
                    .returning(tables.learner_level_assessments)
                )
            )
            .mappings()
            .one_or_none()
        )
        if updated is None:
            raise AssessmentExpectedVersionError("assessment_expected_version_conflict")
        return _row_dict(updated)


def resume_message_id(review_row: dict[str, Any]) -> UUID:
    """Typed boundary helper used by downstream Outbox assembly tests."""

    value = review_row["resume_message_id"]
    return value if isinstance(value, UUID) else UUID(str(value))
