import pytest
from pigfive.agent.workflows.intensive_reading_react import (
    IntensiveReadingEvidence,
    TeachingAction,
    TeachingComponent,
    build_intensive_reading_agent_plan,
)


def _evidence(**updates: object) -> IntensiveReadingEvidence:
    values: dict[str, object] = {
        "analysis_status": "review_required",
        "focus": "syntax",
        "component_count": 3,
        "component_map_status": "complete",
        "component_map_reason_codes": (),
        "grammar_structure_count": 2,
        "grammar_point_count": 0,
        "collocation_count": 0,
        "vocabulary_count": 0,
        "knowledge_categories": (),
        "translation_issue_kinds": ("structure",),
        "has_translation": True,
        "has_translation_review": True,
    }
    values.update(updates)
    return IntensiveReadingEvidence(**values)  # type: ignore[arg-type]


def test_structure_gap_selects_component_mapping_with_bounded_trace() -> None:
    plan = build_intensive_reading_agent_plan(_evidence())

    assert plan.skill_id == "reading.sentence_analysis.component_mapping"
    assert plan.family_id == "reading.sentence_analysis"
    assert plan.variant_id == "component_mapping"
    assert plan.skill_version == "1.0.0"
    assert len(plan.steps) == 4
    assert plan.steps[1].action is TeachingAction.INSPECT_SENTENCE_STRUCTURE
    assert plan.steps[-1].action is TeachingAction.COMPOSE_UI_PLAN
    assert {item.component for item in plan.ui_components} >= {
        TeachingComponent.SENTENCE_STRUCTURE_MAP,
        TeachingComponent.TRANSLATION_REVIEW,
        TeachingComponent.SELF_CHECK,
    }


def test_translation_only_gap_selects_reconstruction_and_omits_unavailable_cards() -> None:
    plan = build_intensive_reading_agent_plan(
        _evidence(
            focus="context",
            component_count=0,
            component_map_status="not_requested",
            grammar_structure_count=0,
            translation_issue_kinds=("omission", "tone"),
        )
    )

    assert plan.skill_id == "reading.sentence_analysis.translation_reconstruction"
    assert plan.family_id == "reading.sentence_analysis"
    assert plan.variant_id == "translation_reconstruction"
    assert plan.steps[1].action is TeachingAction.INSPECT_TRANSLATION_RECONSTRUCTION
    assert [item.component for item in plan.ui_components] == [
        TeachingComponent.TRANSLATION_REVIEW,
        TeachingComponent.SELF_CHECK,
    ]


def test_incomplete_structure_map_is_replaced_by_a_degradation_notice() -> None:
    plan = build_intensive_reading_agent_plan(
        _evidence(
            component_count=0,
            component_map_status="omitted",
            component_map_reason_codes=("clause_predicate_missing:1",),
        )
    )

    components = [item.component for item in plan.ui_components]
    assert TeachingComponent.SENTENCE_STRUCTURE_MAP not in components
    assert TeachingComponent.DEGRADATION_NOTICE in components
    assert plan.skill_id == "reading.sentence_analysis.component_mapping"


@pytest.mark.parametrize(
    ("updates", "expected_skill", "expected_variant"),
    (
        (
            {
                "focus": "context",
                "component_count": 0,
                "translation_issue_kinds": (),
                "grammar_point_count": 1,
                "knowledge_categories": ("grammar",),
            },
            "reading.sentence_analysis.grammar_depth",
            "grammar_depth",
        ),
        (
            {
                "focus": "context",
                "component_count": 0,
                "translation_issue_kinds": (),
                "collocation_count": 1,
                "knowledge_categories": ("collocation",),
            },
            "reading.sentence_analysis.collocation_focus",
            "collocation_focus",
        ),
    ),
)
def test_each_supported_focus_resolves_a_published_variant(
    updates: dict[str, object], expected_skill: str, expected_variant: str
) -> None:
    plan = build_intensive_reading_agent_plan(_evidence(**updates))

    assert plan.skill_id == expected_skill
    assert plan.family_id == "reading.sentence_analysis"
    assert plan.variant_id == expected_variant
    assert plan.skill_version == "1.0.0"


def test_abstained_analysis_terminates_without_skill_or_ui_expansion() -> None:
    plan = build_intensive_reading_agent_plan(
        _evidence(
            analysis_status="abstained",
            component_count=0,
            grammar_structure_count=0,
            translation_issue_kinds=(),
            has_translation=False,
            has_translation_review=False,
        )
    )

    assert plan.status == "abstained"
    assert [step.action for step in plan.steps] == [
        TeachingAction.COMPARE_LEARNER_ATTEMPT,
        TeachingAction.ABSTAIN,
    ]
    assert plan.ui_components[-1].component is TeachingComponent.DEGRADATION_NOTICE
