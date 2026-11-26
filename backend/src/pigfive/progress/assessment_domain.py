"""Versioned contracts for the constrained learner-level assessment workflow.

These types extend the existing continuous-training learner profile.  They do
not define another source of truth: ``learner_level_assessments`` remains the
business aggregate and graph state is only a resumable execution snapshot.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

LEVEL_ASSESSMENT_CONTRACT_VERSION = "1.0.0"
LEVEL_ASSESSMENT_GRAPH_VERSION = "level_assessment.v1"
ANCHORED_HEURISTIC_POLICY_VERSION = "anchored_heuristic_v1"
MAX_AGENT_STEPS = 8

ContractVersion = Literal["1.0.0"]
Sha256 = str


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AdaptationLevel(StrEnum):
    FOUNDATION = "foundation"
    DEVELOPING = "developing"
    INDEPENDENT = "independent"
    ADVANCED = "advanced"


class ConfidenceBand(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AssessmentDimension(StrEnum):
    READING_COMPREHENSION = "reading_comprehension"
    VOCABULARY = "vocabulary"
    GRAMMAR = "grammar"
    WRITTEN_EXPRESSION = "written_expression"


READING_ASSESSMENT_DIMENSIONS = frozenset(
    {
        AssessmentDimension.READING_COMPREHENSION,
        AssessmentDimension.VOCABULARY,
        AssessmentDimension.GRAMMAR,
    }
)


def reading_recommendation_dimensions(value: object) -> list[str]:
    """Project stored dimension lists onto the capabilities taught by reading runs."""
    if not isinstance(value, list):
        return []
    return [
        dimension
        for dimension in value
        if isinstance(dimension, str) and dimension in READING_ASSESSMENT_DIMENSIONS
    ]


def reading_recommendation_constraint(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    targets = reading_recommendation_dimensions(value.get("target_dimensions"))
    return {**value, "target_dimensions": targets} if targets else None


class AssessmentRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    RETRY_SCHEDULED = "retry_scheduled"
    AWAITING_REVIEW = "awaiting_review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"


TERMINAL_ASSESSMENT_STATUSES = frozenset(
    {
        AssessmentRunStatus.COMPLETED,
        AssessmentRunStatus.FAILED,
        AssessmentRunStatus.CANCELLED,
        AssessmentRunStatus.SUPERSEDED,
    }
)
ACTIVE_ASSESSMENT_STATUSES = frozenset(
    {AssessmentRunStatus.RUNNING, AssessmentRunStatus.AWAITING_REVIEW}
)
ASSESSMENT_STATUS_TRANSITIONS: dict[AssessmentRunStatus, frozenset[AssessmentRunStatus]] = {
    AssessmentRunStatus.QUEUED: frozenset(
        {
            AssessmentRunStatus.RUNNING,
            AssessmentRunStatus.CANCELLED,
            AssessmentRunStatus.SUPERSEDED,
        }
    ),
    AssessmentRunStatus.RUNNING: frozenset(
        {
            AssessmentRunStatus.RETRY_SCHEDULED,
            AssessmentRunStatus.AWAITING_REVIEW,
            AssessmentRunStatus.COMPLETED,
            AssessmentRunStatus.FAILED,
            AssessmentRunStatus.CANCELLED,
        }
    ),
    AssessmentRunStatus.RETRY_SCHEDULED: frozenset(
        {AssessmentRunStatus.RUNNING, AssessmentRunStatus.CANCELLED}
    ),
    AssessmentRunStatus.AWAITING_REVIEW: frozenset(
        {AssessmentRunStatus.RUNNING, AssessmentRunStatus.CANCELLED}
    ),
    AssessmentRunStatus.COMPLETED: frozenset(),
    AssessmentRunStatus.FAILED: frozenset(),
    AssessmentRunStatus.CANCELLED: frozenset(),
    AssessmentRunStatus.SUPERSEDED: frozenset(),
}


class AssessmentOutcomeCode(StrEnum):
    PROJECTION_UPDATED = "projection_updated"
    NO_CHANGE = "no_change"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"


class AssessmentReasonCode(StrEnum):
    """Closed, versioned machine reasons; explanatory values live in typed fields."""

    NO_NEW_EVIDENCE = "no_new_evidence"
    DUPLICATE_EVIDENCE_SNAPSHOT = "duplicate_evidence_snapshot"
    INSUFFICIENT_EVIDENCE_COVERAGE = "insufficient_evidence_coverage"
    READING_EVIDENCE_MISSING = "reading_evidence_missing"
    VOCABULARY_NOT_DIRECTLY_MEASURED = "vocabulary_not_directly_measured"
    WRITING_NOT_RUBRIC_SCORED = "writing_not_rubric_scored"
    EVIDENCE_CONFLICT = "evidence_conflict"
    USER_CORRECTION_PENDING = "user_correction_pending"
    HIGH_IMPACT_CHANGE = "high_impact_change"
    POLICY_VERSION_DIVERGENCE = "policy_version_divergence"
    SOURCE_VALIDITY_UNKNOWN = "source_validity_unknown"
    EVIDENCE_REF_UNAVAILABLE = "evidence_ref_unavailable"
    LEGACY_EVIDENCE_DOWNGRADED = "legacy_evidence_downgraded"
    FAMILIAR_MATERIAL_DOWNGRADED = "familiar_material_downgraded"
    DUPLICATE_EVIDENCE_EXCLUDED = "duplicate_evidence_excluded"
    ACTIVITY_NOT_ABILITY_EVIDENCE = "activity_not_ability_evidence"
    MATERIAL_FEEDBACK_NOT_ABILITY_EVIDENCE = "material_feedback_not_ability_evidence"
    SUBJECTIVE_LOAD_BOUNDED = "subjective_load_bounded"
    CANDIDATE_CONSISTENT = "candidate_consistent"
    MORE_EVIDENCE_REQUIRED = "more_evidence_required"
    HUMAN_REVIEW_REQUIRED = "human_review_required"
    PROJECTION_UPDATED = "projection_updated"
    PROJECTION_UNCHANGED = "projection_unchanged"
    EXPECTED_VERSION_CONFLICT = "expected_version_conflict"
    STALE_EVIDENCE_WATERMARK = "stale_evidence_watermark"
    ASSESSMENT_CANCELLED = "assessment_cancelled"
    STEP_LIMIT_EXCEEDED = "step_limit_exceeded"
    TOOL_CALL_LIMIT_EXCEEDED = "tool_call_limit_exceeded"
    TOOL_INPUT_INVALID = "tool_input_invalid"
    TOOL_OUTPUT_INVALID = "tool_output_invalid"
    TOOL_PERMISSION_DENIED = "tool_permission_denied"
    TOOL_TIMEOUT = "tool_timeout"
    TOOL_RETRYABLE_FAILURE = "tool_retryable_failure"
    TOOL_TERMINAL_FAILURE = "tool_terminal_failure"
    PLANNER_FALLBACK_USED = "planner_fallback_used"
    PLANNER_ACTION_INVALID = "planner_action_invalid"
    GRAPH_VERSION_INCOMPATIBLE = "graph_version_incompatible"
    ASSESSMENT_FAILED = "assessment_failed"


class EvidenceKind(StrEnum):
    READING_RESPONSE = "reading_response"
    GRAMMAR_OBSERVATION = "grammar_observation"
    SUBJECTIVE_DIFFICULTY = "subjective_difficulty"
    MATERIAL_HELPFULNESS = "material_helpfulness"
    PROFILE_CORRECTION = "profile_correction"


class EvidenceAvailability(StrEnum):
    AVAILABLE = "available"
    WITHDRAWN = "withdrawn"
    DELETED = "deleted"
    UNAVAILABLE = "unavailable"


class EvidenceContractLevel(StrEnum):
    STRUCTURED_V1 = "structured_v1"
    LEGACY_TEXT_PARSER_V1 = "legacy_text_parser_v1"


class EvidenceIndependence(StrEnum):
    INDEPENDENT = "independent"
    SUPPORTED = "supported"
    NOT_APPLICABLE = "not_applicable"


class AssessmentEvidenceRef(_StrictModel):
    evidence_kind: EvidenceKind
    entity_id: str = Field(min_length=1, max_length=128)
    observed_at: datetime
    source_version: str = Field(min_length=1, max_length=64)
    contract_level: EvidenceContractLevel
    availability: EvidenceAvailability = EvidenceAvailability.AVAILABLE
    content_version: str | None = Field(default=None, min_length=1, max_length=64)
    scorer_version: str | None = Field(default=None, min_length=1, max_length=64)
    difficulty_tier: AdaptationLevel | None = None
    independence: EvidenceIndependence = EvidenceIndependence.NOT_APPLICABLE
    seen_before: bool | None = None
    content_hash: Sha256 | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def scoring_metadata_is_complete(self) -> AssessmentEvidenceRef:
        if (
            self.evidence_kind is EvidenceKind.READING_RESPONSE
            and self.availability is EvidenceAvailability.AVAILABLE
        ):
            required = (self.content_version, self.scorer_version, self.difficulty_tier)
            if any(value is None for value in required):
                raise ValueError("reading_evidence_scoring_metadata_required")
            if self.independence is EvidenceIndependence.NOT_APPLICABLE:
                raise ValueError("reading_evidence_independence_required")
        return self


class EvidenceSourceWatermark(_StrictModel):
    evidence_kind: EvidenceKind
    sequence: int = Field(ge=0)
    observed_through: datetime


class LevelEvidenceSummary(_StrictModel):
    """Replay input preserving the existing anchored heuristic's complete shape."""

    completed_tasks: int = Field(ge=0)
    independent_tasks: int = Field(ge=0)
    hinted_tasks: int = Field(ge=0)
    revision_count: int = Field(ge=0)
    annotation_count: int = Field(ge=0)
    grammar_attempts: int = Field(ge=0)
    grammar_resolved: int = Field(ge=0)
    grammar_constructs: int = Field(default=0, ge=0)
    grammar_stable_constructs: int = Field(default=0, ge=0)
    grammar_productive_constructs: int = Field(default=0, ge=0)
    expression_attempts: int = Field(ge=0)
    difficulty_too_easy: int = Field(ge=0)
    difficulty_matched: int = Field(ge=0)
    difficulty_too_hard: int = Field(ge=0)
    material_helpful: int = Field(default=0, ge=0)
    material_unhelpful: int = Field(default=0, ge=0)
    reading_responses: int = Field(default=0, ge=0)
    reading_correct: int = Field(default=0, ge=0)
    reading_foundation_responses: int = Field(default=0, ge=0)
    reading_standard_responses: int = Field(default=0, ge=0)
    reading_advanced_responses: int = Field(default=0, ge=0)
    reading_foundation_correct: int = Field(default=0, ge=0)
    reading_standard_correct: int = Field(default=0, ge=0)
    reading_advanced_correct: int = Field(default=0, ge=0)
    vocabulary_responses: int = Field(default=0, ge=0)
    vocabulary_correct: int = Field(default=0, ge=0)
    grammar_question_responses: int = Field(default=0, ge=0)
    grammar_question_correct: int = Field(default=0, ge=0)
    grammar_independent_correct: int = Field(default=0, ge=0)
    grammar_supported_correct: int = Field(default=0, ge=0)
    grammar_incorrect: int = Field(default=0, ge=0)
    grammar_delayed_transfer: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def counts_are_consistent(self) -> LevelEvidenceSummary:
        comparisons = (
            (self.independent_tasks + self.hinted_tasks, self.completed_tasks, "task_counts"),
            (self.reading_correct, self.reading_responses, "reading_counts"),
            (self.vocabulary_correct, self.vocabulary_responses, "vocabulary_counts"),
            (
                self.grammar_question_correct,
                self.grammar_question_responses,
                "grammar_question_counts",
            ),
            (
                self.reading_foundation_correct,
                self.reading_foundation_responses,
                "reading_foundation_counts",
            ),
            (
                self.reading_standard_correct,
                self.reading_standard_responses,
                "reading_standard_counts",
            ),
            (
                self.reading_advanced_correct,
                self.reading_advanced_responses,
                "reading_advanced_counts",
            ),
            (self.grammar_resolved, self.grammar_attempts, "grammar_attempt_counts"),
            (self.grammar_stable_constructs, self.grammar_constructs, "grammar_stable_counts"),
            (
                self.grammar_productive_constructs,
                self.grammar_constructs,
                "grammar_productive_counts",
            ),
        )
        for numerator, denominator, name in comparisons:
            if numerator > denominator:
                raise ValueError(f"level_evidence_{name}_invalid")
        tier_total = (
            self.reading_foundation_responses
            + self.reading_standard_responses
            + self.reading_advanced_responses
        )
        if tier_total != self.reading_responses:
            raise ValueError("level_evidence_reading_tier_total_mismatch")
        tier_correct = (
            self.reading_foundation_correct
            + self.reading_standard_correct
            + self.reading_advanced_correct
        )
        if tier_correct != self.reading_correct:
            raise ValueError("level_evidence_reading_tier_correct_mismatch")
        return self


class EvidenceCoverage(_StrictModel):
    measured_dimensions: tuple[AssessmentDimension, ...]
    missing_dimensions: tuple[AssessmentDimension, ...]
    stale_dimensions: tuple[AssessmentDimension, ...] = ()

    @model_validator(mode="after")
    def dimensions_are_disjoint_and_unique(self) -> EvidenceCoverage:
        groups = (self.measured_dimensions, self.missing_dimensions, self.stale_dimensions)
        if any(len(group) != len(set(group)) for group in groups):
            raise ValueError("evidence_coverage_dimensions_must_be_unique")
        if set(self.measured_dimensions) & set(self.missing_dimensions):
            raise ValueError("evidence_coverage_measured_missing_overlap")
        return self


class EvidenceConflict(_StrictModel):
    conflict_code: AssessmentReasonCode
    dimensions: tuple[AssessmentDimension, ...] = Field(min_length=1)
    evidence_ref_ids: tuple[str, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def conflict_is_well_formed(self) -> EvidenceConflict:
        if self.conflict_code is not AssessmentReasonCode.EVIDENCE_CONFLICT:
            raise ValueError("evidence_conflict_code_required")
        if len(set(self.evidence_ref_ids)) != len(self.evidence_ref_ids):
            raise ValueError("evidence_conflict_refs_must_be_unique")
        return self


class AssessmentEvidenceWindow(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    assessment_id: str = Field(min_length=1, max_length=128)
    snapshot_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    watermarks: tuple[EvidenceSourceWatermark, ...] = Field(min_length=1)
    evidence_refs: tuple[AssessmentEvidenceRef, ...]
    summary: LevelEvidenceSummary
    coverage: EvidenceCoverage
    conflicts: tuple[EvidenceConflict, ...] = ()
    has_user_correction: bool = False

    @model_validator(mode="after")
    def snapshot_is_replayable(self) -> AssessmentEvidenceWindow:
        watermark_kinds = [item.evidence_kind for item in self.watermarks]
        if len(watermark_kinds) != len(set(watermark_kinds)):
            raise ValueError("evidence_watermarks_must_be_unique")
        ref_keys = [(item.evidence_kind, item.entity_id) for item in self.evidence_refs]
        if len(ref_keys) != len(set(ref_keys)):
            raise ValueError("evidence_refs_must_be_unique")
        available_ref_ids = {item.entity_id for item in self.evidence_refs}
        if any(
            ref_id not in available_ref_ids
            for conflict in self.conflicts
            for ref_id in conflict.evidence_ref_ids
        ):
            raise ValueError("evidence_conflict_ref_missing")
        return self


class LevelDimensions(_StrictModel):
    reading_comprehension: AdaptationLevel
    vocabulary: AdaptationLevel
    grammar: AdaptationLevel
    written_expression: AdaptationLevel


class AssessmentCandidate(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    assessment_policy_version: str = Field(min_length=1, max_length=64)
    evidence_snapshot_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    overall_level: AdaptationLevel
    dimensions: LevelDimensions
    confidence_band: ConfidenceBand
    evidence_count: int = Field(ge=0)
    missing_dimensions: tuple[AssessmentDimension, ...]
    reason_codes: tuple[AssessmentReasonCode, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def candidate_reasons_match_measurement_boundaries(self) -> AssessmentCandidate:
        if len(self.reason_codes) != len(set(self.reason_codes)):
            raise ValueError("candidate_reason_codes_must_be_unique")
        requirements = {
            AssessmentDimension.VOCABULARY: AssessmentReasonCode.VOCABULARY_NOT_DIRECTLY_MEASURED,
            AssessmentDimension.WRITTEN_EXPRESSION: AssessmentReasonCode.WRITING_NOT_RUBRIC_SCORED,
        }
        for dimension, reason in requirements.items():
            if dimension in self.missing_dimensions and reason not in self.reason_codes:
                raise ValueError(f"candidate_missing_dimension_reason_required:{dimension.value}")
        return self


class ProjectionSnapshot(_StrictModel):
    assessment_id: str = Field(min_length=1, max_length=128)
    trigger_sequence: int = Field(ge=1)
    evidence_snapshot_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    assessment_policy_version: str = Field(min_length=1, max_length=64)
    overall_level: AdaptationLevel
    dimensions: LevelDimensions
    confidence_band: ConfidenceBand
    record_version: int = Field(ge=1)


class ConsistencyDisposition(StrEnum):
    PASS = "pass"
    MORE_EVIDENCE = "more_evidence"
    REVIEW_REQUIRED = "review_required"


class ConsistencyReport(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    disposition: ConsistencyDisposition
    issue_codes: tuple[AssessmentReasonCode, ...]
    affected_dimensions: tuple[AssessmentDimension, ...] = ()
    checked_evidence_ref_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def disposition_has_required_reason(self) -> ConsistencyReport:
        required = {
            ConsistencyDisposition.PASS: AssessmentReasonCode.CANDIDATE_CONSISTENT,
            ConsistencyDisposition.MORE_EVIDENCE: AssessmentReasonCode.MORE_EVIDENCE_REQUIRED,
            ConsistencyDisposition.REVIEW_REQUIRED: AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
        }[self.disposition]
        if required not in self.issue_codes:
            raise ValueError("consistency_disposition_reason_required")
        if len(self.issue_codes) != len(set(self.issue_codes)):
            raise ValueError("consistency_issue_codes_must_be_unique")
        return self


class EvidenceIndependenceRequirement(StrEnum):
    INDEPENDENT_ONLY = "independent_only"
    SUPPORTED_ALLOWED = "supported_allowed"


class NextEvidenceConstraint(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    target_dimensions: tuple[AssessmentDimension, ...] = Field(min_length=1)
    allowed_difficulty_tiers: tuple[AdaptationLevel, ...] = Field(min_length=1)
    allowed_question_types: tuple[str, ...] = Field(min_length=1)
    independence_requirement: EvidenceIndependenceRequirement
    minimum_delay_hours: int = Field(default=0, ge=0, le=24 * 30)
    require_unseen_material: bool = True
    reason_codes: tuple[AssessmentReasonCode, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def constraint_is_bounded(self) -> NextEvidenceConstraint:
        collections = (
            self.target_dimensions,
            self.allowed_difficulty_tiers,
            self.allowed_question_types,
            self.reason_codes,
        )
        if any(len(values) != len(set(values)) for values in collections):
            raise ValueError("next_evidence_constraint_values_must_be_unique")
        if AssessmentReasonCode.MORE_EVIDENCE_REQUIRED not in self.reason_codes:
            raise ValueError("next_evidence_constraint_reason_required")
        return self


class ReviewDecisionKind(StrEnum):
    ACCEPT_CANDIDATE = "accept_candidate"
    REQUIRE_MORE_EVIDENCE = "require_more_evidence"
    KEEP_PREVIOUS_PROJECTION = "keep_previous_projection"
    TERMINATE_ASSESSMENT = "terminate_assessment"


class ReviewDecision(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    review_id: str = Field(min_length=1, max_length=128)
    assessment_id: str = Field(min_length=1, max_length=128)
    expected_record_version: int = Field(ge=1)
    reviewer_ref: str = Field(min_length=1, max_length=128)
    decision: ReviewDecisionKind
    reason_code: AssessmentReasonCode
    rationale: str = Field(min_length=1, max_length=1000)
    decided_at: datetime
    idempotency_key: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def decision_reason_is_review_reason(self) -> ReviewDecision:
        if self.reason_code not in {
            AssessmentReasonCode.EVIDENCE_CONFLICT,
            AssessmentReasonCode.USER_CORRECTION_PENDING,
            AssessmentReasonCode.HIGH_IMPACT_CHANGE,
            AssessmentReasonCode.POLICY_VERSION_DIVERGENCE,
            AssessmentReasonCode.SOURCE_VALIDITY_UNKNOWN,
            AssessmentReasonCode.MORE_EVIDENCE_REQUIRED,
            AssessmentReasonCode.ASSESSMENT_CANCELLED,
        }:
            raise ValueError("review_decision_reason_not_allowed")
        return self


class AssessmentAction(StrEnum):
    FINISH_NO_CHANGE = "finish_no_change"
    PLAN_NEXT_EVIDENCE = "plan_next_evidence"
    ESTIMATE_LEVEL = "estimate_level"
    VALIDATE_CANDIDATE = "validate_candidate"
    INSPECT_CONFLICT = "inspect_conflict"
    REQUEST_REVIEW = "request_review"
    COMMIT_PROJECTION = "commit_projection"
    TERMINAL_FAILURE = "terminal_failure"


class AssessmentNode(StrEnum):
    OBSERVE_TRIGGER = "observe_trigger"
    COLLECT_EVIDENCE = "collect_evidence"
    DECIDE_NEXT_ACTION = "decide_next_action"
    ESTIMATE_LEVEL = "estimate_level"
    VALIDATE_CANDIDATE = "validate_candidate"
    INSPECT_CONFLICT = "inspect_conflict"
    PLAN_NEXT_EVIDENCE = "plan_next_evidence"
    REVIEW_INTERRUPT = "review_interrupt"
    COMMIT_PROJECTION = "commit_projection"
    FINISH_NO_CHANGE = "finish_no_change"
    TERMINAL_FAILURE = "terminal_failure"
    END = "end"


ASSESSMENT_NODE_TRANSITIONS: dict[AssessmentNode, frozenset[AssessmentNode]] = {
    AssessmentNode.OBSERVE_TRIGGER: frozenset(
        {AssessmentNode.COLLECT_EVIDENCE, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.COLLECT_EVIDENCE: frozenset(
        {AssessmentNode.DECIDE_NEXT_ACTION, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.DECIDE_NEXT_ACTION: frozenset(
        {
            AssessmentNode.FINISH_NO_CHANGE,
            AssessmentNode.PLAN_NEXT_EVIDENCE,
            AssessmentNode.ESTIMATE_LEVEL,
            AssessmentNode.INSPECT_CONFLICT,
            AssessmentNode.REVIEW_INTERRUPT,
            AssessmentNode.TERMINAL_FAILURE,
        }
    ),
    AssessmentNode.ESTIMATE_LEVEL: frozenset(
        {AssessmentNode.VALIDATE_CANDIDATE, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.VALIDATE_CANDIDATE: frozenset(
        {
            AssessmentNode.COMMIT_PROJECTION,
            AssessmentNode.PLAN_NEXT_EVIDENCE,
            AssessmentNode.REVIEW_INTERRUPT,
            AssessmentNode.TERMINAL_FAILURE,
        }
    ),
    AssessmentNode.INSPECT_CONFLICT: frozenset(
        {
            AssessmentNode.DECIDE_NEXT_ACTION,
            AssessmentNode.REVIEW_INTERRUPT,
            AssessmentNode.TERMINAL_FAILURE,
        }
    ),
    AssessmentNode.PLAN_NEXT_EVIDENCE: frozenset(
        {AssessmentNode.COMMIT_PROJECTION, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.REVIEW_INTERRUPT: frozenset(
        {AssessmentNode.DECIDE_NEXT_ACTION, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.COMMIT_PROJECTION: frozenset(
        {AssessmentNode.END, AssessmentNode.TERMINAL_FAILURE}
    ),
    AssessmentNode.FINISH_NO_CHANGE: frozenset({AssessmentNode.END}),
    AssessmentNode.TERMINAL_FAILURE: frozenset({AssessmentNode.END}),
    AssessmentNode.END: frozenset(),
}


class MeasurementToolName(StrEnum):
    COLLECT_EVIDENCE_WINDOW = "measurement.collect_evidence_window.v1"
    ESTIMATE_ADAPTATION = "measurement.estimate_adaptation.v1"
    INSPECT_CONSISTENCY = "measurement.inspect_consistency.v1"
    PLAN_EVIDENCE_CONSTRAINT = "measurement.plan_evidence_constraint.v1"
    COMMIT_LEVEL_PROJECTION = "measurement.commit_level_projection.v1"


class MeasurementToolStatus(StrEnum):
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    REVIEW_REQUIRED = "review_required"
    RETRYABLE_ERROR = "retryable_error"
    TERMINAL_ERROR = "terminal_error"


class ToolHistoryEntry(_StrictModel):
    step: int = Field(ge=1, le=MAX_AGENT_STEPS)
    tool_name: MeasurementToolName
    invocation_key: str = Field(min_length=16, max_length=256)
    input_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    output_hash: Sha256 | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: MeasurementToolStatus
    reason_codes: tuple[AssessmentReasonCode, ...] = ()
    evidence_ref_ids: tuple[str, ...] = ()


class LevelAssessmentAgentState(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    assessment_id: str = Field(min_length=1, max_length=128)
    learner_ref: str = Field(min_length=1, max_length=128)
    trigger_refs: tuple[str, ...] = Field(min_length=1)
    graph_version: Literal["level_assessment.v1"] = "level_assessment.v1"
    assessment_policy_version: str = Field(min_length=1, max_length=64)
    evidence_snapshot_hash: Sha256 | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    evidence_summary: LevelEvidenceSummary | None = None
    allowed_actions: tuple[AssessmentAction, ...] = ()
    tool_history: tuple[ToolHistoryEntry, ...] = ()
    candidate_assessment: AssessmentCandidate | None = None
    consistency_report: ConsistencyReport | None = None
    next_evidence_constraint: NextEvidenceConstraint | None = None
    review_decision_ref: str | None = Field(default=None, min_length=1, max_length=128)
    step_count: int = Field(default=0, ge=0, le=MAX_AGENT_STEPS)
    workflow_status: AssessmentRunStatus
    current_node: AssessmentNode
    outcome_code: AssessmentOutcomeCode | None = None

    @model_validator(mode="after")
    def graph_state_is_consistent(self) -> LevelAssessmentAgentState:
        if len(self.trigger_refs) != len(set(self.trigger_refs)):
            raise ValueError("assessment_trigger_refs_must_be_unique")
        if len(self.allowed_actions) != len(set(self.allowed_actions)):
            raise ValueError("assessment_allowed_actions_must_be_unique")
        steps = [entry.step for entry in self.tool_history]
        if len(steps) != len(set(steps)) or any(step > self.step_count for step in steps):
            raise ValueError("assessment_tool_history_steps_invalid")
        invocations = [entry.invocation_key for entry in self.tool_history]
        if len(invocations) != len(set(invocations)):
            raise ValueError("assessment_tool_invocations_must_be_unique")
        for limited_tool in (
            MeasurementToolName.ESTIMATE_ADAPTATION,
            MeasurementToolName.COMMIT_LEVEL_PROJECTION,
        ):
            if sum(entry.tool_name is limited_tool for entry in self.tool_history) > 1:
                raise ValueError(f"assessment_tool_call_limit_exceeded:{limited_tool.value}")
        if self.candidate_assessment is not None:
            if self.evidence_snapshot_hash is None:
                raise ValueError("assessment_candidate_snapshot_required")
            if self.candidate_assessment.evidence_snapshot_hash != self.evidence_snapshot_hash:
                raise ValueError("assessment_candidate_snapshot_mismatch")
        if self.workflow_status is AssessmentRunStatus.AWAITING_REVIEW:
            if self.current_node is not AssessmentNode.REVIEW_INTERRUPT:
                raise ValueError("assessment_review_node_required")
            if self.review_decision_ref is not None:
                raise ValueError("assessment_pending_review_cannot_have_decision")
        if self.workflow_status is AssessmentRunStatus.COMPLETED:
            if self.current_node is not AssessmentNode.END or self.outcome_code is None:
                raise ValueError("assessment_completed_outcome_required")
        elif self.outcome_code is not None:
            raise ValueError("assessment_outcome_only_allowed_when_completed")
        return self


class AssessmentRunIdentity(_StrictModel):
    assessment_id: str = Field(min_length=1, max_length=128)
    learner_ref: str = Field(min_length=1, max_length=128)
    status: AssessmentRunStatus


def require_valid_status_transition(
    before: AssessmentRunStatus, after: AssessmentRunStatus
) -> None:
    if after not in ASSESSMENT_STATUS_TRANSITIONS[before]:
        raise ValueError(f"assessment_status_transition_forbidden:{before.value}:{after.value}")


def require_valid_node_transition(before: AssessmentNode, after: AssessmentNode) -> None:
    if after not in ASSESSMENT_NODE_TRANSITIONS[before]:
        raise ValueError(f"assessment_node_transition_forbidden:{before.value}:{after.value}")


def require_one_active_assessment_per_learner(
    runs: tuple[AssessmentRunIdentity, ...],
) -> None:
    active_learners: set[str] = set()
    for run in runs:
        if run.status not in ACTIVE_ASSESSMENT_STATUSES:
            continue
        if run.learner_ref in active_learners:
            raise ValueError(f"learner_active_assessment_conflict:{run.learner_ref}")
        active_learners.add(run.learner_ref)


class CollectEvidenceWindowInput(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    assessment_id: str = Field(min_length=1, max_length=128)
    minimum_watermarks: tuple[EvidenceSourceWatermark, ...] = ()


class EstimateAdaptationInput(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    evidence_snapshot_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_summary: LevelEvidenceSummary
    assessment_policy_version: str = Field(min_length=1, max_length=64)


class InspectConsistencyInput(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    candidate: AssessmentCandidate
    previous_projection: ProjectionSnapshot | None = None
    evidence_refs: tuple[AssessmentEvidenceRef, ...]

    @model_validator(mode="after")
    def evidence_refs_are_unique(self) -> InspectConsistencyInput:
        ids = [(ref.evidence_kind, ref.entity_id) for ref in self.evidence_refs]
        if len(ids) != len(set(ids)):
            raise ValueError("consistency_evidence_refs_must_be_unique")
        return self


class PlanEvidenceConstraintInput(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    missing_dimensions: tuple[AssessmentDimension, ...]
    conflicts: tuple[EvidenceConflict, ...] = ()
    current_training_stage: Literal["matched_reading", "micro_expression", "wrap_up"]
    allowed_difficulty_tiers: tuple[AdaptationLevel, ...] = Field(min_length=1)
    allowed_question_types: tuple[str, ...] = Field(min_length=1)


class CommitLevelProjectionInput(_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    assessment_id: str = Field(min_length=1, max_length=128)
    expected_record_version: int = Field(ge=1)
    trigger_sequence: int = Field(ge=1)
    candidate: AssessmentCandidate
    evidence_snapshot_hash: Sha256 = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def candidate_matches_commit_snapshot(self) -> CommitLevelProjectionInput:
        if self.candidate.evidence_snapshot_hash != self.evidence_snapshot_hash:
            raise ValueError("commit_candidate_snapshot_mismatch")
        return self


class ProjectionDimensionChange(_StrictModel):
    dimension: AssessmentDimension
    before: AdaptationLevel | None
    after: AdaptationLevel


class ProjectionChangeSet(_StrictModel):
    overall_before: AdaptationLevel | None
    overall_after: AdaptationLevel
    dimension_changes: tuple[ProjectionDimensionChange, ...] = ()


class CommitLevelProjectionData(_StrictModel):
    outcome_code: AssessmentOutcomeCode
    projection: ProjectionSnapshot | None
    change_set: ProjectionChangeSet | None
    audit_event_id: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def commit_result_matches_outcome(self) -> CommitLevelProjectionData:
        has_projection = self.projection is not None and self.change_set is not None
        if self.outcome_code is AssessmentOutcomeCode.PROJECTION_UPDATED and not has_projection:
            raise ValueError("updated_projection_result_required")
        if self.outcome_code is not AssessmentOutcomeCode.PROJECTION_UPDATED and has_projection:
            raise ValueError("unchanged_projection_result_forbidden")
        return self


class MeasurementToolResult[ToolDataT: BaseModel](_StrictModel):
    schema_version: ContractVersion = "1.0.0"
    status: MeasurementToolStatus
    data: ToolDataT | None = None
    reason_codes: tuple[AssessmentReasonCode, ...] = ()
    evidence_refs: tuple[AssessmentEvidenceRef, ...] = ()
    retryable: bool = False

    @model_validator(mode="after")
    def result_envelope_is_consistent(self) -> MeasurementToolResult[ToolDataT]:
        if self.status is MeasurementToolStatus.SUCCEEDED:
            if self.data is None:
                raise ValueError("measurement_tool_success_data_required")
        else:
            if self.data is not None:
                raise ValueError("measurement_tool_failure_data_forbidden")
            if not self.reason_codes:
                raise ValueError("measurement_tool_failure_reason_required")
        if self.retryable != (self.status is MeasurementToolStatus.RETRYABLE_ERROR):
            raise ValueError("measurement_tool_retryable_status_mismatch")
        if len(self.reason_codes) != len(set(self.reason_codes)):
            raise ValueError("measurement_tool_reason_codes_must_be_unique")
        return self


CollectEvidenceWindowResult = MeasurementToolResult[AssessmentEvidenceWindow]
EstimateAdaptationResult = MeasurementToolResult[AssessmentCandidate]
InspectConsistencyResult = MeasurementToolResult[ConsistencyReport]
PlanEvidenceConstraintResult = MeasurementToolResult[NextEvidenceConstraint]
CommitLevelProjectionResult = MeasurementToolResult[CommitLevelProjectionData]


MEASUREMENT_TOOL_SCHEMAS: dict[MeasurementToolName, tuple[type[BaseModel], type[BaseModel]]] = {
    MeasurementToolName.COLLECT_EVIDENCE_WINDOW: (
        CollectEvidenceWindowInput,
        CollectEvidenceWindowResult,
    ),
    MeasurementToolName.ESTIMATE_ADAPTATION: (
        EstimateAdaptationInput,
        EstimateAdaptationResult,
    ),
    MeasurementToolName.INSPECT_CONSISTENCY: (
        InspectConsistencyInput,
        InspectConsistencyResult,
    ),
    MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT: (
        PlanEvidenceConstraintInput,
        PlanEvidenceConstraintResult,
    ),
    MeasurementToolName.COMMIT_LEVEL_PROJECTION: (
        CommitLevelProjectionInput,
        CommitLevelProjectionResult,
    ),
}
