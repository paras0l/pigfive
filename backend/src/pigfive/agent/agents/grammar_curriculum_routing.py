"""Evidence and goal routing rules used by the grammar curriculum Agent."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from pigfive.agent.agents.grammar_generation_policy import GrammarGenerationPolicy
from pigfive.reading.grammar_challenge import (
    GrammarTaskKind,
    grammar_task_supported_facets,
)
from pigfive.reading.grammar_ontology import GrammarFacet, GrammarModality


class GrammarStateView(Protocol):
    @property
    def facet(self) -> GrammarFacet: ...

    @property
    def status(self) -> str: ...

    @property
    def evidence_count(self) -> int: ...

    @property
    def next_review_at(self) -> datetime | None: ...


_STATUS_RANK = {
    "evidence_conflict": 0,
    "developing": 1,
    "exposed": 2,
    "supported": 3,
    "production_unverified": 3,
    "awaiting_delayed_validation": 4,
    "pending": 5,
    "delayed_stable": 9,
}


def _state_rank(state: GrammarStateView) -> int:
    if state.status == "production_unverified" and state.evidence_count >= 2:
        return 6
    return _STATUS_RANK.get(state.status, 6)


def goal_modality(goal: str) -> GrammarModality:
    normalized = goal.casefold()
    if any(marker in normalized for marker in ("writing", "composition", "写作", "作文", "表达")):
        return GrammarModality.PRODUCTIVE
    return GrammarModality.RECEPTIVE


def goal_priority(policy: GrammarGenerationPolicy, goal: str) -> int:
    normalized = goal.casefold()
    if any(marker in normalized for marker in ("translation", "翻译", "长难句")):
        preferred_prefixes = (
            "clause.relative.",
            "clause.nominal.",
            "nonfinite.",
            "sentence.information.",
        )
        return 0 if policy.construction_id.startswith(preferred_prefixes) else 1
    if any(marker in normalized for marker in ("高考", "grammar form", "语法形式")):
        if policy.construction_id.startswith("sentence.core."):
            return 0
        return 1 if policy.construction_id.startswith("verb.") else 2
    return 0


def ordered_task_strategies(
    policy: GrammarGenerationPolicy,
    states: Sequence[GrammarStateView],
    *,
    target_facets: tuple[GrammarFacet, ...],
    goal: str,
    adaptation_level: str,
) -> tuple[GrammarTaskKind, ...]:
    available = tuple(
        task_kind
        for task_kind in policy.task_strategies
        if set(target_facets).intersection(grammar_task_supported_facets(task_kind))
    )
    if not available:
        raise ValueError(f"grammar_target_has_no_compatible_task:{policy.construction_id}")
    preferred: GrammarTaskKind | None = None
    if any(state.status == "evidence_conflict" for state in states):
        preferred = GrammarTaskKind.RELATION_CHOICE
    elif developing := [state for state in states if state.status in {"exposed", "developing"}]:
        if any(state.facet in {GrammarFacet.MEANING, GrammarFacet.USE} for state in developing):
            preferred = GrammarTaskKind.RELATION_CHOICE
        elif any(state.facet is GrammarFacet.FORM for state in developing):
            preferred = GrammarTaskKind.CORRECT_FORM
    elif any(
        state.status in {"supported", "production_unverified", "awaiting_delayed_validation"}
        for state in states
    ):
        preferred = GrammarTaskKind.RECONSTRUCT
    if preferred is None:
        normalized_goal = goal.casefold()
        if any(
            marker in normalized_goal
            for marker in (
                "translation",
                "writing",
                "composition",
                "翻译",
                "写作",
                "作文",
                "表达",
            )
        ):
            preferred = GrammarTaskKind.RECONSTRUCT
        elif any(marker in normalized_goal for marker in ("reading", "阅读", "完形")):
            preferred = (
                GrammarTaskKind.RELATION_CHOICE
                if GrammarTaskKind.RELATION_CHOICE in available
                else GrammarTaskKind.IDENTIFY_SPAN
            )
        elif adaptation_level.casefold() in {"independent", "advanced", "stable", "high"}:
            preferred = GrammarTaskKind.RECONSTRUCT
    if preferred not in available:
        return available
    return (preferred, *(kind for kind in available if kind is not preferred))


def selected_target_facets(
    policy: GrammarGenerationPolicy,
    states: Sequence[GrammarStateView],
    now: datetime,
) -> tuple[GrammarFacet, ...]:
    relevant = [state for state in states if state.facet in policy.target_facets]
    if not relevant:
        return policy.target_facets[:1]
    conflicting = {state.facet for state in relevant if state.status == "evidence_conflict"}
    if conflicting:
        return tuple(facet for facet in policy.target_facets if facet in conflicting)[:1]
    due = {
        state.facet
        for state in relevant
        if state.next_review_at is not None and state.next_review_at <= now
    }
    if due:
        return tuple(facet for facet in policy.target_facets if facet in due)[:1]
    observed = {state.facet for state in relevant}
    missing = tuple(facet for facet in policy.target_facets if facet not in observed)
    if missing:
        return missing[:1]
    weakest = min(_state_rank(state) for state in relevant)
    weakest_facets = {state.facet for state in relevant if _state_rank(state) == weakest}
    return tuple(facet for facet in policy.target_facets if facet in weakest_facets)[:1]


def state_priority(
    states: Sequence[GrammarStateView],
    now: datetime,
    policy_facets: tuple[GrammarFacet, ...],
) -> tuple[int, int]:
    relevant = [state for state in states if state.facet in policy_facets]
    if not relevant:
        return (5, 0)
    due = any(
        state.next_review_at is not None and state.next_review_at <= now for state in relevant
    )
    weakest = min(_state_rank(state) for state in relevant)
    evidence = sum(state.evidence_count for state in relevant)
    priority = min(weakest, 2) if due else weakest
    observed_facets = {state.facet for state in relevant}
    if any(facet not in observed_facets for facet in policy_facets):
        priority = min(priority, 4)
    return (priority, evidence)


def reason_codes(states: Sequence[GrammarStateView], now: datetime) -> tuple[str, ...]:
    if not states:
        return ("catalog_priority_without_existing_evidence",)
    reasons = ["learner_grammar_state_selected"]
    if any(state.status == "evidence_conflict" for state in states):
        reasons.append("conflicting_evidence_requires_recheck")
    if any(state.next_review_at is not None and state.next_review_at <= now for state in states):
        reasons.append("review_due")
    if all(state.status == "delayed_stable" for state in states):
        reasons.append("stable_target_used_for_transfer")
    return tuple(reasons)
