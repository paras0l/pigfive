"""Bounded evidence-driven teaching decisions for intensive sentence analysis."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from pigfive.agent.contracts.teaching import (
    IntensiveReadingAgentPlan,
    IntensiveReadingEvidence,
    TeachingAction,
    TeachingComponent,
    TeachingStep,
    UIComponentPlan,
)

_STRUCTURE_ISSUES = frozenset({"structure", "scope", "logic"})
_TRANSLATION_ISSUES = frozenset({"omission", "tone"})


@dataclass(frozen=True, slots=True)
class _SkillIdentity:
    version: str
    family_id: str | None
    variant_id: str | None


def build_intensive_reading_agent_plan(
    evidence: IntensiveReadingEvidence,
) -> IntensiveReadingAgentPlan:
    """Run a bounded Observe/Decide/Act policy over already validated evidence."""

    observations = _observation_codes(evidence)
    steps = [
        TeachingStep(
            index=1,
            action=TeachingAction.COMPARE_LEARNER_ATTEMPT,
            reason_code="learner_attempt_compared",
            observation_codes=observations,
        )
    ]
    if evidence.analysis_status == "abstained":
        steps.append(
            TeachingStep(2, TeachingAction.ABSTAIN, "analysis_evidence_insufficient", observations)
        )
        fallback_components: list[UIComponentPlan] = []
        if evidence.has_translation or evidence.has_translation_review:
            fallback_components.append(
                UIComponentPlan(
                    TeachingComponent.TRANSLATION_REVIEW,
                    1,
                    "conservative_translation_artifact_available",
                    ("translation", "translation_review"),
                )
            )
        fallback_components.append(
            UIComponentPlan(
                TeachingComponent.DEGRADATION_NOTICE,
                2,
                "analysis_evidence_insufficient",
                ("boundary_note", "reason_code"),
            )
        )
        skill = _latest_skill_identity("reading.sentence_skeleton")
        return IntensiveReadingAgentPlan(
            protocol_version="1.0.0",
            status="abstained",
            skill_id="reading.sentence_skeleton",
            skill_version=skill.version,
            family_id=skill.family_id,
            variant_id=skill.variant_id,
            trigger_reason="validated_evidence_unavailable",
            steps=tuple(steps),
            ui_components=tuple(fallback_components),
        )

    action, skill_id, trigger = _select_teaching_focus(evidence)
    steps.append(TeachingStep(2, action, trigger, observations))
    steps.append(
        TeachingStep(
            3,
            TeachingAction.SELECT_LEARNING_SKILL,
            trigger,
            (f"skill:{skill_id}",),
        )
    )
    components = _component_plan(evidence, action)
    steps.append(
        TeachingStep(
            4,
            TeachingAction.COMPOSE_UI_PLAN,
            "ui_plan_composed_from_validated_artifacts",
            tuple(f"component:{item.component.value}" for item in components),
        )
    )
    skill = _latest_skill_identity(skill_id)
    return IntensiveReadingAgentPlan(
        protocol_version="1.0.0",
        status="resolved",
        skill_id=skill_id,
        skill_version=skill.version,
        family_id=skill.family_id,
        variant_id=skill.variant_id,
        trigger_reason=trigger,
        steps=tuple(steps),
        ui_components=components,
    )


def _select_teaching_focus(
    evidence: IntensiveReadingEvidence,
) -> tuple[TeachingAction, str, str]:
    issues = set(evidence.translation_issue_kinds)
    structure_gap = bool(issues & _STRUCTURE_ISSUES) or evidence.component_map_status == "omitted"
    has_grammar_lesson = (
        evidence.grammar_point_count > 0 and "grammar" in evidence.knowledge_categories
    )
    if has_grammar_lesson and not structure_gap:
        return (
            TeachingAction.INSPECT_GRAMMAR_DEPTH,
            "reading.sentence_analysis.grammar_depth",
            "grammar_rule_gap_detected",
        )
    if structure_gap or (evidence.focus == "syntax" and evidence.component_count > 0):
        return (
            TeachingAction.INSPECT_SENTENCE_STRUCTURE,
            "reading.sentence_analysis.component_mapping",
            "structure_or_scope_gap_detected",
        )
    if (
        evidence.collocation_count
        or evidence.vocabulary_count
        or "word_meaning" in issues
        or {"collocation", "vocabulary"} & set(evidence.knowledge_categories)
    ):
        return (
            TeachingAction.INSPECT_COLLOCATION,
            "reading.sentence_analysis.collocation_focus",
            "lexical_or_collocation_gap_detected",
        )
    if issues & _TRANSLATION_ISSUES or evidence.has_translation_review:
        return (
            TeachingAction.INSPECT_TRANSLATION_RECONSTRUCTION,
            "reading.sentence_analysis.translation_reconstruction",
            "translation_reconstruction_gap_detected",
        )
    return (
        TeachingAction.CONFIRM_COMPACT_MASTERY,
        "reading.sentence_skeleton",
        "no_high_impact_gap_detected",
    )


def _component_plan(
    evidence: IntensiveReadingEvidence,
    action: TeachingAction,
) -> tuple[UIComponentPlan, ...]:
    planned: list[UIComponentPlan] = []
    if evidence.component_map_status == "complete" and evidence.component_count:
        planned.append(
            UIComponentPlan(
                TeachingComponent.SENTENCE_STRUCTURE_MAP,
                1,
                "structure_artifacts_available",
                ("sentence_components", "grammar_structure"),
            )
        )
    elif evidence.component_map_status == "omitted":
        planned.append(
            UIComponentPlan(
                TeachingComponent.DEGRADATION_NOTICE,
                1,
                "sentence_component_map_omitted",
                ("component_map_status", "component_map_reason_codes"),
            )
        )
    if evidence.has_translation or evidence.has_translation_review:
        planned.append(
            UIComponentPlan(
                TeachingComponent.TRANSLATION_REVIEW,
                2,
                "translation_artifacts_available",
                ("translation", "translation_review"),
            )
        )
    if action is TeachingAction.INSPECT_GRAMMAR_DEPTH:
        planned.append(
            UIComponentPlan(
                TeachingComponent.COMPATIBLE_INSIGHTS,
                3,
                "grammar_rule_gap_detected",
                ("grammar_points",),
            )
        )
    if evidence.knowledge_categories:
        planned.append(
            UIComponentPlan(
                TeachingComponent.KNOWLEDGE_CARDS,
                3,
                "knowledge_cards_selected",
                ("knowledge_cards",),
            )
        )
    elif evidence.grammar_point_count or evidence.collocation_count or evidence.vocabulary_count:
        planned.append(
            UIComponentPlan(
                TeachingComponent.COMPATIBLE_INSIGHTS,
                3,
                "compatible_insights_selected",
                ("grammar_points", "collocations", "familiar_word_senses"),
            )
        )
    planned.append(
        UIComponentPlan(
            TeachingComponent.SELF_CHECK,
            4,
            "scaffold_fades_to_self_check",
            ("next_check",),
        )
    )
    if action is TeachingAction.CONFIRM_COMPACT_MASTERY:
        planned = [
            item for item in planned if item.component is not TeachingComponent.KNOWLEDGE_CARDS
        ]
    return tuple(planned[:6])


def _observation_codes(evidence: IntensiveReadingEvidence) -> tuple[str, ...]:
    codes = [f"focus:{evidence.focus}", f"status:{evidence.analysis_status}"]
    if evidence.component_count:
        codes.append("sentence_components_available")
    codes.append(f"component_map:{evidence.component_map_status}")
    codes.extend(f"component_map_reason:{code}" for code in evidence.component_map_reason_codes)
    if evidence.translation_issue_kinds:
        codes.extend(f"translation_issue:{kind}" for kind in evidence.translation_issue_kinds)
    if evidence.knowledge_categories:
        codes.extend(f"knowledge:{kind}" for kind in evidence.knowledge_categories)
    if len(codes) == 2:
        codes.append("no_high_confidence_teaching_artifact")
    return tuple(codes)


@lru_cache(maxsize=1)
def _skill_catalog_identities() -> dict[str, _SkillIdentity]:
    """Resolve identities from the published SKILL.md catalog instead of constants."""

    from pigfive.agent.skills.catalog import build_learning_skill_registry
    from pigfive.agent.tools import runtime_registry

    registry = build_learning_skill_registry(runtime_registry)
    identities: dict[str, _SkillIdentity] = {}
    for entry in registry.catalog():
        current = identities.get(entry.skill_id)
        if current is not None and _semver(current.version) >= _semver(entry.version):
            continue
        identities[entry.skill_id] = _SkillIdentity(
            version=entry.version,
            family_id=entry.family_id,
            variant_id=entry.variant_id,
        )
    return identities


def _latest_skill_identity(skill_id: str) -> _SkillIdentity:
    try:
        return _skill_catalog_identities()[skill_id]
    except KeyError as exc:
        raise ValueError(f"intensive_reading_skill_not_published:{skill_id}") from exc


def _semver(version: str) -> tuple[int, int, int]:
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


__all__ = [
    "IntensiveReadingAgentPlan",
    "IntensiveReadingEvidence",
    "TeachingAction",
    "TeachingComponent",
    "TeachingStep",
    "UIComponentPlan",
    "build_intensive_reading_agent_plan",
]
