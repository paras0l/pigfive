from hypothesis import given
from hypothesis import strategies as st
from pigfive.agent.tools.level_assessment_tools import plan_evidence_constraint
from pigfive.progress.assessment_domain import (
    AdaptationLevel,
    AssessmentDimension,
    AssessmentReasonCode,
    EvidenceConflict,
    PlanEvidenceConstraintInput,
    reading_recommendation_dimensions,
)
from pigfive.progress.learner_profile_routes import _constraint_view
from pigfive.progress.stable_evidence import EvidenceLevel, can_describe_stable_mastery


@given(st.sampled_from(EvidenceLevel))
def test_stable_mastery_requires_delayed_independent_evidence(level: EvidenceLevel) -> None:
    assert can_describe_stable_mastery(level) is (level is EvidenceLevel.DELAYED_INDEPENDENT)


def test_next_evidence_targets_are_reading_dimensions() -> None:
    request = PlanEvidenceConstraintInput(
        missing_dimensions=(
            AssessmentDimension.VOCABULARY,
            AssessmentDimension.WRITTEN_EXPRESSION,
        ),
        conflicts=(
            EvidenceConflict(
                conflict_code=AssessmentReasonCode.EVIDENCE_CONFLICT,
                dimensions=(AssessmentDimension.WRITTEN_EXPRESSION, AssessmentDimension.GRAMMAR),
                evidence_ref_ids=("previous", "current"),
            ),
        ),
        current_training_stage="wrap_up",
        allowed_difficulty_tiers=(AdaptationLevel.DEVELOPING,),
        allowed_question_types=("vocabulary_in_context", "grammar_cloze"),
    )
    result = plan_evidence_constraint(request)
    assert result.data is not None
    assert result.data.target_dimensions == (
        AssessmentDimension.VOCABULARY,
        AssessmentDimension.GRAMMAR,
    )
    assert result.data.minimum_delay_hours == 24

    writing_only = request.model_copy(
        update={"missing_dimensions": (AssessmentDimension.WRITTEN_EXPRESSION,), "conflicts": ()}
    )
    result = plan_evidence_constraint(writing_only)
    assert result.data is not None
    assert result.data.target_dimensions == (AssessmentDimension.READING_COMPREHENSION,)


def test_profile_filters_writing_from_stored_recommendations() -> None:
    assert reading_recommendation_dimensions(["written_expression"]) == []
    assert _constraint_view({"target_dimensions": ["written_expression"]}) is None
    constraint = _constraint_view(
        {
            "target_dimensions": ["written_expression", "grammar"],
            "minimum_delay_hours": 24,
        }
    )
    assert constraint is not None
    assert constraint.target_dimensions == ["grammar"]
    assert constraint.minimum_delay_hours == 24
