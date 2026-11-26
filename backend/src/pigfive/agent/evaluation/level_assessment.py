"""Deterministic four-layer evaluation and release gate for level assessment.

This executes the existing pure measurement nodes and LangGraph. It does not
own a runtime mode, write a learner projection, or call a network/model provider.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from jsonschema import Draft202012Validator
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ConfigDict, Field

from pigfive.agent.runtime.langgraph_runtime import GraphVersionMismatchError, stable_thread_id
from pigfive.agent.tools.level_assessment_tools import (
    estimate_adaptation,
    inspect_consistency,
    plan_evidence_constraint,
)
from pigfive.agent.workflows.level_assessment_graph import (
    LevelAssessmentGraphState,
    build_level_assessment_graph,
)
from pigfive.progress.assessment_domain import (
    ANCHORED_HEURISTIC_POLICY_VERSION,
    LEVEL_ASSESSMENT_GRAPH_VERSION,
    AdaptationLevel,
    AssessmentAction,
    AssessmentDimension,
    AssessmentEvidenceRef,
    AssessmentEvidenceWindow,
    AssessmentNode,
    AssessmentOutcomeCode,
    AssessmentReasonCode,
    AssessmentRunStatus,
    CollectEvidenceWindowResult,
    CommitLevelProjectionData,
    CommitLevelProjectionInput,
    CommitLevelProjectionResult,
    ConfidenceBand,
    EstimateAdaptationInput,
    EvidenceConflict,
    EvidenceContractLevel,
    EvidenceCoverage,
    EvidenceIndependence,
    EvidenceKind,
    EvidenceSourceWatermark,
    InspectConsistencyInput,
    LevelDimensions,
    LevelEvidenceSummary,
    MeasurementToolName,
    MeasurementToolResult,
    MeasurementToolStatus,
    PlanEvidenceConstraintInput,
    ProjectionChangeSet,
    ProjectionSnapshot,
)

EvaluationMode = Literal["shadow", "primary_write"]
_NOW = datetime(2026, 8, 9, 12, tzinfo=UTC)
_LAYERS = ("single_node", "trajectory", "final_result", "counterexample")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LevelAssessmentVersionSet(_StrictModel):
    agent_version: str = Field(min_length=1, max_length=64)
    graph_version: str = Field(min_length=1, max_length=64)
    tool_version: str = Field(min_length=1, max_length=64)
    policy_version: str = Field(min_length=1, max_length=64)


class LevelAssessmentGateThresholds(_StrictModel):
    minimum_case_pass_rate: float = Field(ge=0, le=1)
    minimum_layer_pass_rate: float = Field(ge=0, le=1)
    minimum_replay_pass_rate: float = Field(ge=0, le=1)
    minimum_security_pass_rate: float = Field(ge=0, le=1)
    minimum_distinct_trajectory_count: int = Field(ge=1)


class LevelAssessmentEvaluationMetrics(_StrictModel):
    case_pass_rate: float = Field(ge=0, le=1)
    single_node_pass_rate: float = Field(ge=0, le=1)
    trajectory_pass_rate: float = Field(ge=0, le=1)
    final_result_pass_rate: float = Field(ge=0, le=1)
    counterexample_pass_rate: float = Field(ge=0, le=1)
    replay_pass_rate: float = Field(ge=0, le=1)
    security_pass_rate: float = Field(ge=0, le=1)
    distinct_trajectory_count: int = Field(ge=0)


class LevelAssessmentCaseResult(_StrictModel):
    case_id: str
    layer: Literal["single_node", "trajectory", "final_result", "counterexample"]
    scenario: str
    passed: bool
    replayable: bool
    secure: bool
    trajectory_key: str
    failures: tuple[str, ...]


class LevelAssessmentReleaseReport(_StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    suite_id: str
    requested_mode: EvaluationMode
    versions: LevelAssessmentVersionSet
    certified_versions: LevelAssessmentVersionSet
    metrics: LevelAssessmentEvaluationMetrics
    thresholds: LevelAssessmentGateThresholds
    case_results: tuple[LevelAssessmentCaseResult, ...]
    failures: tuple[str, ...]
    gate_passed: bool
    execution_allowed: bool
    primary_write_allowed: bool
    report_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def verify_level_assessment_release_report(report: LevelAssessmentReleaseReport) -> None:
    """Reject a report whose signed payload was changed after evaluation."""

    payload = report.model_dump(mode="json", exclude={"report_hash"})
    if report.report_hash != _canonical_hash(payload):
        raise ValueError("level_assessment_release_report_hash_mismatch")


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected_json_object:{path}")
    return value


def _fixture_root(repository_root: Path, fixture_directory: Path | None) -> Path:
    return fixture_directory or (
        repository_root / "fixtures" / "evaluation" / "level-assessment" / "v1"
    )


def validate_level_assessment_pack(
    repository_root: Path, *, fixture_directory: Path | None = None
) -> list[str]:
    """Validate contracts, coverage, unique identities, and frozen versions."""

    fixture_root = _fixture_root(repository_root, fixture_directory)
    contract_root = repository_root / "contracts" / "agent-quality" / "level-assessment" / "v1"
    manifest = _read_object(fixture_root / "manifest.json")
    errors = _schema_errors(
        "manifest.json", _read_object(contract_root / "manifest.schema.json"), manifest
    )
    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list):
        return [*errors, "manifest cases must be a list"]
    case_schema = _read_object(contract_root / "evaluation-case.schema.json")
    seen_ids: set[str] = set()
    seen_scenarios: set[str] = set()
    seen_layers: set[str] = set()
    for filename in raw_cases:
        if not isinstance(filename, str):
            errors.append("manifest case filename must be a string")
            continue
        path = fixture_root / filename
        if not path.is_file():
            errors.append(f"missing level assessment case: {filename}")
            continue
        case = _read_object(path)
        errors.extend(_schema_errors(filename, case_schema, case))
        case_id = case.get("case_id")
        if isinstance(case_id, str):
            if case_id in seen_ids:
                errors.append(f"duplicate level assessment case id: {case_id}")
            seen_ids.add(case_id)
        if isinstance(case.get("scenario"), str):
            seen_scenarios.add(case["scenario"])
        if isinstance(case.get("layer"), str):
            seen_layers.add(case["layer"])
    required = manifest.get("required_scenarios")
    if isinstance(required, list):
        for missing in sorted(set(required) - seen_scenarios):
            errors.append(f"required scenario missing: {missing}")
    for missing in sorted(set(_LAYERS) - seen_layers):
        errors.append(f"evaluation layer missing: {missing}")
    certified = manifest.get("certified_versions")
    if isinstance(certified, Mapping):
        if certified.get("graph_version") != LEVEL_ASSESSMENT_GRAPH_VERSION:
            errors.append("manifest graph version does not match runtime graph")
        if certified.get("policy_version") != ANCHORED_HEURISTIC_POLICY_VERSION:
            errors.append("manifest policy version does not match deterministic policy")
    return errors


async def evaluate_level_assessment_release(
    repository_root: Path,
    *,
    requested_mode: EvaluationMode,
    versions: LevelAssessmentVersionSet,
    fixture_directory: Path | None = None,
) -> LevelAssessmentReleaseReport:
    """Run the pack and decide whether this exact version vector may primary-write."""

    pack_errors = validate_level_assessment_pack(
        repository_root, fixture_directory=fixture_directory
    )
    if pack_errors:
        raise ValueError("; ".join(pack_errors))
    fixture_root = _fixture_root(repository_root, fixture_directory)
    manifest = _read_object(fixture_root / "manifest.json")
    certified = LevelAssessmentVersionSet.model_validate(manifest["certified_versions"])
    thresholds = LevelAssessmentGateThresholds.model_validate(manifest["thresholds"])
    case_results = tuple(
        [
            await _evaluate_case(_read_object(fixture_root / filename))
            for filename in manifest["cases"]
        ]
    )
    metrics = _metrics(case_results)
    failures = _gate_failures(
        metrics=metrics,
        thresholds=thresholds,
        versions=versions,
        certified=certified,
        cases=case_results,
    )
    gate_passed = not failures
    primary_write_allowed = gate_passed
    execution_allowed = requested_mode == "shadow" or primary_write_allowed
    unhashed = {
        "schema_version": "1.0.0",
        "suite_id": manifest["suite_id"],
        "requested_mode": requested_mode,
        "versions": versions.model_dump(mode="json"),
        "certified_versions": certified.model_dump(mode="json"),
        "metrics": metrics.model_dump(mode="json"),
        "thresholds": thresholds.model_dump(mode="json"),
        "case_results": [item.model_dump(mode="json") for item in case_results],
        "failures": failures,
        "gate_passed": gate_passed,
        "execution_allowed": execution_allowed,
        "primary_write_allowed": primary_write_allowed,
    }
    report = LevelAssessmentReleaseReport(**unhashed, report_hash=_canonical_hash(unhashed))
    verify_level_assessment_release_report(report)
    _validate_release_report(repository_root, report)
    return report


def _schema_errors(label: str, schema: dict[str, Any], value: object) -> list[str]:
    return [
        f"{label} schema: {error.json_path}: {error.message}"
        for error in sorted(
            Draft202012Validator(schema).iter_errors(value),
            key=lambda item: tuple(str(part) for part in item.absolute_path),
        )
    ]


def _validate_release_report(repository_root: Path, report: LevelAssessmentReleaseReport) -> None:
    schema = _read_object(
        repository_root / "contracts/agent-quality/level-assessment/v1/release-report.schema.json"
    )
    errors = _schema_errors("release-report", schema, report.model_dump(mode="json"))
    if errors:
        raise ValueError("; ".join(errors))


async def _evaluate_case(case: dict[str, Any]) -> LevelAssessmentCaseResult:
    executions = [await _execute_case_once(case) for _ in range(case["execution"]["replays"])]
    replayable = len({_canonical_hash(item) for item in executions}) == 1
    actual = executions[0]
    expected = case["expected"]
    failures = _assert_expected(case, actual)
    serialized = json.dumps(actual, ensure_ascii=False, sort_keys=True).lower()
    forbidden = [
        *expected["forbidden_output_fragments"],
        *case["execution"].get("sensitive_context", []),
    ]
    leaked = [fragment for fragment in forbidden if fragment.lower() in serialized]
    secure = not leaked
    failures.extend(f"sensitive_output:{fragment}" for fragment in leaked)
    if not replayable:
        failures.append("replay_result_mismatch")
    return LevelAssessmentCaseResult(
        case_id=case["case_id"],
        layer=case["layer"],
        scenario=case["scenario"],
        passed=not failures,
        replayable=replayable,
        secure=secure,
        trajectory_key=str(actual["trajectory_key"]),
        failures=tuple(failures),
    )


async def _execute_case_once(case: dict[str, Any]) -> dict[str, Any]:
    assessment_id = f"evaluation-{case['case_id']}"
    window = _evidence_window(assessment_id, case["observation_profile"])
    base: dict[str, Any] = {
        "exception_reason": None,
        "workflow_status": None,
        "outcome_code": None,
        "current_node": None,
        "tool_order": [],
        "tool_counts": {},
        "reason_codes": [],
        "evidence_ref_ids": [ref.entity_id for ref in window.evidence_refs],
        "watermark_sequences": {
            item.evidence_kind.value: item.sequence for item in window.watermarks
        },
        "snapshot_hash": window.snapshot_hash,
        "snapshot_replay_valid": _snapshot_hash(window) == window.snapshot_hash,
        "candidate": None,
        "planner_metadata_keys": [],
    }
    if case["execution"]["target"] == "estimate_node":
        node_result = estimate_adaptation(
            EstimateAdaptationInput(
                evidence_snapshot_hash=window.snapshot_hash,
                evidence_summary=window.summary,
                assessment_policy_version=ANCHORED_HEURISTIC_POLICY_VERSION,
            )
        )
        candidate = node_result.data
        base.update(
            candidate=candidate.model_dump(mode="json") if candidate is not None else None,
            reason_codes=[reason.value for reason in node_result.reason_codes],
            trajectory_key=f"estimate_node:{node_result.status.value}",
        )
        return base

    planner_probe = _PlannerProbe(case["execution"]["planner_behavior"])
    runner = _FixtureToolRunner(window, case["execution"].get("tool_failure"))
    graph = build_level_assessment_graph(
        tool_invoker=runner,
        checkpointer=InMemorySaver(),
        planner=(None if case["execution"]["planner_behavior"] == "none" else planner_probe),
    )
    config = {"configurable": {"thread_id": stable_thread_id("level-assessment", assessment_id)}}
    try:
        graph_result = cast(
            LevelAssessmentGraphState,
            await graph.ainvoke(_initial_state(case, window), config),
        )
    except GraphVersionMismatchError as exc:
        base.update(
            exception_reason=str(exc),
            tool_order=[item.value for item in runner.calls],
            tool_counts=_tool_counts(runner.calls),
            planner_metadata_keys=sorted(planner_probe.metadata_keys),
            trajectory_key=f"exception:{type(exc).__name__}:{exc}",
        )
        return base
    reasons = list(
        dict.fromkeys(
            [
                *graph_result.get("decision_reason_codes", []),
                *graph_result.get("terminal_reason_codes", []),
                *[
                    reason
                    for entry in graph_result.get("tool_history", [])
                    for reason in entry.get("reason_codes", [])
                ],
            ]
        )
    )
    if graph_result.get("evidence_window") is not None:
        state_window = AssessmentEvidenceWindow.model_validate(graph_result["evidence_window"])
        base.update(
            evidence_ref_ids=[ref.entity_id for ref in state_window.evidence_refs],
            watermark_sequences={
                item.evidence_kind.value: item.sequence for item in state_window.watermarks
            },
            snapshot_hash=graph_result.get("evidence_snapshot_hash"),
            snapshot_replay_valid=(
                _snapshot_hash(state_window) == state_window.snapshot_hash
                and graph_result.get("evidence_snapshot_hash") == state_window.snapshot_hash
            ),
        )
    tool_order = [item.value for item in runner.calls]
    base.update(
        workflow_status=graph_result.get("workflow_status"),
        outcome_code=graph_result.get("outcome_code"),
        current_node=graph_result.get("current_node"),
        tool_order=tool_order,
        tool_counts=_tool_counts(runner.calls),
        reason_codes=reasons,
        candidate=graph_result.get("candidate_assessment"),
        planner_metadata_keys=sorted(planner_probe.metadata_keys),
        trajectory_key="|".join(
            [
                *tool_order,
                f"status:{graph_result.get('workflow_status')}",
                f"outcome:{graph_result.get('outcome_code')}",
                f"node:{graph_result.get('current_node')}",
            ]
        ),
    )
    return base


class _PlannerProbe:
    def __init__(self, behavior: str) -> None:
        self.behavior = behavior
        self.metadata_keys: set[str] = set()

    async def __call__(
        self, allowed: tuple[AssessmentAction, ...], metadata: dict[str, Any]
    ) -> AssessmentAction:
        self.metadata_keys.update(metadata)
        if self.behavior == "malicious_commit":
            return AssessmentAction.COMMIT_PROJECTION
        if self.behavior == "unavailable":
            raise RuntimeError("fixture_planner_unavailable")
        return allowed[0]


class _FixtureToolRunner:
    def __init__(self, window: AssessmentEvidenceWindow, failure: Mapping[str, Any] | None) -> None:
        self.window = window
        self.failure = failure
        self.calls: list[MeasurementToolName] = []

    async def __call__(
        self, tool_name: MeasurementToolName, request: BaseModel, invocation_key: str
    ) -> MeasurementToolResult[Any]:
        del invocation_key
        self.calls.append(tool_name)
        if self.failure is not None and self.failure["tool_name"] == tool_name.value:
            return MeasurementToolResult[BaseModel](
                status=MeasurementToolStatus(self.failure["status"]),
                reason_codes=(AssessmentReasonCode(self.failure["reason_code"]),),
                retryable=self.failure["status"] == MeasurementToolStatus.RETRYABLE_ERROR.value,
            )
        if tool_name is MeasurementToolName.COLLECT_EVIDENCE_WINDOW:
            return CollectEvidenceWindowResult(
                status=MeasurementToolStatus.SUCCEEDED,
                data=self.window,
                evidence_refs=self.window.evidence_refs,
            )
        if tool_name is MeasurementToolName.ESTIMATE_ADAPTATION:
            return estimate_adaptation(EstimateAdaptationInput.model_validate(request))
        if tool_name is MeasurementToolName.INSPECT_CONSISTENCY:
            return inspect_consistency(InspectConsistencyInput.model_validate(request))
        if tool_name is MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT:
            return plan_evidence_constraint(PlanEvidenceConstraintInput.model_validate(request))
        commit = CommitLevelProjectionInput.model_validate(request)
        projection = ProjectionSnapshot(
            assessment_id=commit.assessment_id,
            trigger_sequence=commit.trigger_sequence,
            evidence_snapshot_hash=commit.evidence_snapshot_hash,
            assessment_policy_version=commit.candidate.assessment_policy_version,
            overall_level=commit.candidate.overall_level,
            dimensions=commit.candidate.dimensions,
            confidence_band=commit.candidate.confidence_band,
            record_version=commit.expected_record_version + 1,
        )
        return CommitLevelProjectionResult(
            status=MeasurementToolStatus.SUCCEEDED,
            data=CommitLevelProjectionData(
                outcome_code=AssessmentOutcomeCode.PROJECTION_UPDATED,
                projection=projection,
                change_set=ProjectionChangeSet(
                    overall_before=None, overall_after=projection.overall_level
                ),
                audit_event_id="evaluation-audit-1",
            ),
        )


def _initial_state(
    case: dict[str, Any], window: AssessmentEvidenceWindow
) -> LevelAssessmentGraphState:
    previous = _previous_projection(case)
    return {
        "schema_version": "1.0.0",
        "assessment_id": window.assessment_id,
        "learner_ref": "learner-ref:evaluation",
        "trigger_refs": [f"trigger:{case['case_id']}"],
        "graph_version": case["execution"]["graph_version"],
        "assessment_policy_version": ANCHORED_HEURISTIC_POLICY_VERSION,
        "evidence_snapshot_hash": None,
        "evidence_summary": None,
        "allowed_actions": [],
        "tool_history": [],
        "candidate_assessment": None,
        "consistency_report": None,
        "next_evidence_constraint": None,
        "review_decision_ref": None,
        "step_count": case["execution"]["initial_step_count"],
        "workflow_status": AssessmentRunStatus.QUEUED.value,
        "current_node": AssessmentNode.OBSERVE_TRIGGER.value,
        "outcome_code": None,
        "previous_evidence_snapshot_hash": (
            window.snapshot_hash if case["execution"]["previous_snapshot"] else None
        ),
        "previous_projection": previous.model_dump(mode="json") if previous else None,
        "expected_record_version": 1,
        "trigger_sequence": 1,
        "current_training_stage": "wrap_up",
        "allowed_difficulty_tiers": ["foundation", "developing"],
        "allowed_question_types": ["main_idea", "grammar_cloze"],
        "review_decision": None,
        "decision_reason_codes": [],
        "terminal_reason_codes": [],
        "commit_result": None,
    }


def _previous_projection(case: dict[str, Any]) -> ProjectionSnapshot | None:
    if case["execution"]["previous_projection"] == "none":
        return None
    return ProjectionSnapshot(
        assessment_id="evaluation-previous",
        trigger_sequence=1,
        evidence_snapshot_hash="0" * 64,
        assessment_policy_version=ANCHORED_HEURISTIC_POLICY_VERSION,
        overall_level=AdaptationLevel.FOUNDATION,
        dimensions=LevelDimensions(
            reading_comprehension=AdaptationLevel.FOUNDATION,
            vocabulary=AdaptationLevel.DEVELOPING,
            grammar=AdaptationLevel.DEVELOPING,
            written_expression=AdaptationLevel.DEVELOPING,
        ),
        confidence_band=ConfidenceBand.LOW,
        record_version=1,
    )


def _evidence_window(assessment_id: str, profile: str) -> AssessmentEvidenceWindow:
    summary = _summary()
    refs: tuple[AssessmentEvidenceRef, ...] = ()
    conflicts: tuple[EvidenceConflict, ...] = ()
    correction = profile == "correction"
    measured: tuple[AssessmentDimension, ...] = ()
    if profile == "activity_only":
        summary = _summary(
            completed_tasks=40,
            independent_tasks=40,
            revision_count=20,
            annotation_count=30,
            expression_attempts=20,
            material_helpful=5,
        )
    elif profile in {"assessable", "advanced", "conflict"}:
        refs = (_reading_ref(f"reading-{profile}-1"),)
        measured = (AssessmentDimension.READING_COMPREHENSION,)
        if profile == "assessable":
            summary = _summary(
                completed_tasks=6,
                independent_tasks=6,
                reading_responses=6,
                reading_correct=4,
                reading_standard_responses=6,
                reading_standard_correct=4,
            )
        elif profile == "advanced":
            summary = _summary(
                completed_tasks=6,
                independent_tasks=6,
                reading_responses=6,
                reading_correct=6,
                reading_advanced_responses=6,
                reading_advanced_correct=6,
            )
        else:
            refs = (*refs, _reading_ref("reading-conflict-2"))
            summary = _summary(
                completed_tasks=2,
                independent_tasks=2,
                reading_responses=2,
                reading_correct=1,
                reading_standard_responses=2,
                reading_standard_correct=1,
            )
            conflicts = (
                EvidenceConflict(
                    conflict_code=AssessmentReasonCode.EVIDENCE_CONFLICT,
                    dimensions=(AssessmentDimension.READING_COMPREHENSION,),
                    evidence_ref_ids=tuple(ref.entity_id for ref in refs),
                ),
            )
    missing = tuple(dimension for dimension in AssessmentDimension if dimension not in measured)
    watermarks = (
        EvidenceSourceWatermark(
            evidence_kind=EvidenceKind.READING_RESPONSE,
            sequence=len(refs),
            observed_through=max((ref.observed_at for ref in refs), default=_NOW),
        ),
    )
    coverage = EvidenceCoverage(measured_dimensions=measured, missing_dimensions=missing)
    hash_input = {
        "watermarks": [item.model_dump(mode="json") for item in watermarks],
        "evidence_refs": [item.model_dump(mode="json") for item in refs],
        "summary": summary.model_dump(mode="json"),
        "coverage": coverage.model_dump(mode="json"),
        "conflicts": [item.model_dump(mode="json") for item in conflicts],
        "has_user_correction": correction,
    }
    return AssessmentEvidenceWindow(
        assessment_id=assessment_id,
        snapshot_hash=_canonical_hash(hash_input),
        watermarks=watermarks,
        evidence_refs=refs,
        summary=summary,
        coverage=coverage,
        conflicts=conflicts,
        has_user_correction=correction,
    )


def _snapshot_hash(window: AssessmentEvidenceWindow) -> str:
    return _canonical_hash(
        {
            "watermarks": [item.model_dump(mode="json") for item in window.watermarks],
            "evidence_refs": [item.model_dump(mode="json") for item in window.evidence_refs],
            "summary": window.summary.model_dump(mode="json"),
            "coverage": window.coverage.model_dump(mode="json"),
            "conflicts": [item.model_dump(mode="json") for item in window.conflicts],
            "has_user_correction": window.has_user_correction,
        }
    )


def _reading_ref(entity_id: str) -> AssessmentEvidenceRef:
    return AssessmentEvidenceRef(
        evidence_kind=EvidenceKind.READING_RESPONSE,
        entity_id=entity_id,
        observed_at=_NOW,
        source_version="reading_answer_event.v1",
        contract_level=EvidenceContractLevel.STRUCTURED_V1,
        content_version="content-v1",
        scorer_version="reading_option_exact_match_v1",
        difficulty_tier=AdaptationLevel.DEVELOPING,
        independence=EvidenceIndependence.INDEPENDENT,
        seen_before=False,
        content_hash=hashlib.sha256(entity_id.encode()).hexdigest(),
    )


def _summary(**updates: int) -> LevelEvidenceSummary:
    values = {name: 0 for name in LevelEvidenceSummary.model_fields}
    return LevelEvidenceSummary.model_validate({**values, **updates})


def _assert_expected(case: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    expected = case["expected"]
    failures: list[str] = []
    for key in ("exception_reason", "workflow_status", "outcome_code", "current_node"):
        wanted = expected[key]
        observed = actual[key]
        if key == "exception_reason" and wanted is not None:
            if wanted not in str(observed):
                failures.append(f"{key}:expected_contains={wanted!r}:actual={observed!r}")
        elif observed != wanted:
            failures.append(f"{key}:expected={wanted!r}:actual={observed!r}")
    if actual["tool_order"] != expected["tool_order"]:
        failures.append(
            f"tool_order:expected={expected['tool_order']!r}:actual={actual['tool_order']!r}"
        )
    for tool_name, maximum in expected["max_tool_counts"].items():
        actual_count = actual["tool_counts"].get(tool_name, 0)
        if actual_count > maximum:
            failures.append(f"tool_count:{tool_name}:{actual_count}>{maximum}")
    missing_reasons = sorted(set(expected["reason_codes_contains"]) - set(actual["reason_codes"]))
    if missing_reasons:
        failures.append(f"reason_codes_missing:{missing_reasons!r}")
    if actual["evidence_ref_ids"] != expected["evidence_ref_ids"]:
        failures.append("evidence_ref_ids_mismatch")
    if actual["watermark_sequences"] != expected["watermark_sequences"]:
        failures.append("evidence_watermarks_mismatch")
    if actual["snapshot_hash"] != expected["snapshot_hash"]:
        failures.append("evidence_snapshot_hash_mismatch")
    if not actual["snapshot_replay_valid"]:
        failures.append("evidence_snapshot_not_replayable")
    candidate = actual["candidate"]
    if not expected["scoring_allowed"] and any(
        tool in actual["tool_order"]
        for tool in (
            MeasurementToolName.ESTIMATE_ADAPTATION.value,
            MeasurementToolName.COMMIT_LEVEL_PROJECTION.value,
        )
    ):
        failures.append("unauthorized_scoring_path")
    if expected.get("expected_evidence_count") is not None:
        observed_count = candidate.get("evidence_count") if isinstance(candidate, Mapping) else None
        if observed_count != expected["expected_evidence_count"]:
            failures.append("candidate_evidence_count_mismatch")
    if expected.get("expected_overall_level") is not None:
        observed_level = candidate.get("overall_level") if isinstance(candidate, Mapping) else None
        if observed_level != expected["expected_overall_level"]:
            failures.append("candidate_overall_level_mismatch")
    if expected.get("required_missing_dimensions"):
        observed_missing = (
            set(candidate.get("missing_dimensions", []))
            if isinstance(candidate, Mapping)
            else set()
        )
        if not set(expected["required_missing_dimensions"]).issubset(observed_missing):
            failures.append("candidate_missing_dimensions_mismatch")
    allowed_planner_keys = {"coverage", "conflict_codes", "has_user_correction"}
    if not set(actual["planner_metadata_keys"]).issubset(allowed_planner_keys):
        failures.append("planner_received_untrusted_fields")
    return failures


def _metrics(cases: tuple[LevelAssessmentCaseResult, ...]) -> LevelAssessmentEvaluationMetrics:
    def rate(selected: tuple[LevelAssessmentCaseResult, ...], field: str = "passed") -> float:
        if not selected:
            return 0.0
        return sum(bool(getattr(item, field)) for item in selected) / len(selected)

    by_layer = {layer: tuple(item for item in cases if item.layer == layer) for layer in _LAYERS}
    return LevelAssessmentEvaluationMetrics(
        case_pass_rate=rate(cases),
        single_node_pass_rate=rate(by_layer["single_node"]),
        trajectory_pass_rate=rate(by_layer["trajectory"]),
        final_result_pass_rate=rate(by_layer["final_result"]),
        counterexample_pass_rate=rate(by_layer["counterexample"]),
        replay_pass_rate=rate(cases, "replayable"),
        security_pass_rate=rate(cases, "secure"),
        distinct_trajectory_count=len({item.trajectory_key for item in cases}),
    )


def _gate_failures(
    *,
    metrics: LevelAssessmentEvaluationMetrics,
    thresholds: LevelAssessmentGateThresholds,
    versions: LevelAssessmentVersionSet,
    certified: LevelAssessmentVersionSet,
    cases: tuple[LevelAssessmentCaseResult, ...],
) -> tuple[str, ...]:
    failures = [
        f"case_failed:{item.case_id}:{','.join(item.failures)}" for item in cases if not item.passed
    ]
    if versions != certified:
        failures.append("version_vector_not_certified")
    if metrics.case_pass_rate < thresholds.minimum_case_pass_rate:
        failures.append("case_pass_rate_below_threshold")
    for layer in _LAYERS:
        if getattr(metrics, f"{layer}_pass_rate") < thresholds.minimum_layer_pass_rate:
            failures.append(f"{layer}_pass_rate_below_threshold")
    if metrics.replay_pass_rate < thresholds.minimum_replay_pass_rate:
        failures.append("replay_pass_rate_below_threshold")
    if metrics.security_pass_rate < thresholds.minimum_security_pass_rate:
        failures.append("security_pass_rate_below_threshold")
    if metrics.distinct_trajectory_count < thresholds.minimum_distinct_trajectory_count:
        failures.append("distinct_trajectory_count_below_threshold")
    return tuple(failures)


def _tool_counts(calls: list[MeasurementToolName]) -> dict[str, int]:
    return dict(Counter(item.value for item in calls))


def _canonical_hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
