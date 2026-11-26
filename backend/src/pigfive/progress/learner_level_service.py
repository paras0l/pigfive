"""Queue and evaluate the learner's current adaptation level."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import sqlalchemy as sa
from langgraph.types import Command
from pydantic import BaseModel
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.agents.level_assessor import (
    LevelAssessmentOutput,
    LevelEvidenceSummary,
)
from pigfive.agent.evaluation.level_assessment import (
    LevelAssessmentGateThresholds,
    LevelAssessmentReleaseReport,
    LevelAssessmentVersionSet,
    verify_level_assessment_release_report,
)
from pigfive.agent.tools import ToolActorType, ToolContext
from pigfive.agent.tools.level_assessment_tools import (
    GovernedMeasurementToolInvoker,
    estimate_adaptation,
    inspect_consistency,
    plan_evidence_constraint,
)
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.agent.tools.tool_usage import SqlAlchemyToolUsagePort
from pigfive.agent.workflows import open_postgres_checkpointer, stable_thread_id
from pigfive.agent.workflows.level_assessment_graph import (
    LevelAssessmentGraphState,
    build_level_assessment_graph,
)
from pigfive.materials.personalized_reading_content import (
    is_personalized_content,
    parent_material_id,
)
from pigfive.materials.personalized_reading_content import (
    reading_question as personalized_reading_question,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.assessment_domain import (
    AdaptationLevel,
    AssessmentCandidate,
    AssessmentDimension,
    AssessmentEvidenceWindow,
    AssessmentNode,
    AssessmentOutcomeCode,
    AssessmentReasonCode,
    AssessmentRunStatus,
    CollectEvidenceWindowInput,
    CollectEvidenceWindowResult,
    CommitLevelProjectionData,
    CommitLevelProjectionInput,
    CommitLevelProjectionResult,
    ConfidenceBand,
    ConsistencyDisposition,
    EstimateAdaptationInput,
    InspectConsistencyInput,
    LevelDimensions,
    MeasurementToolName,
    MeasurementToolStatus,
    NextEvidenceConstraint,
    PlanEvidenceConstraintInput,
    ProjectionChangeSet,
    ProjectionDimensionChange,
    ProjectionSnapshot,
    ReviewDecision,
    reading_recommendation_constraint,
    reading_recommendation_dimensions,
)
from pigfive.progress.learner_level_repository import (
    AssessmentLeaseLostError,
    LearnerLevelRepository,
)
from pigfive.progress.learning_evidence_service import build_assessment_evidence_window
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.repository import _profile_from_json
from pigfive.settings import PROJECT_ROOT, RESOURCE_ROOT, Settings, get_settings

_content_catalog = LocalContentCatalog()
_level_repository = LearnerLevelRepository()
_READING_CHOICE = re.compile(r"^选择 ([^。\n]+)。", re.UNICODE)
LEVEL_ASSESSMENT_LEASE = timedelta(seconds=30)
LEVEL_ASSESSMENT_WORKER_ID = f"{socket.gethostname()}:{__name__}"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LevelAssessmentRuntimeDecision:
    requested_mode: str
    runtime_kind: str
    primary_write_enabled: bool
    reason: str
    report_hash: str | None = None


def resolve_level_assessment_runtime(
    settings: Settings | None = None,
) -> LevelAssessmentRuntimeDecision:
    """Resolve the configured executor; primary write fails closed to explicit mode."""

    configured = settings or get_settings()
    requested = configured.level_assessment_execution_mode
    if requested == "explicit_state_machine":
        return LevelAssessmentRuntimeDecision(
            requested_mode=requested,
            runtime_kind="explicit_state_machine",
            primary_write_enabled=True,
            reason="explicit_safe_mode_configured",
        )
    if requested == "shadow":
        return LevelAssessmentRuntimeDecision(
            requested_mode=requested,
            runtime_kind="shadow",
            primary_write_enabled=False,
            reason="shadow_never_primary_writes",
        )

    fallback = LevelAssessmentRuntimeDecision(
        requested_mode=requested,
        runtime_kind="explicit_state_machine",
        primary_write_enabled=True,
        reason="primary_write_gate_failed",
    )
    report_path = configured.level_assessment_release_report_path
    expected_hash = configured.level_assessment_release_report_hash
    if not report_path or not expected_hash:
        return fallback
    path = Path(report_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    try:
        report = LevelAssessmentReleaseReport.model_validate_json(path.read_text(encoding="utf-8"))
        verify_level_assessment_release_report(report)
        manifest = json.loads(
            (RESOURCE_ROOT / "assessment" / "manifest.json").read_text(
                encoding="utf-8"
            )
        )
        certified_versions = LevelAssessmentVersionSet.model_validate(
            manifest["certified_versions"]
        )
        certified_thresholds = LevelAssessmentGateThresholds.model_validate(manifest["thresholds"])
    except (OSError, KeyError, TypeError, ValueError):
        return fallback
    configured_versions = LevelAssessmentVersionSet(
        agent_version=configured.level_assessment_agent_version,
        graph_version=configured.level_assessment_graph_version,
        tool_version=configured.level_assessment_tool_version,
        policy_version=configured.level_assessment_policy_version,
    )
    authorized = (
        report.report_hash == expected_hash
        and report.requested_mode == "primary_write"
        and report.versions == configured_versions
        and report.versions == report.certified_versions == certified_versions
        and report.thresholds == certified_thresholds
        and report.metrics.case_pass_rate >= certified_thresholds.minimum_case_pass_rate
        and report.metrics.single_node_pass_rate >= certified_thresholds.minimum_layer_pass_rate
        and report.metrics.trajectory_pass_rate >= certified_thresholds.minimum_layer_pass_rate
        and report.metrics.final_result_pass_rate >= certified_thresholds.minimum_layer_pass_rate
        and report.metrics.counterexample_pass_rate >= certified_thresholds.minimum_layer_pass_rate
        and report.metrics.replay_pass_rate >= certified_thresholds.minimum_replay_pass_rate
        and report.metrics.security_pass_rate >= certified_thresholds.minimum_security_pass_rate
        and report.metrics.distinct_trajectory_count
        >= certified_thresholds.minimum_distinct_trajectory_count
        and report.gate_passed
        and report.execution_allowed
        and report.primary_write_allowed
        and not report.failures
    )
    if not authorized:
        return fallback
    return LevelAssessmentRuntimeDecision(
        requested_mode=requested,
        runtime_kind="langgraph",
        primary_write_enabled=True,
        reason="certified_primary_write",
        report_hash=report.report_hash,
    )


async def enqueue_level_assessment(
    connection: AsyncConnection,
    *,
    learner_id: str | None,
    workflow_run_id: str,
    trigger_kind: str,
    trigger_key: str,
    now: datetime,
) -> None:
    if learner_id is None:
        return
    runtime = resolve_level_assessment_runtime()
    await _level_repository.enqueue(
        connection,
        assessment_id=f"level_assessment_{uuid4().hex}",
        learner_id=learner_id,
        trigger_workflow_run_id=workflow_run_id,
        trigger_kind=trigger_kind,
        trigger_key=trigger_key,
        now=now,
        runtime_kind=runtime.runtime_kind,
        graph_version=get_settings().level_assessment_graph_version,
    )


async def reclaim_interrupted_level_assessments() -> int:
    async with get_engine().begin() as connection:
        return await _level_repository.reclaim_expired(connection, now=datetime.now(UTC))


async def prepare_level_assessment_runtime(
    decision: LevelAssessmentRuntimeDecision,
) -> int:
    """Apply the safe, reversible queue part of a runtime rollback before Worker polling."""

    if decision.runtime_kind != "explicit_state_machine":
        return 0
    async with get_engine().begin() as connection:
        return await _level_repository.reroute_unstarted_to_explicit(
            connection, now=datetime.now(UTC)
        )


async def process_next_level_assessment(
    *,
    worker_id: str = LEVEL_ASSESSMENT_WORKER_ID,
    failure_hook: Callable[[str], None] | None = None,
    runtime_kinds: tuple[str, ...] = ("explicit_state_machine", "shadow", "langgraph"),
) -> bool:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        row = await _level_repository.claim_next(
            connection,
            worker_id=worker_id,
            now=now,
            lease_duration=LEVEL_ASSESSMENT_LEASE,
            runtime_kinds=runtime_kinds,
        )
        if row is None:
            return False
    try:
        claimed = dict(row)
        if claimed["runtime_kind"] == "explicit_state_machine":
            await _run_claimed_explicit_assessment(claimed, worker_id=worker_id)
        else:
            await _run_claimed_level_assessment(
                claimed, worker_id=worker_id, failure_hook=failure_hook
            )
    except Exception as exc:
        retry_now = datetime.now(UTC)
        try:
            async with get_engine().begin() as connection:
                current_version = await connection.scalar(
                    sa.select(tables.learner_level_assessments.c.record_version).where(
                        tables.learner_level_assessments.c.assessment_id == row["assessment_id"],
                        tables.learner_level_assessments.c.claimed_by == worker_id,
                    )
                )
                if current_version is not None:
                    await _level_repository.schedule_retry(
                        connection,
                        assessment_id=str(row["assessment_id"]),
                        worker_id=worker_id,
                        expected_version=int(current_version),
                        error_code=f"{type(exc).__name__}:checkpoint_or_runtime_failure"[:128],
                        next_attempt_at=retry_now
                        + timedelta(seconds=min(60, 2 ** int(row["attempt_count"]))),
                        now=retry_now,
                    )
        except AssessmentLeaseLostError:
            pass
    return True


async def _run_claimed_explicit_assessment(row: dict[str, Any], *, worker_id: str) -> None:
    """Conservative checkpoint-free executor used for configured mode and fail-closed fallback."""

    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        window = await _collect_frozen_window(connection, row)
        estimate = estimate_adaptation(
            EstimateAdaptationInput(
                evidence_snapshot_hash=window.snapshot_hash,
                evidence_summary=window.summary,
                assessment_policy_version=str(row["assessment_policy_version"]),
            )
        )
        candidate = estimate.data
        if candidate is None:
            raise RuntimeError("explicit_assessment_candidate_missing")
        previous = await _current_projection(connection, str(row["learner_id"]))
        consistency = inspect_consistency(
            InspectConsistencyInput(
                candidate=candidate,
                previous_projection=previous,
                evidence_refs=window.evidence_refs,
            )
        )
        report = consistency.data
        can_project = (
            not window.has_user_correction
            and not window.conflicts
            and report is not None
            and report.disposition is ConsistencyDisposition.PASS
        )
        constraint = None
        if not can_project:
            planned = plan_evidence_constraint(
                PlanEvidenceConstraintInput(
                    missing_dimensions=(
                        report.affected_dimensions
                        if report is not None and report.affected_dimensions
                        else window.coverage.missing_dimensions
                    ),
                    conflicts=window.conflicts,
                    current_training_stage="wrap_up",
                    allowed_difficulty_tiers=(
                        AdaptationLevel.FOUNDATION,
                        AdaptationLevel.DEVELOPING,
                    ),
                    allowed_question_types=(
                        "main_idea",
                        "detail_comprehension",
                        "vocabulary_in_context",
                        "grammar_cloze",
                    ),
                )
            )
            constraint = planned.data
        outcome = (
            AssessmentOutcomeCode.PROJECTION_UPDATED
            if can_project
            else AssessmentOutcomeCode.NEEDS_MORE_EVIDENCE
        )
        reasons = list(
            dict.fromkeys(
                [
                    *(reason.value for reason in estimate.reason_codes),
                    *(reason.value for reason in consistency.reason_codes),
                    *(
                        [AssessmentReasonCode.USER_CORRECTION_PENDING.value]
                        if window.has_user_correction
                        else []
                    ),
                    *([AssessmentReasonCode.EVIDENCE_CONFLICT.value] if window.conflicts else []),
                ]
            )
        )
        await _level_repository.complete(
            connection,
            assessment_id=str(row["assessment_id"]),
            worker_id=worker_id,
            expected_version=int(row["record_version"]),
            idempotency_key=(
                f"explicit:{row['assessment_id']}:{window.snapshot_hash}:{outcome.value}"
            )[:180],
            outcome_code=outcome,
            overall_level=candidate.overall_level.value if can_project else None,
            dimensions=candidate.dimensions.model_dump(mode="json") if can_project else {},
            confidence_band=candidate.confidence_band.value if can_project else None,
            evidence_count=candidate.evidence_count,
            reason_codes=reasons,
            missing_dimensions=[item.value for item in candidate.missing_dimensions],
            change_set=(
                _projection_change_set(previous, candidate).model_dump(mode="json")
                if can_project
                else None
            ),
            next_evidence_constraint=(
                constraint.model_dump(mode="json") if constraint is not None else None
            ),
            now=now,
            current_node="explicit_complete",
            evidence_summary=window.summary.model_dump(mode="json"),
            evidence_refs=[item.model_dump(mode="json") for item in window.evidence_refs],
            evidence_watermark={
                item.evidence_kind.value: item.model_dump(mode="json") for item in window.watermarks
            },
            evidence_snapshot_hash=window.snapshot_hash,
            decision_trace=[
                {
                    "executor": "explicit_state_machine",
                    "steps": ["collect_evidence", "estimate", "validate", "complete"],
                    "outcome": outcome.value,
                }
            ],
        )


async def _collect_frozen_window(
    connection: AsyncConnection, row: dict[str, Any]
) -> AssessmentEvidenceWindow:
    snapshots = (
        await connection.scalars(
            sa.select(tables.reading_evidence_snapshots.c.payload)
            .where(tables.reading_evidence_snapshots.c.learner_id == row["learner_id"])
            .order_by(tables.reading_evidence_snapshots.c.created_at)
        )
    ).all()
    has_correction = bool(
        await connection.scalar(
            sa.select(sa.func.count())
            .select_from(tables.learner_profile_corrections)
            .where(tables.learner_profile_corrections.c.learner_id == row["learner_id"])
        )
    )
    return build_assessment_evidence_window(
        assessment_id=str(row["assessment_id"]),
        reading_snapshots=list(snapshots),
        has_user_correction=has_correction,
    )


async def _run_claimed_level_assessment(
    row: dict[str, Any],
    *,
    worker_id: str,
    failure_hook: Callable[[str], None] | None,
) -> None:
    database_url = get_settings().database_url.get_secret_value()
    config = {"configurable": {"thread_id": str(row["graph_thread_id"])}}
    expected_thread = stable_thread_id("level-assessment", str(row["assessment_id"]))
    if row["graph_thread_id"] != expected_thread:
        raise RuntimeError("level_assessment_thread_id_mismatch")
    async with open_postgres_checkpointer(database_url) as saver:
        bootstrap_graph = build_level_assessment_graph(
            tool_invoker=_UnreachableMeasurementInvoker(), checkpointer=saver
        )
        checkpoint = await bootstrap_graph.aget_state(config)
        checkpoint_window = (
            AssessmentEvidenceWindow.model_validate(checkpoint.values["evidence_window"])
            if checkpoint.values.get("evidence_window") is not None
            else None
        )
        invoker = _ApplicationMeasurementInvoker(
            row=row,
            worker_id=worker_id,
            frozen_window=checkpoint_window,
            failure_hook=failure_hook,
        )
        graph = build_level_assessment_graph(tool_invoker=invoker, checkpointer=saver)
        if checkpoint.values and checkpoint.next:
            review = (
                await _pending_review_decision(str(row["assessment_id"]))
                if checkpoint.interrupts
                else None
            )
            graph_input: Any = (
                Command(
                    resume=review.model_copy(
                        update={
                            "expected_record_version": int(
                                checkpoint.values["expected_record_version"]
                            )
                        }
                    ).model_dump(mode="json")
                )
                if review is not None
                else None
            )
        else:
            graph_input = await _initial_graph_state(row)
        _call_failure_hook(failure_hook, "before_checkpoint")
        result = cast(LevelAssessmentGraphState, await graph.ainvoke(graph_input, config))
        _call_failure_hook(failure_hook, "after_checkpoint")
    await _project_graph_result(row, result, worker_id=worker_id)


class _UnreachableMeasurementInvoker:
    async def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("bootstrap_graph_must_not_execute")


class _ApplicationMeasurementInvoker:
    def __init__(
        self,
        *,
        row: dict[str, Any],
        worker_id: str,
        frozen_window: AssessmentEvidenceWindow | None,
        failure_hook: Callable[[str], None] | None,
    ) -> None:
        self._row = row
        self._worker_id = worker_id
        self._frozen_window = frozen_window
        self._failure_hook = failure_hook

    async def __call__(
        self,
        tool_name: MeasurementToolName,
        request: BaseModel,
        invocation_key: str,
    ) -> Any:
        _call_failure_hook(self._failure_hook, f"before_tool:{tool_name.value}")
        async with get_engine().begin() as connection:
            handlers = {
                MeasurementToolName.COLLECT_EVIDENCE_WINDOW: self._collect_handler(connection),
                MeasurementToolName.ESTIMATE_ADAPTATION: lambda payload, _context: (
                    estimate_adaptation(EstimateAdaptationInput.model_validate(payload))
                ),
                MeasurementToolName.INSPECT_CONSISTENCY: lambda payload, _context: (
                    inspect_consistency(InspectConsistencyInput.model_validate(payload))
                ),
                MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT: lambda payload, _context: (
                    plan_evidence_constraint(PlanEvidenceConstraintInput.model_validate(payload))
                ),
                MeasurementToolName.COMMIT_LEVEL_PROJECTION: self._commit_handler(connection),
            }
            governed = GovernedMeasurementToolInvoker(
                handlers=handlers,
                context_factory=lambda name, key: self._context(name, key),
                usage_port=SqlAlchemyToolUsagePort(connection),
                audit_port=SqlAlchemyToolAuditPort(connection),
                policy_port=SqlAlchemyToolPolicyPort(connection),
            )
            result = await governed(tool_name, request, invocation_key)
        _call_failure_hook(self._failure_hook, f"after_tool:{tool_name.value}")
        if tool_name is MeasurementToolName.COMMIT_LEVEL_PROJECTION:
            _call_failure_hook(self._failure_hook, "after_commit")
        return result

    def _context(self, tool_name: MeasurementToolName, invocation_key: str) -> ToolContext:
        permissions = {
            MeasurementToolName.COLLECT_EVIDENCE_WINDOW: "measurement:read",
            MeasurementToolName.ESTIMATE_ADAPTATION: "measurement:decide",
            MeasurementToolName.INSPECT_CONSISTENCY: "measurement:decide",
            MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT: "measurement:decide",
            MeasurementToolName.COMMIT_LEVEL_PROJECTION: "measurement:commit",
        }
        return ToolContext(
            trace_id=f"level-trace-{hashlib.sha256(str(self._row['assessment_id']).encode()).hexdigest()[:24]}",
            workflow_run_id=str(self._row["assessment_id"]),
            learner_id=str(self._row["learner_id"]),
            actor_type=ToolActorType.ORCHESTRATOR,
            permission_scopes=frozenset({permissions[tool_name]}),
            run_stage="level_assessment",
            expected_run_version=int(self._row["record_version"]),
            idempotency_key=(
                invocation_key if tool_name is MeasurementToolName.COMMIT_LEVEL_PROJECTION else None
            ),
            invocation_key=invocation_key,
            deadline_at=datetime.now(UTC) + timedelta(seconds=20),
        )

    def _collect_handler(self, connection: AsyncConnection) -> Any:
        async def handler(payload: BaseModel, _context: ToolContext) -> CollectEvidenceWindowResult:
            request = CollectEvidenceWindowInput.model_validate(payload)
            if request.assessment_id != self._row["assessment_id"]:
                return CollectEvidenceWindowResult(
                    status=MeasurementToolStatus.REJECTED,
                    reason_codes=(AssessmentReasonCode.TOOL_INPUT_INVALID,),
                )
            if self._frozen_window is None:
                snapshots = (
                    await connection.scalars(
                        sa.select(tables.reading_evidence_snapshots.c.payload)
                        .where(
                            tables.reading_evidence_snapshots.c.learner_id
                            == self._row["learner_id"]
                        )
                        .order_by(tables.reading_evidence_snapshots.c.created_at)
                    )
                ).all()
                has_correction = bool(
                    await connection.scalar(
                        sa.select(sa.func.count())
                        .select_from(tables.learner_profile_corrections)
                        .where(
                            tables.learner_profile_corrections.c.learner_id
                            == self._row["learner_id"]
                        )
                    )
                )
                self._frozen_window = build_assessment_evidence_window(
                    assessment_id=str(self._row["assessment_id"]),
                    reading_snapshots=list(snapshots),
                    has_user_correction=has_correction,
                )
            return CollectEvidenceWindowResult(
                status=MeasurementToolStatus.SUCCEEDED,
                data=self._frozen_window,
                evidence_refs=self._frozen_window.evidence_refs,
            )

        return handler

    def _commit_handler(self, connection: AsyncConnection) -> Any:
        async def handler(payload: BaseModel, context: ToolContext) -> CommitLevelProjectionResult:
            request = CommitLevelProjectionInput.model_validate(payload)
            if (
                self._frozen_window is None
                or request.evidence_snapshot_hash != self._frozen_window.snapshot_hash
            ):
                return CommitLevelProjectionResult(
                    status=MeasurementToolStatus.REJECTED,
                    reason_codes=(AssessmentReasonCode.TOOL_INPUT_INVALID,),
                )
            previous = await _current_projection(connection, str(self._row["learner_id"]))
            change_set = _projection_change_set(previous, request.candidate)
            decision_trace = await _decision_trace(connection, str(self._row["assessment_id"]))
            _call_failure_hook(self._failure_hook, "before_commit")
            completed = await _level_repository.complete(
                connection,
                assessment_id=request.assessment_id,
                worker_id=self._worker_id,
                expected_version=int(context.expected_run_version or 0),
                idempotency_key=request.idempotency_key,
                outcome_code=AssessmentOutcomeCode.PROJECTION_UPDATED,
                overall_level=request.candidate.overall_level.value,
                dimensions=request.candidate.dimensions.model_dump(mode="json"),
                confidence_band=request.candidate.confidence_band.value,
                evidence_count=request.candidate.evidence_count,
                reason_codes=[item.value for item in request.candidate.reason_codes],
                missing_dimensions=[item.value for item in request.candidate.missing_dimensions],
                change_set=change_set.model_dump(mode="json"),
                next_evidence_constraint=None,
                now=datetime.now(UTC),
                evidence_summary=self._frozen_window.summary.model_dump(mode="json"),
                evidence_refs=[
                    item.model_dump(mode="json") for item in self._frozen_window.evidence_refs
                ],
                evidence_watermark={
                    item.evidence_kind.value: item.model_dump(mode="json")
                    for item in self._frozen_window.watermarks
                },
                evidence_snapshot_hash=self._frozen_window.snapshot_hash,
                decision_trace=decision_trace,
                projection_write_enabled=self._row["runtime_kind"] != "shadow",
            )
            projection = ProjectionSnapshot(
                assessment_id=request.assessment_id,
                trigger_sequence=request.trigger_sequence,
                evidence_snapshot_hash=request.evidence_snapshot_hash,
                assessment_policy_version=request.candidate.assessment_policy_version,
                overall_level=request.candidate.overall_level,
                dimensions=request.candidate.dimensions,
                confidence_band=request.candidate.confidence_band,
                record_version=int(completed["record_version"]),
            )
            return CommitLevelProjectionResult(
                status=MeasurementToolStatus.SUCCEEDED,
                data=CommitLevelProjectionData(
                    outcome_code=AssessmentOutcomeCode.PROJECTION_UPDATED,
                    projection=projection,
                    change_set=change_set,
                    audit_event_id=f"commit-audit:{context.invocation_key}"[:128],
                ),
                reason_codes=request.candidate.reason_codes,
                evidence_refs=self._frozen_window.evidence_refs,
            )

        return handler


async def _initial_graph_state(row: dict[str, Any]) -> LevelAssessmentGraphState:
    async with get_engine().connect() as connection:
        previous = await _current_projection(connection, str(row["learner_id"]))
    learner_ref = hashlib.sha256(str(row["learner_id"]).encode()).hexdigest()[:24]
    return {
        "schema_version": "1.0.0",
        "assessment_id": str(row["assessment_id"]),
        "learner_ref": f"learner-ref:{learner_ref}",
        "trigger_refs": [str(row["trigger_key"])],
        "graph_version": str(row["graph_version"]),
        "assessment_policy_version": str(row["assessment_policy_version"]),
        "evidence_snapshot_hash": None,
        "evidence_summary": None,
        "allowed_actions": [],
        "tool_history": [],
        "candidate_assessment": None,
        "consistency_report": None,
        "next_evidence_constraint": None,
        "review_decision_ref": None,
        "step_count": 0,
        "workflow_status": AssessmentRunStatus.RUNNING.value,
        "current_node": AssessmentNode.OBSERVE_TRIGGER.value,
        "outcome_code": None,
        "previous_evidence_snapshot_hash": (
            previous.evidence_snapshot_hash if previous is not None else None
        ),
        "previous_projection": (previous.model_dump(mode="json") if previous is not None else None),
        "expected_record_version": int(row["record_version"]),
        "trigger_sequence": int(row["trigger_sequence"]),
        "current_training_stage": "wrap_up",
        "allowed_difficulty_tiers": [
            AdaptationLevel.FOUNDATION.value,
            AdaptationLevel.DEVELOPING.value,
        ],
        "allowed_question_types": [
            "main_idea",
            "detail_comprehension",
            "vocabulary_in_context",
            "grammar_cloze",
        ],
        "review_decision": None,
        "decision_reason_codes": [],
        "terminal_reason_codes": [],
        "commit_result": None,
    }


async def _pending_review_decision(assessment_id: str) -> ReviewDecision | None:
    async with get_engine().connect() as connection:
        row = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessment_reviews)
                    .where(tables.learner_level_assessment_reviews.c.assessment_id == assessment_id)
                    .order_by(tables.learner_level_assessment_reviews.c.decided_at.desc())
                    .limit(1)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return ReviewDecision.model_validate(
        {
            "review_id": row["review_id"],
            "assessment_id": row["assessment_id"],
            "expected_record_version": row["expected_record_version"],
            "reviewer_ref": row["reviewer_ref"],
            "decision": row["decision"],
            "reason_code": row["reason_code"],
            "rationale": row["rationale"],
            "decided_at": row["decided_at"],
            "idempotency_key": row["idempotency_key"],
        }
    )


async def _project_graph_result(
    claimed: dict[str, Any],
    state: LevelAssessmentGraphState,
    *,
    worker_id: str,
) -> None:
    # The commit Tool owns projection_updated.  Its transaction has already
    # completed the business row before the following checkpoint is written.
    if state.get("commit_result") is not None:
        return
    now = datetime.now(UTC)
    assessment_id = str(claimed["assessment_id"])
    async with get_engine().begin() as connection:
        row = (
            (
                await connection.execute(
                    sa.select(tables.learner_level_assessments).where(
                        tables.learner_level_assessments.c.assessment_id == assessment_id
                    )
                )
            )
            .mappings()
            .one()
        )
        if row["claimed_by"] != worker_id or row["status"] != AssessmentRunStatus.RUNNING.value:
            return
        version = int(row["record_version"])
        workflow_status = AssessmentRunStatus(state["workflow_status"])
        window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
        current_node = str(state["current_node"])
        evidence_summary = window.summary.model_dump(mode="json")
        evidence_refs = [item.model_dump(mode="json") for item in window.evidence_refs]
        evidence_watermark = {
            item.evidence_kind.value: item.model_dump(mode="json") for item in window.watermarks
        }
        decision_trace = list(state.get("tool_history", []))
        if workflow_status is AssessmentRunStatus.AWAITING_REVIEW:
            persisted = await _level_repository.persist_runtime_state(
                connection,
                assessment_id=assessment_id,
                worker_id=worker_id,
                expected_version=version,
                current_node=current_node,
                evidence_summary=evidence_summary,
                evidence_refs=evidence_refs,
                evidence_watermark=evidence_watermark,
                evidence_snapshot_hash=window.snapshot_hash,
                decision_trace=decision_trace,
                now=now,
            )
            await _level_repository.await_review(
                connection,
                assessment_id=assessment_id,
                worker_id=worker_id,
                expected_version=int(persisted["record_version"]),
                current_node=AssessmentNode.REVIEW_INTERRUPT.value,
                now=now,
            )
            return
        if workflow_status is AssessmentRunStatus.RETRY_SCHEDULED:
            await _level_repository.schedule_retry(
                connection,
                assessment_id=assessment_id,
                worker_id=worker_id,
                expected_version=version,
                error_code=_first_terminal_reason(state, "measurement_tool_retryable_failure"),
                next_attempt_at=now + timedelta(seconds=min(60, 2 ** int(row["attempt_count"]))),
                now=now,
            )
            return
        if workflow_status is AssessmentRunStatus.FAILED:
            await _level_repository.fail(
                connection,
                assessment_id=assessment_id,
                worker_id=worker_id,
                expected_version=version,
                error_code=_first_terminal_reason(state, "measurement_terminal_failure"),
                current_node=str(state["current_node"]),
                now=now,
            )
            return
        if workflow_status is not AssessmentRunStatus.COMPLETED:
            raise RuntimeError(f"level_assessment_graph_status_unhandled:{workflow_status.value}")
        outcome = AssessmentOutcomeCode(str(state["outcome_code"]))
        constraint = (
            NextEvidenceConstraint.model_validate(state["next_evidence_constraint"])
            if state.get("next_evidence_constraint") is not None
            else None
        )
        await _level_repository.complete(
            connection,
            assessment_id=assessment_id,
            worker_id=worker_id,
            expected_version=version,
            idempotency_key=f"commit:{assessment_id}:{window.snapshot_hash}:{outcome.value}"[:128],
            outcome_code=outcome,
            overall_level=None,
            dimensions={},
            confidence_band=None,
            evidence_count=window.summary.reading_responses,
            reason_codes=list(
                dict.fromkeys(
                    [
                        *state.get("decision_reason_codes", []),
                        *state.get("terminal_reason_codes", []),
                    ]
                )
            ),
            missing_dimensions=[item.value for item in window.coverage.missing_dimensions],
            change_set=None,
            next_evidence_constraint=(
                constraint.model_dump(mode="json") if constraint is not None else None
            ),
            now=now,
            current_node=current_node,
            evidence_summary=evidence_summary,
            evidence_refs=evidence_refs,
            evidence_watermark=evidence_watermark,
            evidence_snapshot_hash=window.snapshot_hash,
            decision_trace=decision_trace,
        )


async def _current_projection(
    connection: AsyncConnection, learner_id: str
) -> ProjectionSnapshot | None:
    row = await _level_repository.current_projection(connection, learner_id=learner_id)
    if (
        row is None
        or row.get("evidence_snapshot_hash") is None
        or not row.get("dimensions")
        or row.get("overall_level") is None
        or row.get("confidence_band") is None
    ):
        return None
    return ProjectionSnapshot(
        assessment_id=str(row["assessment_id"]),
        trigger_sequence=int(row["trigger_sequence"]),
        evidence_snapshot_hash=str(row["evidence_snapshot_hash"]),
        assessment_policy_version=str(row["assessment_policy_version"]),
        overall_level=AdaptationLevel(str(row["overall_level"])),
        dimensions=LevelDimensions.model_validate(row["dimensions"]),
        confidence_band=ConfidenceBand(str(row["confidence_band"])),
        record_version=int(row["record_version"]),
    )


def _projection_change_set(
    previous: ProjectionSnapshot | None, candidate: AssessmentCandidate
) -> ProjectionChangeSet:
    changes = []
    for dimension in AssessmentDimension:
        before = getattr(previous.dimensions, dimension.value) if previous is not None else None
        after = getattr(candidate.dimensions, dimension.value)
        if before != after:
            changes.append(
                ProjectionDimensionChange(dimension=dimension, before=before, after=after)
            )
    return ProjectionChangeSet(
        overall_before=previous.overall_level if previous is not None else None,
        overall_after=candidate.overall_level,
        dimension_changes=tuple(changes),
    )


async def _decision_trace(connection: AsyncConnection, assessment_id: str) -> list[dict[str, Any]]:
    rows = (
        (
            await connection.execute(
                sa.select(
                    tables.tool_usage_ledger.c.invocation_key,
                    tables.tool_usage_ledger.c.tool_name,
                    tables.tool_usage_ledger.c.created_at,
                )
                .where(tables.tool_usage_ledger.c.workflow_run_id == assessment_id)
                .order_by(tables.tool_usage_ledger.c.created_at)
            )
        )
        .mappings()
        .all()
    )
    return [
        {
            "invocation_key": str(row["invocation_key"]),
            "tool_name": str(row["tool_name"]),
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]


def _first_terminal_reason(state: LevelAssessmentGraphState, fallback: str) -> str:
    reasons = state.get("terminal_reason_codes", [])
    return str(reasons[0]) if reasons else fallback


def _call_failure_hook(hook: Callable[[str], None] | None, point: str) -> None:
    if hook is not None:
        hook(point)


async def collect_level_evidence(
    connection: AsyncConnection, learner_id: str
) -> LevelEvidenceSummary:
    owned_tasks = (
        sa.select(tables.learning_tasks.c.task_id)
        .join(
            tables.workflow_runs,
            tables.workflow_runs.c.workflow_run_id == tables.learning_tasks.c.workflow_run_id,
        )
        .where(tables.workflow_runs.c.learner_id == learner_id)
    )
    task_rows = (
        (
            await connection.execute(
                sa.select(
                    tables.learning_tasks.c.task_id,
                    tables.learning_tasks.c.task_type,
                    tables.learning_tasks.c.state,
                    tables.learning_tasks.c.highest_hint_level,
                    tables.learning_tasks.c.learner_snapshot_id,
                ).where(tables.learning_tasks.c.task_id.in_(owned_tasks))
            )
        )
        .mappings()
        .all()
    )
    task_ids = [str(row["task_id"]) for row in task_rows]
    completed_rows = [row for row in task_rows if str(row["state"]) == "completed"]
    independent = sum(int(row["highest_hint_level"]) == 0 for row in completed_rows)
    hinted = sum(int(row["highest_hint_level"]) > 0 for row in completed_rows)
    expression_attempts = sum(str(row["task_type"]) == "micro_expression" for row in completed_rows)

    async def count(table: sa.Table, condition: Any) -> int:
        if not task_ids:
            return 0
        value = await connection.scalar(
            sa.select(sa.func.count()).select_from(table).where(condition)
        )
        return int(value or 0)

    revision_count = await count(
        tables.revision_events, tables.revision_events.c.task_id.in_(task_ids)
    )
    annotation_count = await count(
        tables.task_annotations, tables.task_annotations.c.task_id.in_(task_ids)
    )
    grammar_rows = (
        (
            await connection.execute(
                sa.select(
                    tables.learner_grammar_states.c.construction_id,
                    tables.learner_grammar_states.c.modality,
                    tables.learner_grammar_states.c.status,
                    tables.learner_grammar_states.c.evidence_count,
                ).where(tables.learner_grammar_states.c.learner_id == learner_id)
            )
        )
        .mappings()
        .all()
    )
    ratings = (
        (
            await connection.execute(
                sa.select(tables.difficulty_feedback_events.c.rating)
                .join(
                    tables.workflow_runs,
                    tables.workflow_runs.c.workflow_run_id
                    == tables.difficulty_feedback_events.c.workflow_run_id,
                )
                .where(
                    tables.workflow_runs.c.learner_id == learner_id,
                    tables.difficulty_feedback_events.c.rating.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    material_sentiments = (
        (
            await connection.execute(
                sa.select(tables.material_feedback_events.c.sentiment).where(
                    tables.material_feedback_events.c.learner_id == learner_id
                )
            )
        )
        .scalars()
        .all()
    )
    reading = await _collect_reading_response_evidence(
        connection,
        learner_id=learner_id,
        task_rows=task_rows,
    )
    grammar_evidence_kinds = (
        (
            await connection.execute(
                sa.select(tables.grammar_learning_evidence.c.evidence_kind).where(
                    tables.grammar_learning_evidence.c.learner_id == learner_id
                )
            )
        )
        .scalars()
        .all()
    )
    return LevelEvidenceSummary(
        completed_tasks=len(completed_rows),
        independent_tasks=independent,
        hinted_tasks=hinted,
        revision_count=revision_count,
        annotation_count=annotation_count,
        grammar_attempts=sum(int(row["evidence_count"]) for row in grammar_rows),
        grammar_resolved=len(
            {
                str(row["construction_id"])
                for row in grammar_rows
                if str(row["modality"]) == "receptive"
                and str(row["status"]) in {"awaiting_delayed_validation", "delayed_stable"}
            }
        ),
        grammar_constructs=len(
            {
                str(row["construction_id"])
                for row in grammar_rows
                if str(row["modality"]) == "receptive"
                and str(row["status"]) in {"awaiting_delayed_validation", "delayed_stable"}
            }
        ),
        grammar_stable_constructs=len(
            {
                str(row["construction_id"])
                for row in grammar_rows
                if str(row["modality"]) == "receptive" and str(row["status"]) == "delayed_stable"
            }
        ),
        grammar_productive_constructs=len(
            {
                str(row["construction_id"])
                for row in grammar_rows
                if str(row["modality"]) == "productive"
                and str(row["status"]) in {"awaiting_delayed_validation", "delayed_stable"}
            }
        ),
        expression_attempts=expression_attempts,
        difficulty_too_easy=sum(rating == "too_easy" for rating in ratings),
        difficulty_matched=sum(rating == "matched" for rating in ratings),
        difficulty_too_hard=sum(rating == "too_hard" for rating in ratings),
        material_helpful=sum(value == "good" for value in material_sentiments),
        material_unhelpful=sum(value == "bad" for value in material_sentiments),
        **reading,
        grammar_independent_correct=sum(
            value in {"independent_recognition", "independent_production", "delayed_transfer"}
            for value in grammar_evidence_kinds
        ),
        grammar_supported_correct=sum(
            value in {"supported_recognition", "supported_production"}
            for value in grammar_evidence_kinds
        ),
        grammar_incorrect=sum(value == "attempt_failed" for value in grammar_evidence_kinds),
        grammar_delayed_transfer=sum(
            value == "delayed_transfer" for value in grammar_evidence_kinds
        ),
    )


async def _collect_reading_response_evidence(
    connection: AsyncConnection,
    *,
    learner_id: str,
    task_rows: Sequence[RowMapping],
) -> dict[str, int]:
    reading_rows = [
        row
        for row in task_rows
        if str(row["task_type"]) in {"calibration_reading", "matched_reading"}
    ]
    counts = {
        "reading_responses": 0,
        "reading_correct": 0,
        "reading_foundation_responses": 0,
        "reading_standard_responses": 0,
        "reading_advanced_responses": 0,
        "reading_foundation_correct": 0,
        "reading_standard_correct": 0,
        "reading_advanced_correct": 0,
        "vocabulary_responses": 0,
        "vocabulary_correct": 0,
        "grammar_question_responses": 0,
        "grammar_question_correct": 0,
    }
    if not reading_rows:
        return counts

    reading_task_ids = [str(row["task_id"]) for row in reading_rows]
    attempts = (
        (
            await connection.execute(
                sa.select(
                    tables.attempt_versions.c.task_id,
                    tables.attempt_versions.c.text,
                    tables.attempt_versions.c.version,
                )
                .where(tables.attempt_versions.c.task_id.in_(reading_task_ids))
                .order_by(tables.attempt_versions.c.task_id, tables.attempt_versions.c.version)
            )
        )
        .mappings()
        .all()
    )
    first_attempt = {str(row["task_id"]): str(row["text"]) for row in reversed(attempts)}
    assignments = (
        (
            await connection.execute(
                sa.select(
                    tables.task_material_assignments.c.task_id,
                    tables.task_material_assignments.c.content_version_id,
                ).where(tables.task_material_assignments.c.task_id.in_(reading_task_ids))
            )
        )
        .mappings()
        .all()
    )
    content_by_task = {str(row["task_id"]): str(row["content_version_id"]) for row in assignments}
    snapshot_ids = {str(row["learner_snapshot_id"]) for row in reading_rows}
    snapshots = (
        (
            await connection.execute(
                sa.select(tables.learner_profile_snapshots).where(
                    tables.learner_profile_snapshots.c.learner_snapshot_id.in_(snapshot_ids)
                )
            )
        )
        .mappings()
        .all()
    )
    profile_by_id = {
        str(row["learner_snapshot_id"]): _profile_from_json(dict(row["snapshot"]))
        for row in snapshots
    }
    personalized_ids = {
        parent_material_id(content_id)
        for content_id in content_by_task.values()
        if is_personalized_content(content_id)
    }
    personalized_rows: Sequence[RowMapping] = ()
    if personalized_ids:
        personalized_rows = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        tables.personalized_training_materials.c.learner_id == learner_id,
                        tables.personalized_training_materials.c.material_id.in_(personalized_ids),
                    )
                )
            )
            .mappings()
            .all()
        )
    personalized_by_id = {str(row["material_id"]): row for row in personalized_rows}

    for task_row in reading_rows:
        task_id = str(task_row["task_id"])
        match = _READING_CHOICE.match(first_attempt.get(task_id, ""))
        content_id = content_by_task.get(task_id)
        profile = profile_by_id.get(str(task_row["learner_snapshot_id"]))
        if match is None or content_id is None or profile is None:
            continue
        try:
            if is_personalized_content(content_id):
                material = personalized_by_id.get(parent_material_id(content_id))
                if material is None:
                    continue
                question = personalized_reading_question(material)
            else:
                question = _content_catalog.reading_question_for(content_id, task_id, profile)
        except (DomainError, KeyError, TypeError, ValueError):
            continue
        correct_answer = str(question.get("correct_answer", "")).strip()
        if not correct_answer:
            continue
        selected = match.group(1).strip()
        correct = selected == correct_answer
        tier = str(question.get("difficulty_tier", "standard"))
        if tier not in {"foundation", "standard", "advanced"}:
            tier = "standard"
        question_type = str(question.get("question_type", "main_idea"))
        counts["reading_responses"] += 1
        counts[f"reading_{tier}_responses"] += 1
        counts["reading_correct"] += int(correct)
        counts[f"reading_{tier}_correct"] += int(correct)
        if question_type == "vocabulary_in_context":
            counts["vocabulary_responses"] += 1
            counts["vocabulary_correct"] += int(correct)
        if question_type == "grammar_cloze":
            counts["grammar_question_responses"] += 1
            counts["grammar_question_correct"] += int(correct)
    return counts


async def latest_level_assessment(
    connection: AsyncConnection, learner_id: str
) -> LevelAssessmentOutput | None:
    row = (
        (
            await connection.execute(
                sa.select(tables.learner_level_assessments)
                .where(
                    tables.learner_level_assessments.c.learner_id == learner_id,
                    tables.learner_level_assessments.c.status == "completed",
                    tables.learner_level_assessments.c.projection_applied.is_(True),
                )
                .limit(1)
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return LevelAssessmentOutput.model_validate(
        {
            "overall_level": row["overall_level"],
            "dimensions": row["dimensions"],
            "confidence_band": row["confidence_band"],
            "evidence_count": row["evidence_count"],
            "reason_codes": row["reason_codes"],
        }
    )


async def recent_material_feedback_context(
    connection: AsyncConnection, learner_id: str
) -> dict[str, Any]:
    recent = (
        sa.select(tables.material_feedback_events.c.sentiment)
        .where(tables.material_feedback_events.c.learner_id == learner_id)
        .order_by(tables.material_feedback_events.c.created_at.desc())
        .limit(20)
        .subquery()
    )
    rows = (await connection.execute(sa.select(recent.c.sentiment))).scalars().all()
    helpful = sum(value == "good" for value in rows)
    unhelpful = sum(value == "bad" for value in rows)
    return {
        "helpful": helpful,
        "unhelpful": unhelpful,
        "instruction": (
            "即时反馈只表示材料是否有帮助, 不代表能力高低。"
            "没帮助反馈较多时优先改善目标相关性、语境自然度和可理解性, 不得据此降低能力档位。"
        ),
    }


def generation_level_context(output: LevelAssessmentOutput | None) -> dict[str, Any]:
    if output is None:
        return {
            "overall_level": "developing",
            "dimensions": {},
            "confidence_band": "low",
            "instruction": "证据不足, 使用保守负荷并避免突然增加多个挑战维度。",
        }
    return {
        "overall_level": output.overall_level,
        "dimensions": output.dimensions.model_dump(exclude={"written_expression"}),
        "confidence_band": output.confidence_band,
        "instruction": (
            "以当前适配水平控制词汇、句法、篇章关系和任务支架; 低置信度时只调整一个挑战维度。"
        ),
    }


async def generation_level_context_for_learner(
    connection: AsyncConnection, learner_id: str
) -> dict[str, Any]:
    """Project current level plus the newest evidence constraint into the existing generator."""

    current = await latest_level_assessment(connection, learner_id)
    context = generation_level_context(current)
    latest = (
        (
            await connection.execute(
                sa.select(
                    tables.learner_level_assessments.c.assessment_id,
                    tables.learner_level_assessments.c.assessment_policy_version,
                    tables.learner_level_assessments.c.missing_dimensions,
                    tables.learner_level_assessments.c.next_evidence_constraint,
                )
                .where(
                    tables.learner_level_assessments.c.learner_id == learner_id,
                    tables.learner_level_assessments.c.status == "completed",
                    tables.learner_level_assessments.c.runtime_kind != "shadow",
                )
                .order_by(tables.learner_level_assessments.c.trigger_sequence.desc())
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )
    if latest is not None:
        context.update(
            assessment_id=str(latest["assessment_id"]),
            policy_version=str(latest["assessment_policy_version"]),
            missing_dimensions=reading_recommendation_dimensions(latest["missing_dimensions"]),
            next_evidence_constraint=reading_recommendation_constraint(
                latest["next_evidence_constraint"]
            ),
        )
    return context


def postgresql_insert(table: sa.Table):  # type: ignore[no-untyped-def]
    from sqlalchemy.dialects.postgresql import insert

    return insert(table)
