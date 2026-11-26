"""Pure measurement decisions and code-owned Tool specifications.

I/O-bound evidence collection and projection commits are deliberately supplied by
application adapters.  The functions in this module keep scoring, consistency
inspection, and next-evidence planning deterministic and framework independent.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from pydantic import BaseModel

from pigfive.agent.agents.level_assessor import (
    LevelAssessmentAgent,
)
from pigfive.agent.agents.level_assessor import (
    LevelEvidenceSummary as LegacyLevelEvidenceSummary,
)
from pigfive.agent.tools.contracts import (
    ExpectedVersionScope,
    ToolActorType,
    ToolAuditStrategy,
    ToolContext,
    ToolKind,
    ToolResult,
    ToolRiskLevel,
    ToolSpec,
    ToolStatus,
)
from pigfive.agent.tools.executor import ToolExecutor
from pigfive.agent.tools.ports import ToolAuditPort, ToolPolicyPort, ToolUsagePort
from pigfive.agent.tools.registry import ToolRegistry
from pigfive.progress.assessment_domain import (
    MEASUREMENT_TOOL_SCHEMAS,
    READING_ASSESSMENT_DIMENSIONS,
    AdaptationLevel,
    AssessmentCandidate,
    AssessmentDimension,
    AssessmentReasonCode,
    ConfidenceBand,
    ConsistencyDisposition,
    ConsistencyReport,
    EstimateAdaptationInput,
    EstimateAdaptationResult,
    EvidenceAvailability,
    EvidenceIndependenceRequirement,
    EvidenceKind,
    InspectConsistencyInput,
    InspectConsistencyResult,
    LevelDimensions,
    MeasurementToolName,
    MeasurementToolResult,
    MeasurementToolStatus,
    NextEvidenceConstraint,
    PlanEvidenceConstraintInput,
    PlanEvidenceConstraintResult,
)


def _schema(model: type[Any]) -> dict[str, Any]:
    return cast(dict[str, Any], model.model_json_schema())


def _measurement_spec(
    name: MeasurementToolName,
    *,
    kind: ToolKind,
    permission: str,
    max_calls: int,
    expected_version_scope: ExpectedVersionScope = ExpectedVersionScope.NONE,
    requires_idempotency_key: bool = False,
) -> ToolSpec:
    input_model, output_model = MEASUREMENT_TOOL_SCHEMAS[name]
    return ToolSpec(
        name=name.value,
        version="1.0.0",
        kind=kind,
        risk_level=(ToolRiskLevel.HIGH if kind is ToolKind.COMMAND else ToolRiskLevel.MODERATE),
        allowed_actor_types=frozenset({ToolActorType.ORCHESTRATOR, ToolActorType.SYSTEM}),
        allowed_run_stages=frozenset({"level_assessment"}),
        required_permission_scopes=frozenset({permission}),
        expected_version_scope=expected_version_scope,
        requires_idempotency_key=requires_idempotency_key,
        requires_call_accounting=True,
        requires_audit=True,
        audit_strategy=ToolAuditStrategy.EXECUTOR,
        timeout_seconds=20,
        max_calls_per_run=max_calls,
        fallback_policy="deterministic_safe_terminal",
        input_schema=_schema(input_model),
        output_schema=_schema(output_model),
    )


MEASUREMENT_TOOL_SPECS = (
    _measurement_spec(
        MeasurementToolName.COLLECT_EVIDENCE_WINDOW,
        kind=ToolKind.QUERY,
        permission="measurement:read",
        max_calls=2,
    ),
    _measurement_spec(
        MeasurementToolName.ESTIMATE_ADAPTATION,
        kind=ToolKind.DECISION,
        permission="measurement:decide",
        max_calls=1,
    ),
    _measurement_spec(
        MeasurementToolName.INSPECT_CONSISTENCY,
        kind=ToolKind.DECISION,
        permission="measurement:decide",
        max_calls=2,
    ),
    _measurement_spec(
        MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT,
        kind=ToolKind.DECISION,
        permission="measurement:decide",
        max_calls=1,
    ),
    _measurement_spec(
        MeasurementToolName.COMMIT_LEVEL_PROJECTION,
        kind=ToolKind.COMMAND,
        permission="measurement:commit",
        max_calls=1,
        expected_version_scope=ExpectedVersionScope.RUN,
        requires_idempotency_key=True,
    ),
)

measurement_registry = ToolRegistry(MEASUREMENT_TOOL_SPECS)

type MeasurementHandler = Callable[
    [BaseModel, ToolContext],
    MeasurementToolResult[Any] | Awaitable[MeasurementToolResult[Any]],
]
type MeasurementContextFactory = Callable[[MeasurementToolName, str], ToolContext]


class GovernedMeasurementToolInvoker:
    """Bridge typed measurement handlers through the shared Tool Executor."""

    def __init__(
        self,
        *,
        handlers: Mapping[MeasurementToolName, MeasurementHandler],
        context_factory: MeasurementContextFactory,
        usage_port: ToolUsagePort,
        audit_port: ToolAuditPort,
        policy_port: ToolPolicyPort | None = None,
        registry: ToolRegistry = measurement_registry,
    ) -> None:
        self._handlers = handlers
        self._context_factory = context_factory
        self._usage_port = usage_port
        self._audit_port = audit_port
        self._policy_port = policy_port
        self._executor = ToolExecutor(registry)

    async def __call__(
        self,
        tool_name: MeasurementToolName,
        request: BaseModel,
        invocation_key: str,
    ) -> MeasurementToolResult[Any]:
        input_model, output_model = MEASUREMENT_TOOL_SCHEMAS[tool_name]
        parsed_request = input_model.model_validate(request)
        context = self._context_factory(tool_name, invocation_key)
        handler = self._handlers[tool_name]

        async def governed_handler(tool_context: ToolContext) -> ToolResult[dict[str, Any]]:
            domain_result = await _resolve(handler(parsed_request, tool_context))
            if domain_result.status is not MeasurementToolStatus.SUCCEEDED:
                return ToolResult(
                    status=ToolStatus(domain_result.status.value),
                    reason_codes=[reason.value for reason in domain_result.reason_codes],
                    retryable=domain_result.retryable,
                )
            return ToolResult(
                status=ToolStatus.SUCCEEDED,
                data=domain_result.model_dump(mode="json"),
            )

        result = await self._executor.execute(
            tool_name.value,
            context,
            governed_handler,
            payload=parsed_request.model_dump(mode="json"),
            usage_port=self._usage_port,
            audit_port=self._audit_port,
            policy_port=self._policy_port,
        )
        if result.status is ToolStatus.SUCCEEDED:
            parsed = cast(MeasurementToolResult[Any], output_model.model_validate(result.data))
            if (
                tool_name is MeasurementToolName.COMMIT_LEVEL_PROJECTION
                and parsed.data is not None
                and result.audit_event_id is not None
            ):
                parsed = parsed.model_copy(
                    update={
                        "data": parsed.data.model_copy(
                            update={"audit_event_id": result.audit_event_id}
                        )
                    }
                )
            return parsed
        status = MeasurementToolStatus(result.status.value)
        reasons = tuple(_executor_reason(reason) for reason in result.reason_codes)
        if AssessmentReasonCode.TOOL_RETRYABLE_FAILURE in reasons:
            status = MeasurementToolStatus.RETRYABLE_ERROR
        return cast(
            MeasurementToolResult[Any],
            output_model.model_validate(
                {
                    "status": status.value,
                    "reason_codes": [reason.value for reason in dict.fromkeys(reasons)],
                    "retryable": status is MeasurementToolStatus.RETRYABLE_ERROR,
                }
            ),
        )


def estimate_adaptation(
    request: EstimateAdaptationInput,
    *,
    estimator_factory: Callable[[], LevelAssessmentAgent] = LevelAssessmentAgent,
) -> EstimateAdaptationResult:
    """Run the existing deterministic estimator and translate it to the T0 contract."""

    legacy_summary = LegacyLevelEvidenceSummary.model_validate(
        request.evidence_summary.model_dump(mode="python")
    )
    output = estimator_factory().assess(legacy_summary)
    missing = _missing_dimensions(request)
    reasons = _candidate_reasons(request, missing)
    candidate = AssessmentCandidate(
        assessment_policy_version=request.assessment_policy_version,
        evidence_snapshot_hash=request.evidence_snapshot_hash,
        overall_level=AdaptationLevel(output.overall_level),
        dimensions=LevelDimensions.model_validate(output.dimensions.model_dump(mode="python")),
        confidence_band=ConfidenceBand(output.confidence_band),
        evidence_count=output.evidence_count,
        missing_dimensions=missing,
        reason_codes=reasons,
    )
    return EstimateAdaptationResult(
        status=MeasurementToolStatus.SUCCEEDED,
        data=candidate,
        reason_codes=reasons,
    )


def inspect_consistency(request: InspectConsistencyInput) -> InspectConsistencyResult:
    """Validate a candidate without asking a model to judge evidence or levels."""

    available = tuple(
        ref for ref in request.evidence_refs if ref.availability is EvidenceAvailability.AVAILABLE
    )
    if not available:
        return InspectConsistencyResult(
            status=MeasurementToolStatus.REVIEW_REQUIRED,
            reason_codes=(
                AssessmentReasonCode.EVIDENCE_REF_UNAVAILABLE,
                AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
            ),
        )

    issue_codes: list[AssessmentReasonCode] = []
    affected: tuple[AssessmentDimension, ...] = ()
    disposition = ConsistencyDisposition.PASS
    unavailable = len(available) != len(request.evidence_refs)
    if unavailable:
        disposition = ConsistencyDisposition.REVIEW_REQUIRED
        issue_codes.extend(
            (
                AssessmentReasonCode.EVIDENCE_REF_UNAVAILABLE,
                AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
            )
        )
    elif AssessmentDimension.READING_COMPREHENSION in request.candidate.missing_dimensions:
        disposition = ConsistencyDisposition.MORE_EVIDENCE
        issue_codes.extend(
            (
                AssessmentReasonCode.READING_EVIDENCE_MISSING,
                AssessmentReasonCode.MORE_EVIDENCE_REQUIRED,
            )
        )
        affected = (AssessmentDimension.READING_COMPREHENSION,)
    elif _is_high_impact_change(request):
        disposition = ConsistencyDisposition.REVIEW_REQUIRED
        issue_codes.extend(
            (
                AssessmentReasonCode.HIGH_IMPACT_CHANGE,
                AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
            )
        )
        affected = tuple(AssessmentDimension)
    else:
        issue_codes.append(AssessmentReasonCode.CANDIDATE_CONSISTENT)

    report = ConsistencyReport(
        disposition=disposition,
        issue_codes=tuple(issue_codes),
        affected_dimensions=affected,
        checked_evidence_ref_ids=tuple(ref.entity_id for ref in available),
    )
    return InspectConsistencyResult(
        status=MeasurementToolStatus.SUCCEEDED,
        data=report,
        reason_codes=report.issue_codes,
        evidence_refs=available,
    )


def plan_evidence_constraint(
    request: PlanEvidenceConstraintInput,
) -> PlanEvidenceConstraintResult:
    """Produce constraints for the existing training journey; never create a task."""

    targets = [
        dimension
        for dimension in request.missing_dimensions
        if dimension in READING_ASSESSMENT_DIMENSIONS
    ]
    for conflict in request.conflicts:
        for dimension in conflict.dimensions:
            if dimension in READING_ASSESSMENT_DIMENSIONS and dimension not in targets:
                targets.append(dimension)
    if not targets:
        targets.append(AssessmentDimension.READING_COMPREHENSION)

    reasons = [AssessmentReasonCode.MORE_EVIDENCE_REQUIRED]
    if AssessmentDimension.READING_COMPREHENSION in targets:
        reasons.append(AssessmentReasonCode.READING_EVIDENCE_MISSING)
    if request.conflicts:
        reasons.append(AssessmentReasonCode.EVIDENCE_CONFLICT)
    constraint = NextEvidenceConstraint(
        target_dimensions=tuple(targets),
        allowed_difficulty_tiers=request.allowed_difficulty_tiers,
        allowed_question_types=request.allowed_question_types,
        independence_requirement=EvidenceIndependenceRequirement.INDEPENDENT_ONLY,
        minimum_delay_hours=24 if request.conflicts else 0,
        require_unseen_material=True,
        reason_codes=tuple(reasons),
    )
    return PlanEvidenceConstraintResult(
        status=MeasurementToolStatus.SUCCEEDED,
        data=constraint,
        reason_codes=constraint.reason_codes,
    )


def _missing_dimensions(request: EstimateAdaptationInput) -> tuple[AssessmentDimension, ...]:
    evidence = request.evidence_summary
    missing: list[AssessmentDimension] = []
    if evidence.reading_responses == 0:
        missing.append(AssessmentDimension.READING_COMPREHENSION)
    if evidence.vocabulary_responses == 0:
        missing.append(AssessmentDimension.VOCABULARY)
    direct_grammar = (
        evidence.grammar_independent_correct
        + evidence.grammar_supported_correct
        + evidence.grammar_incorrect
        + evidence.grammar_question_responses
        + evidence.grammar_constructs
    )
    if direct_grammar == 0:
        missing.append(AssessmentDimension.GRAMMAR)
    missing.append(AssessmentDimension.WRITTEN_EXPRESSION)
    return tuple(missing)


def _candidate_reasons(
    request: EstimateAdaptationInput,
    missing: tuple[AssessmentDimension, ...],
) -> tuple[AssessmentReasonCode, ...]:
    evidence = request.evidence_summary
    reasons: list[AssessmentReasonCode] = []
    if AssessmentDimension.READING_COMPREHENSION in missing:
        reasons.append(AssessmentReasonCode.READING_EVIDENCE_MISSING)
    if AssessmentDimension.VOCABULARY in missing:
        reasons.append(AssessmentReasonCode.VOCABULARY_NOT_DIRECTLY_MEASURED)
    if AssessmentDimension.WRITTEN_EXPRESSION in missing:
        reasons.append(AssessmentReasonCode.WRITING_NOT_RUBRIC_SCORED)
    if evidence.completed_tasks or evidence.revision_count or evidence.annotation_count:
        reasons.append(AssessmentReasonCode.ACTIVITY_NOT_ABILITY_EVIDENCE)
    if evidence.material_helpful or evidence.material_unhelpful:
        reasons.append(AssessmentReasonCode.MATERIAL_FEEDBACK_NOT_ABILITY_EVIDENCE)
    if evidence.difficulty_too_easy or evidence.difficulty_matched or evidence.difficulty_too_hard:
        reasons.append(AssessmentReasonCode.SUBJECTIVE_LOAD_BOUNDED)
    if not reasons:
        reasons.append(AssessmentReasonCode.CANDIDATE_CONSISTENT)
    return tuple(reasons)


def _is_high_impact_change(request: InspectConsistencyInput) -> bool:
    previous = request.previous_projection
    if previous is None or request.candidate.confidence_band is ConfidenceBand.HIGH:
        return False
    order = {
        AdaptationLevel.FOUNDATION: 0,
        AdaptationLevel.DEVELOPING: 1,
        AdaptationLevel.INDEPENDENT: 2,
        AdaptationLevel.ADVANCED: 3,
    }
    return abs(order[request.candidate.overall_level] - order[previous.overall_level]) >= 2


def evidence_ref_ids_for_scoring(request: InspectConsistencyInput) -> tuple[str, ...]:
    """Expose the deterministic scoring-ref filter for trajectory assertions."""

    return tuple(
        ref.entity_id
        for ref in request.evidence_refs
        if ref.availability is EvidenceAvailability.AVAILABLE
        and ref.evidence_kind in {EvidenceKind.READING_RESPONSE, EvidenceKind.GRAMMAR_OBSERVATION}
    )


def _executor_reason(reason: str) -> AssessmentReasonCode:
    try:
        return AssessmentReasonCode(reason)
    except ValueError:
        pass
    if reason == "tool_input_invalid":
        return AssessmentReasonCode.TOOL_INPUT_INVALID
    if reason == "tool_output_invalid":
        return AssessmentReasonCode.TOOL_OUTPUT_INVALID
    if reason in {"tool_timeout", "tool_deadline_expired"}:
        return AssessmentReasonCode.TOOL_TIMEOUT
    if reason == "tool_call_limit_exceeded":
        return AssessmentReasonCode.TOOL_CALL_LIMIT_EXCEEDED
    if reason in {
        "tool_actor_not_allowed",
        "tool_stage_not_allowed",
        "tool_permission_scope_missing",
        "tool_disabled",
        "tool_not_registered",
    }:
        return AssessmentReasonCode.TOOL_PERMISSION_DENIED
    if reason in {"tool_usage_accounting_failed", "tool_policy_unavailable"}:
        return AssessmentReasonCode.TOOL_RETRYABLE_FAILURE
    return AssessmentReasonCode.TOOL_TERMINAL_FAILURE


async def _resolve[T](value: T | Awaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value
