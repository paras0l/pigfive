"""Durable knowledge organization graph with batch human review."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from pigfive.agent.runtime.langgraph_runtime import GRAPH_VERSION
from pigfive.agent.workflows.reviewable_organization_graph import (
    ReviewableOrganizationState,
    build_reviewable_organization_graph,
)
from pigfive.integrations.obsidian.organization_domain import (
    AtomicKnowledgeCandidate,
    KnowledgeChangeProposal,
    KnowledgeSourceRecord,
)

type MaybeAwaitable[T] = T | Awaitable[T]

KnowledgeExtractor = Callable[
    [tuple[KnowledgeSourceRecord, ...], str],
    MaybeAwaitable[tuple[AtomicKnowledgeCandidate, ...]],
]
ProposalMatcher = Callable[
    [
        tuple[KnowledgeSourceRecord, ...],
        tuple[AtomicKnowledgeCandidate, ...],
        str,
    ],
    MaybeAwaitable[tuple[KnowledgeChangeProposal, ...]],
]
ProposalCommitter = Callable[
    ["KnowledgeOrganizationState", str],
    MaybeAwaitable[tuple[str, ...]],
]
FaultInjector = Callable[[str, str], None]


class KnowledgeOrganizationState(TypedDict, total=False):
    source_records: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    proposals: list[dict[str, Any]]
    review_decision: dict[str, Any]
    committed_asset_ids: list[str]
    workflow_status: str
    graph_version: str


def build_knowledge_organization_graph(
    *,
    extractor: KnowledgeExtractor,
    matcher: ProposalMatcher,
    committer: ProposalCommitter,
    checkpointer: Any,
    fault_injector: FaultInjector | None = None,
    graph_version: str = GRAPH_VERSION,
    compatible_graph_versions: frozenset[str] = frozenset(),
) -> Any:
    """Compile the organizer workflow against the supplied durable checkpointer."""

    def sources(state: ReviewableOrganizationState) -> tuple[KnowledgeSourceRecord, ...]:
        values = tuple(
            KnowledgeSourceRecord.model_validate(value) for value in state.get("source_records", [])
        )
        if not values:
            raise ValueError("knowledge_organization_requires_sources")
        return values

    async def extract_records(
        source_values: list[dict[str, Any]], key: str
    ) -> list[dict[str, Any]]:
        source_records = tuple(
            KnowledgeSourceRecord.model_validate(value) for value in source_values
        )
        candidates = await _resolve(extractor(source_records, key))
        return [candidate.model_dump(mode="json") for candidate in candidates]

    async def propose_records(
        source_values: list[dict[str, Any]],
        candidate_values: list[dict[str, Any]],
        key: str,
    ) -> list[dict[str, Any]]:
        source_records = tuple(
            KnowledgeSourceRecord.model_validate(value) for value in source_values
        )
        candidates = tuple(
            AtomicKnowledgeCandidate.model_validate(item) for item in candidate_values
        )
        proposals = await _resolve(matcher(source_records, candidates, key))
        return [proposal.model_dump(mode="json") for proposal in proposals]

    def validate_sources(state: ReviewableOrganizationState, _node: str) -> None:
        sources(state)

    def validate_candidates(state: ReviewableOrganizationState, _node: str) -> None:
        candidates = tuple(
            AtomicKnowledgeCandidate.model_validate(item) for item in state.get("candidates", [])
        )
        if not candidates:
            raise ValueError("knowledge_extraction_requires_candidate_or_explicit_defer")
        source_ids = {source.source_record_id for source in sources(state)}
        if any(candidate.source_record_id not in source_ids for candidate in candidates):
            raise ValueError("knowledge_candidate_source_outside_run")

    def validate_proposals(state: ReviewableOrganizationState, _node: str) -> None:
        candidates = tuple(
            AtomicKnowledgeCandidate.model_validate(item) for item in state.get("candidates", [])
        )
        proposals = tuple(
            KnowledgeChangeProposal.model_validate(item) for item in state.get("proposals", [])
        )
        if len(proposals) != len(candidates):
            raise ValueError("each_candidate_requires_explicit_proposal")
        candidate_ids = {candidate.candidate_id for candidate in candidates}
        if {proposal.candidate_id for proposal in proposals} != candidate_ids:
            raise ValueError("proposal_candidate_coverage_mismatch")

    def build_interrupt(state: ReviewableOrganizationState) -> dict[str, Any]:
        proposals = tuple(
            KnowledgeChangeProposal.model_validate(item) for item in state["proposals"]
        )
        return {
            "kind": "knowledge_change_review",
            "source_record_ids": [source.source_record_id for source in sources(state)],
            "proposals": [proposal.model_dump(mode="json") for proposal in proposals],
            "allowed_actions": ["approve", "reject"],
        }

    def parse_review(decision: object, state: ReviewableOrganizationState) -> dict[str, Any]:
        if not isinstance(decision, dict):
            raise ValueError("review_resume_payload_must_be_object")
        reviewer_id = decision.get("reviewer_id")
        decisions = decision.get("decisions")
        if not isinstance(reviewer_id, str) or not isinstance(decisions, dict):
            raise ValueError("review_resume_payload_invalid")
        proposals = tuple(
            KnowledgeChangeProposal.model_validate(item) for item in state["proposals"]
        )
        proposal_ids = {proposal.proposal_id for proposal in proposals}
        if set(decisions) != proposal_ids or any(
            action not in {"approve", "reject"} for action in decisions.values()
        ):
            raise ValueError("review_decisions_must_cover_all_proposals")
        return {"reviewer_id": reviewer_id, "decisions": dict(decisions)}

    async def commit_records(state: ReviewableOrganizationState, key: str) -> list[str]:
        values = await _resolve(committer(KnowledgeOrganizationState(**state), key))
        return list(values)

    def source_fingerprint(state: ReviewableOrganizationState) -> str:
        return ":".join(
            f"{source.source_record_id}:{source.content_hash}" for source in sources(state)
        )

    def proposal_fingerprint(state: ReviewableOrganizationState) -> str:
        return (
            ":".join(
                sorted(
                    str(KnowledgeChangeProposal.model_validate(item).proposal_id)
                    for item in state.get("proposals", [])
                )
            )
            or sources(state)[0].source_record_id
        )

    return build_reviewable_organization_graph(
        name="knowledge-organization",
        extractor=extract_records,
        proposer=propose_records,
        committer=commit_records,
        validate_sources=validate_sources,
        validate_candidates=validate_candidates,
        validate_proposals=validate_proposals,
        build_interrupt=build_interrupt,
        parse_review=parse_review,
        source_fingerprint=source_fingerprint,
        proposal_fingerprint=proposal_fingerprint,
        checkpointer=checkpointer,
        graph_version=graph_version,
        compatible_graph_versions=compatible_graph_versions,
        fault_injector=fault_injector,
    )


async def _resolve[T](value: MaybeAwaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value
