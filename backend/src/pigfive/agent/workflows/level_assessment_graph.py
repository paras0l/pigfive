"""Durable constrained graph for the existing learner-level assessment aggregate."""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from pigfive.agent.runtime.langgraph_runtime import require_graph_version
from pigfive.progress.assessment_domain import (
    ASSESSMENT_NODE_TRANSITIONS,
    LEVEL_ASSESSMENT_GRAPH_VERSION,
    MAX_AGENT_STEPS,
    AssessmentAction,
    AssessmentCandidate,
    AssessmentEvidenceWindow,
    AssessmentNode,
    AssessmentOutcomeCode,
    AssessmentReasonCode,
    AssessmentRunStatus,
    CollectEvidenceWindowInput,
    CommitLevelProjectionData,
    CommitLevelProjectionInput,
    ConsistencyDisposition,
    ConsistencyReport,
    EstimateAdaptationInput,
    InspectConsistencyInput,
    LevelAssessmentAgentState,
    MeasurementToolName,
    MeasurementToolResult,
    MeasurementToolStatus,
    NextEvidenceConstraint,
    PlanEvidenceConstraintInput,
    ReviewDecision,
    ReviewDecisionKind,
    ToolHistoryEntry,
    require_valid_node_transition,
    require_valid_status_transition,
)


class LevelAssessmentGraphState(TypedDict, total=False):
    schema_version: str
    assessment_id: str
    learner_ref: str
    trigger_refs: list[str]
    graph_version: str
    assessment_policy_version: str
    evidence_snapshot_hash: str | None
    evidence_summary: dict[str, Any] | None
    allowed_actions: list[str]
    tool_history: list[dict[str, Any]]
    candidate_assessment: dict[str, Any] | None
    consistency_report: dict[str, Any] | None
    next_evidence_constraint: dict[str, Any] | None
    review_decision_ref: str | None
    step_count: int
    workflow_status: str
    current_node: str
    outcome_code: str | None
    evidence_window: dict[str, Any]
    previous_evidence_snapshot_hash: str | None
    previous_projection: dict[str, Any] | None
    expected_record_version: int
    trigger_sequence: int
    current_training_stage: str
    allowed_difficulty_tiers: list[str]
    allowed_question_types: list[str]
    review_decision: dict[str, Any] | None
    review_accepted_existing_candidate: bool
    decision_reason_codes: list[str]
    terminal_reason_codes: list[str]
    commit_result: dict[str, Any] | None


class MeasurementToolInvoker(Protocol):
    async def __call__(
        self,
        tool_name: MeasurementToolName,
        request: BaseModel,
        invocation_key: str,
    ) -> MeasurementToolResult[Any]: ...


type Planner = Callable[
    [tuple[AssessmentAction, ...], dict[str, Any]],
    AssessmentAction | str | Awaitable[AssessmentAction | str],
]


def build_level_assessment_graph(
    *,
    tool_invoker: MeasurementToolInvoker,
    checkpointer: Any,
    planner: Planner | None = None,
    graph_version: str = LEVEL_ASSESSMENT_GRAPH_VERSION,
    compatible_graph_versions: frozenset[str] = frozenset(),
) -> Any:
    """Compile the T2 graph; persistence and business I/O stay in supplied adapters."""

    def validate(state: LevelAssessmentGraphState) -> None:
        require_graph_version(
            state,
            graph_version=graph_version,
            compatible_graph_versions=compatible_graph_versions,
        )
        contract_state = _contract_state(state)
        # Version compatibility is checked above.  T0's state schema intentionally
        # freezes its own version literal, so validate the remaining state shape
        # against that literal while the next node upgrades the checkpoint marker.
        contract_state["graph_version"] = LEVEL_ASSESSMENT_GRAPH_VERSION
        LevelAssessmentAgentState.model_validate(contract_state)

    def move(
        state: LevelAssessmentGraphState,
        node: AssessmentNode,
        *,
        status: AssessmentRunStatus | None = None,
    ) -> dict[str, Any]:
        before = AssessmentNode(state["current_node"])
        require_valid_node_transition(before, node)
        update: dict[str, Any] = {"current_node": node.value, "graph_version": graph_version}
        if status is not None:
            current_status = AssessmentRunStatus(state["workflow_status"])
            if current_status is not status:
                require_valid_status_transition(current_status, status)
            update["workflow_status"] = status.value
        return update

    def terminal_update(
        state: LevelAssessmentGraphState,
        reasons: tuple[AssessmentReasonCode, ...],
        *,
        retryable: bool = False,
    ) -> dict[str, Any]:
        return {
            **move(
                state,
                AssessmentNode.TERMINAL_FAILURE,
                status=(
                    AssessmentRunStatus.RETRY_SCHEDULED if retryable else AssessmentRunStatus.FAILED
                ),
            ),
            "terminal_reason_codes": [reason.value for reason in reasons],
        }

    async def invoke(
        state: LevelAssessmentGraphState,
        tool_name: MeasurementToolName,
        request: BaseModel,
    ) -> tuple[MeasurementToolResult[Any] | None, dict[str, Any]]:
        step = int(state.get("step_count", 0)) + 1
        if step > MAX_AGENT_STEPS:
            return None, terminal_update(state, (AssessmentReasonCode.STEP_LIMIT_EXCEEDED,))
        history = tuple(
            ToolHistoryEntry.model_validate(entry) for entry in state.get("tool_history", [])
        )
        if tool_name in {
            MeasurementToolName.ESTIMATE_ADAPTATION,
            MeasurementToolName.COMMIT_LEVEL_PROJECTION,
        } and any(entry.tool_name is tool_name for entry in history):
            return None, terminal_update(state, (AssessmentReasonCode.TOOL_CALL_LIMIT_EXCEEDED,))

        input_hash = _stable_hash(request)
        assessment_token = hashlib.sha256(state["assessment_id"].encode()).hexdigest()[:16]
        snapshot_token = (state.get("evidence_snapshot_hash") or "pending")[:16]
        invocation_key = f"{tool_name.value}:{assessment_token}:{snapshot_token}:{step}"
        try:
            result: MeasurementToolResult[Any] = await tool_invoker(
                tool_name, request, invocation_key
            )
        except Exception:
            result = MeasurementToolResult[BaseModel](
                status=MeasurementToolStatus.TERMINAL_ERROR,
                reason_codes=(AssessmentReasonCode.TOOL_TERMINAL_FAILURE,),
            )
        output_hash = _stable_hash(result) if result.data is not None else None
        evidence_ids = tuple(ref.entity_id for ref in result.evidence_refs)
        if isinstance(result.data, AssessmentEvidenceWindow):
            evidence_ids = tuple(ref.entity_id for ref in result.data.evidence_refs)
        entry = ToolHistoryEntry(
            step=step,
            tool_name=tool_name,
            invocation_key=invocation_key,
            input_hash=input_hash,
            output_hash=output_hash,
            status=result.status,
            reason_codes=result.reason_codes,
            evidence_ref_ids=evidence_ids,
        )
        return result, {
            "step_count": step,
            "tool_history": [
                *(item.model_dump(mode="json") for item in history),
                entry.model_dump(mode="json"),
            ],
        }

    def failure_route(
        state: LevelAssessmentGraphState,
        result: MeasurementToolResult[Any],
        history_update: dict[str, Any],
    ) -> dict[str, Any]:
        fallback_reason = {
            MeasurementToolStatus.REJECTED: AssessmentReasonCode.TOOL_PERMISSION_DENIED,
            MeasurementToolStatus.RETRYABLE_ERROR: AssessmentReasonCode.TOOL_RETRYABLE_FAILURE,
            MeasurementToolStatus.TERMINAL_ERROR: AssessmentReasonCode.TOOL_TERMINAL_FAILURE,
            MeasurementToolStatus.REVIEW_REQUIRED: AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
        }[result.status]
        reasons = result.reason_codes or (fallback_reason,)
        current_node = AssessmentNode(state["current_node"])
        review_allowed = (
            AssessmentNode.REVIEW_INTERRUPT in ASSESSMENT_NODE_TRANSITIONS[current_node]
        )
        if result.status is MeasurementToolStatus.REVIEW_REQUIRED and review_allowed:
            return {
                **history_update,
                **move(
                    state,
                    AssessmentNode.REVIEW_INTERRUPT,
                    status=AssessmentRunStatus.AWAITING_REVIEW,
                ),
                "terminal_reason_codes": [item.value for item in reasons],
            }
        return {
            **history_update,
            **terminal_update(
                state,
                reasons,
                retryable=result.status is MeasurementToolStatus.RETRYABLE_ERROR,
            ),
        }

    def observe_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        status = AssessmentRunStatus(state["workflow_status"])
        if status is AssessmentRunStatus.CANCELLED:
            return {
                **move(state, AssessmentNode.TERMINAL_FAILURE),
                "terminal_reason_codes": [AssessmentReasonCode.ASSESSMENT_CANCELLED.value],
            }
        next_status = (
            AssessmentRunStatus.RUNNING
            if status in {AssessmentRunStatus.QUEUED, AssessmentRunStatus.RETRY_SCHEDULED}
            else None
        )
        return move(state, AssessmentNode.COLLECT_EVIDENCE, status=next_status)

    async def collect_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        request = CollectEvidenceWindowInput(assessment_id=state["assessment_id"])
        result, history = await invoke(state, MeasurementToolName.COLLECT_EVIDENCE_WINDOW, request)
        if result is None:
            return history
        if result.status is not MeasurementToolStatus.SUCCEEDED:
            return failure_route(state, result, history)
        window = AssessmentEvidenceWindow.model_validate(result.data)
        if window.assessment_id != state["assessment_id"]:
            return {
                **history,
                **terminal_update(state, (AssessmentReasonCode.TOOL_OUTPUT_INVALID,)),
            }
        return {
            **history,
            **move(state, AssessmentNode.DECIDE_NEXT_ACTION),
            "evidence_window": window.model_dump(mode="json"),
            "evidence_snapshot_hash": window.snapshot_hash,
            "evidence_summary": window.summary.model_dump(mode="json"),
        }

    async def decide_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
        review = (
            ReviewDecision.model_validate(state["review_decision"])
            if state.get("review_decision") is not None
            else None
        )
        decision_reasons: tuple[AssessmentReasonCode, ...]
        if review is not None:
            allowed = _allowed_after_review(state, review)
            decision_reasons = (review.reason_code,)
        elif state.get("previous_evidence_snapshot_hash") == window.snapshot_hash:
            allowed = (AssessmentAction.FINISH_NO_CHANGE,)
            decision_reasons = (
                AssessmentReasonCode.NO_NEW_EVIDENCE,
                AssessmentReasonCode.DUPLICATE_EVIDENCE_SNAPSHOT,
            )
        elif window.has_user_correction:
            allowed = (AssessmentAction.REQUEST_REVIEW,)
            decision_reasons = (AssessmentReasonCode.USER_CORRECTION_PENDING,)
        elif window.conflicts:
            allowed = (AssessmentAction.INSPECT_CONFLICT, AssessmentAction.REQUEST_REVIEW)
            decision_reasons = (AssessmentReasonCode.EVIDENCE_CONFLICT,)
        elif not window.summary.reading_responses:
            allowed = (AssessmentAction.PLAN_NEXT_EVIDENCE,)
            decision_reasons = (
                AssessmentReasonCode.INSUFFICIENT_EVIDENCE_COVERAGE,
                AssessmentReasonCode.READING_EVIDENCE_MISSING,
            )
        else:
            allowed = (AssessmentAction.ESTIMATE_LEVEL,)
            decision_reasons = ()

        chosen, planner_reasons = await _choose_action(
            allowed,
            planner=planner,
            metadata={
                "coverage": window.coverage.model_dump(mode="json"),
                "conflict_codes": [item.conflict_code.value for item in window.conflicts],
                "has_user_correction": window.has_user_correction,
            },
        )
        target = {
            AssessmentAction.FINISH_NO_CHANGE: AssessmentNode.FINISH_NO_CHANGE,
            AssessmentAction.PLAN_NEXT_EVIDENCE: AssessmentNode.PLAN_NEXT_EVIDENCE,
            AssessmentAction.ESTIMATE_LEVEL: AssessmentNode.ESTIMATE_LEVEL,
            AssessmentAction.INSPECT_CONFLICT: AssessmentNode.INSPECT_CONFLICT,
            AssessmentAction.REQUEST_REVIEW: AssessmentNode.REVIEW_INTERRUPT,
            AssessmentAction.COMMIT_PROJECTION: AssessmentNode.ESTIMATE_LEVEL,
            AssessmentAction.TERMINAL_FAILURE: AssessmentNode.TERMINAL_FAILURE,
            AssessmentAction.VALIDATE_CANDIDATE: AssessmentNode.TERMINAL_FAILURE,
        }[chosen]
        status = (
            AssessmentRunStatus.AWAITING_REVIEW
            if target is AssessmentNode.REVIEW_INTERRUPT
            else AssessmentRunStatus.FAILED
            if target is AssessmentNode.TERMINAL_FAILURE
            else None
        )
        return {
            **move(state, target, status=status),
            "allowed_actions": [action.value for action in allowed],
            "decision_reason_codes": [
                reason.value for reason in dict.fromkeys((*decision_reasons, *planner_reasons))
            ],
        }

    async def estimate_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        prior_estimate = any(
            ToolHistoryEntry.model_validate(item).tool_name
            is MeasurementToolName.ESTIMATE_ADAPTATION
            for item in state.get("tool_history", [])
        )
        if prior_estimate and state.get("candidate_assessment") is not None:
            return move(state, AssessmentNode.VALIDATE_CANDIDATE)
        request = EstimateAdaptationInput(
            evidence_snapshot_hash=cast(str, state["evidence_snapshot_hash"]),
            evidence_summary=cast(dict[str, Any], state["evidence_summary"]),
            assessment_policy_version=state["assessment_policy_version"],
        )
        result, history = await invoke(state, MeasurementToolName.ESTIMATE_ADAPTATION, request)
        if result is None:
            return history
        if result.status is not MeasurementToolStatus.SUCCEEDED:
            return failure_route(state, result, history)
        candidate = AssessmentCandidate.model_validate(result.data)
        if (
            candidate.evidence_snapshot_hash != state["evidence_snapshot_hash"]
            or candidate.assessment_policy_version != state["assessment_policy_version"]
        ):
            return {
                **history,
                **terminal_update(state, (AssessmentReasonCode.TOOL_OUTPUT_INVALID,)),
            }
        return {
            **history,
            **move(state, AssessmentNode.VALIDATE_CANDIDATE),
            "candidate_assessment": candidate.model_dump(mode="json"),
        }

    async def validate_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        review = (
            ReviewDecision.model_validate(state["review_decision"])
            if state.get("review_decision") is not None
            else None
        )
        if (
            review is not None
            and review.decision is ReviewDecisionKind.ACCEPT_CANDIDATE
            and state.get("review_accepted_existing_candidate", False)
        ):
            return move(state, AssessmentNode.COMMIT_PROJECTION)
        window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
        request = InspectConsistencyInput(
            candidate=cast(dict[str, Any], state["candidate_assessment"]),
            previous_projection=state.get("previous_projection"),
            evidence_refs=window.evidence_refs,
        )
        result, history = await invoke(state, MeasurementToolName.INSPECT_CONSISTENCY, request)
        if result is None:
            return history
        if result.status is not MeasurementToolStatus.SUCCEEDED:
            return failure_route(state, result, history)
        report = ConsistencyReport.model_validate(result.data)
        target = {
            ConsistencyDisposition.PASS: AssessmentNode.COMMIT_PROJECTION,
            ConsistencyDisposition.MORE_EVIDENCE: AssessmentNode.PLAN_NEXT_EVIDENCE,
            ConsistencyDisposition.REVIEW_REQUIRED: AssessmentNode.REVIEW_INTERRUPT,
        }[report.disposition]
        return {
            **history,
            **move(
                state,
                target,
                status=(
                    AssessmentRunStatus.AWAITING_REVIEW
                    if target is AssessmentNode.REVIEW_INTERRUPT
                    else None
                ),
            ),
            "consistency_report": report.model_dump(mode="json"),
        }

    def inspect_conflict_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
        reasons = (
            AssessmentReasonCode.USER_CORRECTION_PENDING
            if window.has_user_correction
            else AssessmentReasonCode.EVIDENCE_CONFLICT,
            AssessmentReasonCode.HUMAN_REVIEW_REQUIRED,
        )
        return {
            **move(
                state,
                AssessmentNode.REVIEW_INTERRUPT,
                status=AssessmentRunStatus.AWAITING_REVIEW,
            ),
            "terminal_reason_codes": [reason.value for reason in reasons],
        }

    async def plan_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
        report = (
            ConsistencyReport.model_validate(state["consistency_report"])
            if state.get("consistency_report") is not None
            else None
        )
        missing = (
            report.affected_dimensions if report is not None else window.coverage.missing_dimensions
        )
        request = PlanEvidenceConstraintInput(
            missing_dimensions=missing,
            conflicts=window.conflicts,
            current_training_stage=state["current_training_stage"],
            allowed_difficulty_tiers=state["allowed_difficulty_tiers"],
            allowed_question_types=state["allowed_question_types"],
        )
        result, history = await invoke(state, MeasurementToolName.PLAN_EVIDENCE_CONSTRAINT, request)
        if result is None:
            return history
        if result.status is not MeasurementToolStatus.SUCCEEDED:
            return failure_route(state, result, history)
        constraint = NextEvidenceConstraint.model_validate(result.data)
        return {
            **history,
            **move(state, AssessmentNode.COMMIT_PROJECTION),
            "next_evidence_constraint": constraint.model_dump(mode="json"),
        }

    def review_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        payload = _review_payload(state)
        while True:
            decision = interrupt(payload)
            try:
                parsed = ReviewDecision.model_validate(decision)
                if parsed.assessment_id != state["assessment_id"]:
                    raise ValueError("review_assessment_mismatch")
                if parsed.expected_record_version != state["expected_record_version"]:
                    raise ValueError("review_expected_version_mismatch")
            except (TypeError, ValueError):
                payload = {**payload, "validation_error": "review_resume_payload_invalid"}
                continue
            break
        return {
            **move(
                state,
                AssessmentNode.DECIDE_NEXT_ACTION,
                status=AssessmentRunStatus.RUNNING,
            ),
            "review_decision": parsed.model_dump(mode="json"),
            "review_decision_ref": parsed.review_id,
            "review_accepted_existing_candidate": state.get("candidate_assessment") is not None,
        }

    async def commit_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        if state.get("candidate_assessment") is None:
            return {
                **move(
                    state,
                    AssessmentNode.END,
                    status=AssessmentRunStatus.COMPLETED,
                ),
                "outcome_code": AssessmentOutcomeCode.NEEDS_MORE_EVIDENCE.value,
            }
        candidate = AssessmentCandidate.model_validate(state["candidate_assessment"])
        assessment_token = hashlib.sha256(state["assessment_id"].encode()).hexdigest()[:16]
        request = CommitLevelProjectionInput(
            assessment_id=state["assessment_id"],
            expected_record_version=state["expected_record_version"],
            trigger_sequence=state["trigger_sequence"],
            candidate=candidate,
            evidence_snapshot_hash=cast(str, state["evidence_snapshot_hash"]),
            idempotency_key=f"commit:{assessment_token}:{candidate.evidence_snapshot_hash}",
        )
        result, history = await invoke(state, MeasurementToolName.COMMIT_LEVEL_PROJECTION, request)
        if result is None:
            return history
        if result.status is not MeasurementToolStatus.SUCCEEDED:
            return failure_route(state, result, history)
        committed = CommitLevelProjectionData.model_validate(result.data)
        if committed.projection is not None and (
            committed.projection.assessment_id != state["assessment_id"]
            or committed.projection.evidence_snapshot_hash != state["evidence_snapshot_hash"]
        ):
            return {
                **history,
                **terminal_update(state, (AssessmentReasonCode.TOOL_OUTPUT_INVALID,)),
            }
        return {
            **history,
            **move(state, AssessmentNode.END, status=AssessmentRunStatus.COMPLETED),
            "outcome_code": committed.outcome_code.value,
            "commit_result": committed.model_dump(mode="json"),
        }

    def finish_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        return {
            **move(state, AssessmentNode.END, status=AssessmentRunStatus.COMPLETED),
            "outcome_code": AssessmentOutcomeCode.NO_CHANGE.value,
        }

    def terminal_node(state: LevelAssessmentGraphState) -> dict[str, Any]:
        validate(state)
        return move(state, AssessmentNode.END)

    def route(state: LevelAssessmentGraphState) -> str:
        return state["current_node"]

    graph = StateGraph(LevelAssessmentGraphState)
    graph.add_node(AssessmentNode.OBSERVE_TRIGGER.value, observe_node)
    graph.add_node(AssessmentNode.COLLECT_EVIDENCE.value, collect_node)
    graph.add_node(AssessmentNode.DECIDE_NEXT_ACTION.value, decide_node)
    graph.add_node(AssessmentNode.ESTIMATE_LEVEL.value, estimate_node)
    graph.add_node(AssessmentNode.VALIDATE_CANDIDATE.value, validate_node)
    graph.add_node(AssessmentNode.INSPECT_CONFLICT.value, inspect_conflict_node)
    graph.add_node(AssessmentNode.PLAN_NEXT_EVIDENCE.value, plan_node)
    graph.add_node(AssessmentNode.REVIEW_INTERRUPT.value, review_node)
    graph.add_node(AssessmentNode.COMMIT_PROJECTION.value, commit_node)
    graph.add_node(AssessmentNode.FINISH_NO_CHANGE.value, finish_node)
    graph.add_node(AssessmentNode.TERMINAL_FAILURE.value, terminal_node)
    graph.add_edge(START, AssessmentNode.OBSERVE_TRIGGER.value)
    for node in (
        AssessmentNode.OBSERVE_TRIGGER,
        AssessmentNode.COLLECT_EVIDENCE,
        AssessmentNode.DECIDE_NEXT_ACTION,
        AssessmentNode.ESTIMATE_LEVEL,
        AssessmentNode.VALIDATE_CANDIDATE,
        AssessmentNode.INSPECT_CONFLICT,
        AssessmentNode.PLAN_NEXT_EVIDENCE,
    ):
        graph.add_conditional_edges(
            node.value,
            route,
            {
                candidate.value: candidate.value
                for candidate in AssessmentNode
                if candidate not in {AssessmentNode.OBSERVE_TRIGGER, AssessmentNode.END}
            },
        )
    graph.add_edge(AssessmentNode.REVIEW_INTERRUPT.value, AssessmentNode.DECIDE_NEXT_ACTION.value)
    graph.add_edge(AssessmentNode.COMMIT_PROJECTION.value, END)
    graph.add_edge(AssessmentNode.FINISH_NO_CHANGE.value, END)
    graph.add_edge(AssessmentNode.TERMINAL_FAILURE.value, END)
    return graph.compile(checkpointer=checkpointer, name=f"level-assessment-{graph_version}")


async def _choose_action(
    allowed: tuple[AssessmentAction, ...],
    *,
    planner: Planner | None,
    metadata: dict[str, Any],
) -> tuple[AssessmentAction, tuple[AssessmentReasonCode, ...]]:
    if len(allowed) == 1:
        return allowed[0], ()
    if planner is None:
        return allowed[0], (AssessmentReasonCode.PLANNER_FALLBACK_USED,)
    try:
        raw = await _resolve(planner(allowed, metadata))
        chosen = AssessmentAction(raw)
    except (TypeError, ValueError, RuntimeError):
        return allowed[0], (AssessmentReasonCode.PLANNER_FALLBACK_USED,)
    if chosen not in allowed:
        return allowed[0], (
            AssessmentReasonCode.PLANNER_ACTION_INVALID,
            AssessmentReasonCode.PLANNER_FALLBACK_USED,
        )
    return chosen, ()


def _allowed_after_review(
    state: LevelAssessmentGraphState, review: ReviewDecision
) -> tuple[AssessmentAction, ...]:
    if review.decision is ReviewDecisionKind.REQUIRE_MORE_EVIDENCE:
        return (AssessmentAction.PLAN_NEXT_EVIDENCE,)
    if review.decision is ReviewDecisionKind.KEEP_PREVIOUS_PROJECTION:
        return (AssessmentAction.FINISH_NO_CHANGE,)
    if review.decision is ReviewDecisionKind.TERMINATE_ASSESSMENT:
        return (AssessmentAction.TERMINAL_FAILURE,)
    return (AssessmentAction.COMMIT_PROJECTION,)


def _review_payload(state: LevelAssessmentGraphState) -> dict[str, Any]:
    window = AssessmentEvidenceWindow.model_validate(state["evidence_window"])
    return {
        "kind": "level_assessment_review",
        "assessment_id": state["assessment_id"],
        "expected_record_version": state["expected_record_version"],
        "snapshot_hash": window.snapshot_hash,
        "conflict_codes": [item.conflict_code.value for item in window.conflicts],
        "candidate": state.get("candidate_assessment"),
        "allowed_decisions": [item.value for item in ReviewDecisionKind],
    }


def _contract_state(state: LevelAssessmentGraphState) -> dict[str, Any]:
    keys = LevelAssessmentAgentState.model_fields
    return {key: state.get(key) for key in keys}


def _stable_hash(value: BaseModel) -> str:
    encoded = json.dumps(
        value.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


async def _resolve[T](value: T | Awaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value
