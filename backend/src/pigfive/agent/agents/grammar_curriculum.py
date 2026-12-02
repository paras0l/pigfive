"""Evidence-driven grammar target planning for the existing learning journey."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, get_args

from pigfive.agent.agents.grammar_curriculum_routing import (
    goal_modality,
    goal_priority,
    ordered_task_strategies,
    reason_codes,
    selected_target_facets,
    state_priority,
)
from pigfive.agent.agents.grammar_generation_policies import (
    GENERATION_POLICIES,
)
from pigfive.agent.agents.grammar_generation_policy import GrammarGenerationPolicy
from pigfive.materials.content_quality import (
    DifficultyConstraints,
    LearningObjectiveBundle,
    ReadingQuestionGuidance,
    ReadingQuestionTier,
    ReadingQuestionType,
    RequiredEvidence,
    SourceSpan,
    TargetGrammarStructure,
    stable_content_hash,
)
from pigfive.reading.grammar_challenge import (
    GrammarTaskKind,
    grammar_task_supported_facets,
)
from pigfive.reading.grammar_ontology import (
    GrammarFacet,
    GrammarModality,
    load_grammar_catalog,
)


@dataclass(frozen=True, slots=True)
class LearnerGrammarState:
    construction_id: str
    facet: GrammarFacet
    modality: GrammarModality
    status: str
    evidence_count: int
    next_review_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GrammarCurriculumRequest:
    learner_id: str
    goal: str
    adaptation_level: str
    states: tuple[LearnerGrammarState, ...] = ()
    now: datetime | None = None


@dataclass(frozen=True, slots=True)
class GrammarTargetPlan:
    construction_id: str
    discourse_target: str
    target_facets: tuple[GrammarFacet, ...]
    task_strategies: tuple[GrammarTaskKind, ...]
    learner_gap: str
    reason_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GrammarTaskBlueprint:
    task_kind: GrammarTaskKind
    prompt: str
    options: tuple[tuple[str, str], ...]
    expected_answer: str | None


_RELATION_LABELS = {
    "concession": "It concedes a fact before asserting a counter-expectation.",
    "cause": "It presents a cause or reason for the main proposition.",
    "time": "It locates one event relative to another time or event.",
    "condition": "It sets the condition under which the main proposition holds.",
    "reference_restriction": "It restricts which person or thing is being discussed.",
    "proposition_packaging": "It packages a proposition as part of a larger clause.",
    "strong_concession": "It marks a strengthened concession before a counter-expectation.",
    "nominal_concession": (
        "It concedes a nominal circumstance without introducing a finite clause."
    ),
    "embedded_alternative": "It presents an unresolved alternative inside a larger clause.",
    "comparison_standard": "It introduces the standard against which something is compared.",
    "purpose": "It presents the intended outcome motivating the main action.",
    "result": "It presents the consequence produced by the stated degree or situation.",
    "counterfactual_condition": (
        "It presents an unreal past condition and its imagined consequence."
    ),
    "negation_scope": "It limits the claim without denying every possible case.",
    "addition": "It adds a parallel proposition at the same grammatical level.",
    "contrast": "It redirects an expectation with a contrasting parallel proposition.",
    "logical_consequence_connector": (
        "It presents the following proposition as a conclusion from prior support."
    ),
    "manner_accordance": (
        "It presents the procedure or model according to which the action occurs."
    ),
}

_RELATION_DISTRACTORS = {
    "concession": ("cause", "time", "condition"),
    "cause": ("concession", "result", "purpose"),
    "time": ("cause", "condition", "manner_accordance"),
    "condition": ("time", "cause", "counterfactual_condition"),
    "strong_concession": ("cause", "condition", "result"),
    "nominal_concession": ("concession", "cause", "purpose"),
    "embedded_alternative": ("proposition_packaging", "condition", "cause"),
    "comparison_standard": ("time", "manner_accordance", "result"),
    "purpose": ("cause", "result", "time"),
    "result": ("purpose", "cause", "condition"),
    "counterfactual_condition": ("condition", "time", "cause"),
    "negation_scope": ("contrast", "condition", "concession"),
    "addition": ("contrast", "cause", "logical_consequence_connector"),
    "contrast": ("addition", "concession", "cause"),
    "logical_consequence_connector": ("cause", "result", "addition"),
    "manner_accordance": ("time", "cause", "comparison_standard"),
}


def grammar_generation_policies() -> tuple[GrammarGenerationPolicy, ...]:
    validate_grammar_generation_policies()
    return GENERATION_POLICIES


def validate_grammar_generation_policies() -> None:
    construction_ids = [policy.construction_id for policy in GENERATION_POLICIES]
    if len(construction_ids) != len(set(construction_ids)):
        raise ValueError("grammar_generation_policy_construction_ids_not_unique")
    priorities = [policy.priority for policy in GENERATION_POLICIES]
    if len(priorities) != len(set(priorities)) or priorities != sorted(priorities):
        raise ValueError("grammar_generation_policy_priorities_invalid")
    catalog = load_grammar_catalog()
    catalog_ids = {construction.construction_id for construction in catalog.constructions}
    missing_policy_ids = catalog_ids.difference(construction_ids)
    if missing_policy_ids:
        raise ValueError(
            "grammar_generation_policy_catalog_coverage_incomplete:"
            + ",".join(sorted(missing_policy_ids))
        )
    for policy in GENERATION_POLICIES:
        catalog.by_id(policy.construction_id)
        if not policy.target_facets:
            raise ValueError(
                f"grammar_generation_policy_target_facets_missing:{policy.construction_id}"
            )
        if policy.target_facets[0] not in grammar_task_supported_facets(policy.task_strategies[0]):
            raise ValueError(
                f"grammar_generation_policy_default_task_facet_invalid:{policy.construction_id}"
            )
        occurrences = len(
            re.findall(
                rf"\b{re.escape(policy.canonical_anchor)}\b",
                policy.fallback_sentence,
                flags=re.IGNORECASE,
            )
        )
        if occurrences != 1:
            raise ValueError(
                f"grammar_generation_policy_fallback_anchor_invalid:{policy.construction_id}"
            )
        if GrammarTaskKind.CORRECT_FORM in policy.task_strategies and len(
            policy.canonical_anchor
        ) != len(policy.replacement_anchor):
            raise ValueError(
                f"grammar_generation_policy_replacement_length_invalid:{policy.construction_id}"
            )
        if GrammarTaskKind.RELATION_CHOICE in policy.task_strategies:
            distractors = _RELATION_DISTRACTORS.get(policy.discourse_target, ())
            if (
                policy.discourse_target not in _RELATION_LABELS
                or len(distractors) != 3
                or len(set(distractors)) != 3
                or policy.discourse_target in distractors
                or any(target not in _RELATION_LABELS for target in distractors)
            ):
                raise ValueError(
                    f"grammar_generation_policy_relation_options_invalid:{policy.construction_id}"
                )
        for task_kind in policy.task_strategies:
            if not set(policy.target_facets).intersection(grammar_task_supported_facets(task_kind)):
                raise ValueError(
                    f"grammar_generation_policy_task_facets_invalid:{policy.construction_id}"
                )


def grammar_generation_policy(construction_id: str) -> GrammarGenerationPolicy:
    for policy in GENERATION_POLICIES:
        if policy.construction_id == construction_id:
            load_grammar_catalog().by_id(construction_id)
            return policy
    raise ValueError(f"personalized_article_grammar_target_unsupported:{construction_id}")


def grammar_transfer_requirement(construction_id: str) -> str:
    policy = grammar_generation_policy(construction_id)
    construction = load_grammar_catalog().by_id(construction_id)
    return (
        f"在新语境中使用 {policy.canonical_anchor!r} (或经审核的同构表达) 完成"
        f"「{construction.title_zh}」的表达功能; 不得照抄阅读原句。"
    )


def _compatible_task_strategies(
    policy: GrammarGenerationPolicy,
    target_facets: tuple[GrammarFacet, ...],
) -> tuple[GrammarTaskKind, ...]:
    strategies = tuple(
        task_kind
        for task_kind in policy.task_strategies
        if set(target_facets).intersection(grammar_task_supported_facets(task_kind))
    )
    if not strategies:
        raise ValueError(f"grammar_target_has_no_compatible_task:{policy.construction_id}")
    return strategies


def deterministic_task_blueprint(
    plan: GrammarTargetPlan,
    *,
    source_anchor: str,
) -> GrammarTaskBlueprint:
    task_kind = plan.task_strategies[0]
    if task_kind is GrammarTaskKind.RELATION_CHOICE:
        correct = _RELATION_LABELS[plan.discourse_target]
        option_texts = [
            _RELATION_LABELS[target] for target in _RELATION_DISTRACTORS[plan.discourse_target]
        ]
        correct_index = sha256(f"{plan.construction_id}:{source_anchor}".encode()).digest()[0] % (
            len(option_texts) + 1
        )
        option_texts.insert(correct_index, correct)
        options = tuple((chr(65 + index), text) for index, text in enumerate(option_texts))
        return GrammarTaskBlueprint(
            task_kind=task_kind,
            prompt=(f"What relation or function does {source_anchor!r} express in this sentence?"),
            options=options,
            expected_answer=options[correct_index][0],
        )
    if task_kind is GrammarTaskKind.IDENTIFY_SPAN:
        return GrammarTaskBlueprint(
            task_kind=task_kind,
            prompt="Enter the exact expression that marks the target grammatical relation.",
            options=(),
            expected_answer=source_anchor,
        )
    if task_kind is GrammarTaskKind.RECONSTRUCT:
        return GrammarTaskBlueprint(
            task_kind=task_kind,
            prompt="Reconstruct the target expression without changing the sentence meaning.",
            options=(),
            expected_answer=source_anchor,
        )
    return GrammarTaskBlueprint(
        task_kind=GrammarTaskKind.CORRECT_FORM,
        prompt="Find the grammar error and enter the correct replacement.",
        options=(),
        expected_answer=source_anchor,
    )


class GrammarCurriculumAgent:
    """Choose one bounded target from catalog facts and immutable learner evidence."""

    def plan(self, request: GrammarCurriculumRequest) -> GrammarTargetPlan:
        validate_grammar_generation_policies()
        now = request.now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("grammar_curriculum_now_must_be_timezone_aware")
        state_by_construction: dict[str, list[LearnerGrammarState]] = {}
        target_modality = goal_modality(request.goal)
        for state in request.states:
            state_by_construction.setdefault(state.construction_id, []).append(state)

        def ranking_states(policy: GrammarGenerationPolicy) -> list[LearnerGrammarState]:
            return [
                state
                for state in state_by_construction.get(policy.construction_id, [])
                if state.modality is target_modality
            ]

        def ranking_facets(policy: GrammarGenerationPolicy) -> tuple[GrammarFacet, ...]:
            if target_modality is GrammarModality.PRODUCTIVE:
                return (GrammarFacet.USE,)
            return policy.target_facets

        def receptive_policy_states(policy: GrammarGenerationPolicy) -> list[LearnerGrammarState]:
            return [
                state
                for state in state_by_construction.get(policy.construction_id, [])
                if state.modality is GrammarModality.RECEPTIVE
                and state.facet in policy.target_facets
            ]

        def has_urgent_receptive_state(policy: GrammarGenerationPolicy) -> bool:
            return any(
                state.status == "evidence_conflict"
                or (state.next_review_at is not None and state.next_review_at <= now)
                for state in receptive_policy_states(policy)
            )

        def curriculum_priority(policy: GrammarGenerationPolicy) -> tuple[int, int, int]:
            if target_modality is GrammarModality.PRODUCTIVE and has_urgent_receptive_state(policy):
                return (
                    0,
                    *state_priority(receptive_policy_states(policy), now, policy.target_facets),
                )
            return (
                1 if target_modality is GrammarModality.PRODUCTIVE else 0,
                *state_priority(ranking_states(policy), now, ranking_facets(policy)),
            )

        ranked = sorted(
            GENERATION_POLICIES,
            key=lambda policy: (
                curriculum_priority(policy),
                goal_priority(policy, request.goal),
                policy.priority,
            ),
        )
        policy = ranked[0]
        selected_ranking_states = [
            state for state in ranking_states(policy) if state.facet in ranking_facets(policy)
        ]
        challenge_states = receptive_policy_states(policy)
        target_facets = selected_target_facets(policy, challenge_states, now)
        use_receptive_priority = (
            target_modality is GrammarModality.PRODUCTIVE and has_urgent_receptive_state(policy)
        )
        reason_states = challenge_states if use_receptive_priority else selected_ranking_states
        plan_reason_codes = reason_codes(reason_states, now)
        if use_receptive_priority:
            plan_reason_codes = (*plan_reason_codes, "urgent_receptive_state_selected")
        if target_modality is GrammarModality.PRODUCTIVE and selected_ranking_states:
            plan_reason_codes = (*plan_reason_codes, "productive_transfer_state_selected")
        if (
            target_modality is GrammarModality.PRODUCTIVE
            and not selected_ranking_states
            and any(
                state.modality is GrammarModality.PRODUCTIVE
                and state.facet is GrammarFacet.USE
                and state.status == "production_unverified"
                and state.evidence_count >= 2
                for state in request.states
            )
        ):
            plan_reason_codes = (*plan_reason_codes, "unverified_production_exploration")
        selected_goal_priority = goal_priority(policy, request.goal)
        if any(
            goal_priority(candidate, request.goal) > selected_goal_priority
            for candidate in GENERATION_POLICIES
        ):
            plan_reason_codes = (*plan_reason_codes, "construction_goal_aligned")
        observed_facets = {state.facet for state in challenge_states}
        if challenge_states and any(facet not in observed_facets for facet in target_facets):
            plan_reason_codes = (*plan_reason_codes, "target_facet_missing_evidence")
        task_strategies = ordered_task_strategies(
            policy,
            challenge_states,
            target_facets=target_facets,
            goal=request.goal,
            adaptation_level=request.adaptation_level,
        )
        if task_strategies != policy.task_strategies:
            plan_reason_codes = (*plan_reason_codes, "task_strategy_adapted")
        return GrammarTargetPlan(
            construction_id=policy.construction_id,
            discourse_target=policy.discourse_target,
            target_facets=target_facets,
            task_strategies=task_strategies,
            learner_gap=policy.learner_gap,
            reason_codes=plan_reason_codes,
        )


def generated_article_grammar_requirements(
    objective: LearningObjectiveBundle,
) -> list[str]:
    requirements: list[str] = []
    for target in objective.target_grammar_structures:
        policy = grammar_generation_policy(target.construction_id)
        requirements.append(
            f"{target.construction_id}; required_anchor={policy.canonical_anchor}; "
            "occurrence=exactly_once"
        )
    return requirements


def deterministic_generated_grammar_sentence(
    required_grammar_targets: list[str],
) -> str:
    """Let the curriculum Agent satisfy its own frozen fallback constraint."""

    if not required_grammar_targets:
        return GENERATION_POLICIES[0].fallback_sentence
    construction_id = required_grammar_targets[0].split(";", maxsplit=1)[0].strip()
    return grammar_generation_policy(construction_id).fallback_sentence


def generated_article_grammar_target(
    *,
    paragraphs: list[str],
    objective: LearningObjectiveBundle,
) -> tuple[int, str, str]:
    """Resolve the frozen target to one exact anchor for reviewed task generation."""

    construction_id = objective.target_grammar_structures[0].construction_id
    policy = grammar_generation_policy(construction_id)
    matches = [
        (paragraph_index, match.group(0))
        for paragraph_index, paragraph in enumerate(paragraphs)
        for match in re.finditer(
            rf"\b{re.escape(policy.canonical_anchor)}\b",
            paragraph,
            flags=re.IGNORECASE,
        )
    ]
    if not matches:
        raise ValueError(f"personalized_article_grammar_target_missing:{construction_id}")
    if len(matches) != 1:
        raise ValueError(f"personalized_article_grammar_target_not_unique:{construction_id}")
    paragraph_index, correct_text = matches[0]
    incorrect_text = _match_anchor_case(policy.replacement_anchor, correct_text)
    return paragraph_index, correct_text, incorrect_text


def _match_anchor_case(replacement: str, source: str) -> str:
    if source.isupper():
        return replacement.upper()
    if source.islower():
        return replacement.lower()
    if source.istitle():
        return replacement.title()
    if source[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def target_plan_from_objective(objective: LearningObjectiveBundle) -> GrammarTargetPlan:
    """Recover the Agent's frozen decision without re-inferring it from generated prose."""

    target = objective.target_grammar_structures[0]
    policy = grammar_generation_policy(target.construction_id)
    return GrammarTargetPlan(
        construction_id=target.construction_id,
        discourse_target=objective.target_discourse_moves[0],
        target_facets=target.target_facets,
        task_strategies=target.task_strategies or policy.task_strategies,
        learner_gap=target.learner_gap,
        reason_codes=target.selection_reason_codes or ("frozen_objective",),
    )


def _reading_question_guidance(profile: dict[str, Any]) -> ReadingQuestionGuidance | None:
    constraint = profile.get("next_evidence_constraint")
    if not isinstance(constraint, dict):
        return None
    level_by_tier: dict[ReadingQuestionTier, tuple[str, ...]] = {
        "foundation": ("foundation",),
        "standard": ("developing",),
        "advanced": ("independent", "advanced"),
    }
    levels = constraint.get("allowed_difficulty_tiers")
    tiers = tuple(
        tier
        for tier, bands in level_by_tier.items()
        if isinstance(levels, list | tuple) and any(band in levels for band in bands)
    )
    requested_types = constraint.get("allowed_question_types")
    preferred_types = tuple(
        kind
        for kind in get_args(ReadingQuestionType)
        if isinstance(requested_types, list | tuple) and kind in requested_types
    )
    if not tiers and not preferred_types:
        return None
    return ReadingQuestionGuidance(
        allowed_difficulty_tiers=tiers or tuple(level_by_tier),
        preferred_question_types=preferred_types,
    )


def build_objective_bundle(
    *,
    material_id: str,
    learner_id: str,
    source_asset_ids: list[str],
    goal: str,
    adaptation_profile: dict[str, Any],
    plan: GrammarTargetPlan | None = None,
    construction_id: str | None = None,
    discourse_target: str | None = None,
) -> LearningObjectiveBundle:
    if plan is None:
        if construction_id is None:
            plan = GrammarCurriculumAgent().plan(
                GrammarCurriculumRequest(
                    learner_id=learner_id,
                    goal=goal,
                    adaptation_level=str(adaptation_profile.get("overall_level", "developing")),
                )
            )
        else:
            policy = grammar_generation_policy(construction_id)
            target_facets = policy.target_facets[:1]
            plan = GrammarTargetPlan(
                construction_id=construction_id,
                discourse_target=discourse_target or policy.discourse_target,
                target_facets=target_facets,
                task_strategies=_compatible_task_strategies(policy, target_facets),
                learner_gap=policy.learner_gap,
                reason_codes=("explicit_target",),
            )
    if not source_asset_ids:
        raise ValueError("personalized_objective_requires_source_assets")
    level = str(adaptation_profile.get("overall_level", "developing"))
    reading_target = "evidence_boundary"
    construction = load_grammar_catalog().by_id(plan.construction_id)
    goal_evidence = goal.strip() or plan.learner_gap
    grammar_target = TargetGrammarStructure(
        target_id=plan.construction_id,
        construction_id=plan.construction_id,
        construction_version=construction.version,
        target_facets=plan.target_facets,
        task_strategies=plan.task_strategies,
        selection_reason_codes=plan.reason_codes,
        transfer_requirement=grammar_transfer_requirement(plan.construction_id),
        learner_gap=plan.learner_gap,
        evidence=(
            SourceSpan(
                source_id="personalization_goal",
                source_version=stable_content_hash(goal_evidence),
                start=0,
                end=len(goal_evidence),
                text_quote=goal_evidence,
            ),
        ),
    )
    return LearningObjectiveBundle(
        objective_bundle_id=f"objective_{material_id}",
        learner_id=learner_id,
        source_asset_ids=tuple(dict.fromkeys(source_asset_ids)),
        target_grammar_structures=(grammar_target,),
        target_discourse_moves=(plan.discourse_target,),
        reading_skill_targets=(reading_target,),
        difficulty_constraints=DifficultyConstraints(
            lexical_band=level,
            syntax_band=level,
            discourse_band=level,
            estimated_minutes=12,
        ),
        reading_question_guidance=_reading_question_guidance(adaptation_profile),
        generation_adaptation_profile=adaptation_profile or None,
        required_evidence=(
            RequiredEvidence(target_id=plan.discourse_target, evidence_kind="discourse"),
            RequiredEvidence(target_id=reading_target, evidence_kind="reading_skill"),
            RequiredEvidence(target_id=plan.construction_id, evidence_kind="grammar"),
        ),
        uncertainty=(),
        version=1,
    )


def imported_article_target_plan(
    paragraphs: list[str],
) -> tuple[GrammarTargetPlan, str, str, int]:
    """Select a uniquely locatable reviewed policy target from learner-owned text."""

    policies_by_anchor_specificity = sorted(
        (policy for policy in GENERATION_POLICIES if policy.imported_article_safe),
        key=lambda policy: (
            -len(policy.canonical_anchor.split()),
            -len(policy.canonical_anchor),
            policy.priority,
        ),
    )
    for policy in policies_by_anchor_specificity:
        pattern = rf"\b{re.escape(policy.canonical_anchor)}\b"
        matches = [
            (index, match.group(0))
            for index, paragraph in enumerate(paragraphs)
            for match in re.finditer(pattern, paragraph, flags=re.IGNORECASE)
        ]
        if len(matches) == 1:
            paragraph_index, actual_anchor = matches[0]
            target_facets = policy.target_facets[:1]
            return (
                GrammarTargetPlan(
                    construction_id=policy.construction_id,
                    discourse_target=policy.discourse_target,
                    target_facets=target_facets,
                    task_strategies=_compatible_task_strategies(policy, target_facets),
                    learner_gap=policy.learner_gap,
                    reason_codes=("imported_article_unique_anchor",),
                ),
                actual_anchor,
                _match_anchor_case(policy.replacement_anchor, actual_anchor),
                paragraph_index,
            )
    raise ValueError("imported_article_grammar_target_unavailable")
