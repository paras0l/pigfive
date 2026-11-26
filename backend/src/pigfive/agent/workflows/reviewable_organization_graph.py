"""Shared durable topology for evidence-to-candidate organization workflows."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from pigfive.agent.runtime.langgraph_runtime import require_graph_version

type MaybeAwaitable[T] = T | Awaitable[T]
type RecordList = list[dict[str, Any]]
type Extractor = Callable[[RecordList, str], MaybeAwaitable[RecordList]]
type Proposer = Callable[[RecordList, RecordList, str], MaybeAwaitable[RecordList]]
type Committer = Callable[["ReviewableOrganizationState", str], MaybeAwaitable[list[str]]]
type StateValidator = Callable[["ReviewableOrganizationState", str], None]
type InterruptBuilder = Callable[["ReviewableOrganizationState"], dict[str, Any]]
type ReviewParser = Callable[[object, "ReviewableOrganizationState"], dict[str, Any]]
type FaultInjector = Callable[[str, str], None]


class ReviewableOrganizationState(TypedDict, total=False):
    source_records: RecordList
    candidates: RecordList
    proposals: RecordList
    review_decision: dict[str, Any]
    committed_asset_ids: list[str]
    workflow_status: str
    graph_version: str


def build_reviewable_organization_graph(
    *,
    name: str,
    extractor: Extractor,
    proposer: Proposer,
    committer: Committer,
    validate_sources: StateValidator,
    validate_candidates: StateValidator,
    validate_proposals: StateValidator,
    build_interrupt: InterruptBuilder,
    parse_review: ReviewParser,
    source_fingerprint: Callable[[ReviewableOrganizationState], str],
    proposal_fingerprint: Callable[[ReviewableOrganizationState], str],
    checkpointer: Any,
    graph_version: str,
    compatible_graph_versions: frozenset[str] = frozenset(),
    fault_injector: FaultInjector | None = None,
) -> Any:
    """Compile one shared topology while adapters own domain validation."""

    def fault(node: str, phase: str) -> None:
        if fault_injector is not None:
            fault_injector(node, phase)

    def validate_version(state: ReviewableOrganizationState) -> None:
        require_graph_version(
            state,
            graph_version=graph_version,
            compatible_graph_versions=compatible_graph_versions,
        )

    async def extract_node(state: ReviewableOrganizationState) -> dict[str, Any]:
        validate_version(state)
        validate_sources(state, "extract")
        fault("extract", "before")
        candidates = await _resolve(
            extractor(state["source_records"], f"extract:{source_fingerprint(state)}")
        )
        state_with_candidates: ReviewableOrganizationState = {
            **state,
            "candidates": candidates,
        }
        validate_candidates(state_with_candidates, "extract")
        fault("extract", "after")
        return {
            "candidates": candidates,
            "workflow_status": "candidates_extracted",
            "graph_version": graph_version,
        }

    async def proposal_node(state: ReviewableOrganizationState) -> dict[str, Any]:
        validate_version(state)
        validate_sources(state, "proposal")
        validate_candidates(state, "proposal")
        fault("proposal", "before")
        proposals = await _resolve(
            proposer(
                state["source_records"],
                state["candidates"],
                f"proposal:{proposal_fingerprint(state)}",
            )
        )
        state_with_proposals: ReviewableOrganizationState = {
            **state,
            "proposals": proposals,
        }
        validate_proposals(state_with_proposals, "proposal")
        fault("proposal", "after")
        return {
            "proposals": proposals,
            "workflow_status": "proposals_created",
            "graph_version": graph_version,
        }

    def review_node(state: ReviewableOrganizationState) -> dict[str, Any]:
        validate_version(state)
        validate_sources(state, "review")
        validate_candidates(state, "review")
        validate_proposals(state, "review")
        fault("review", "before")
        # interrupt() is intentionally the first operation that can suspend. Domain
        # persistence is performed by the caller after the checkpoint is returned.
        decision = interrupt(build_interrupt(state))
        normalized = parse_review(decision, state)
        fault("review", "after")
        return {
            "review_decision": normalized,
            "workflow_status": "review_completed",
            "graph_version": graph_version,
        }

    async def commit_node(state: ReviewableOrganizationState) -> dict[str, Any]:
        validate_version(state)
        validate_proposals(state, "commit")
        fault("commit", "before")
        committed = await _resolve(committer(state, f"commit:{proposal_fingerprint(state)}"))
        fault("commit", "after")
        return {
            "committed_asset_ids": committed,
            "workflow_status": "completed",
            "graph_version": graph_version,
        }

    graph = StateGraph(ReviewableOrganizationState)
    graph.add_node("extract", extract_node)
    graph.add_node("proposal", proposal_node)
    graph.add_node("review", review_node)
    graph.add_node("commit", commit_node)
    graph.add_edge(START, "extract")
    graph.add_edge("extract", "proposal")
    graph.add_edge("proposal", "review")
    graph.add_edge("review", "commit")
    graph.add_edge("commit", END)
    return graph.compile(checkpointer=checkpointer, name=f"{name}-{graph_version}")


async def _resolve[T](value: MaybeAwaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value
