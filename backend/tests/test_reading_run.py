from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.errors import DomainError
from pigfive.reading.matching import (
    ConservativeMaterialMatcher,
    MatchDecision,
    MaterialCandidate,
    least_recent_material_candidates,
)
from pigfive.reading.models import LearnerProfileSnapshot, TaskType
from pigfive.reading.repository import _profile_from_json, _profile_to_json
from pigfive.reading.run import (
    AdvanceVerticalSliceRun,
    CompleteVerticalSliceRun,
    CreateVerticalSliceRun,
    DifficultyRating,
    RecordDifficultyFeedback,
    ReserveNextTask,
    RunKind,
    RunStage,
    VerticalSliceRun,
)
from pigfive.reading.workspace_projection import run_view

NOW = datetime(2026, 7, 16, 18, tzinfo=UTC)
TASK_ID = "task_matched_reading_0001"
CONTENT_VERSION_ID = "matched_reading_01_v1"


def _profile() -> LearnerProfileSnapshot:
    return LearnerProfileSnapshot(
        learner_snapshot_id="learner_snapshot_run_0001",
        evidence_count=0,
        confidence_band="low",
        created_at=NOW,
    )


def _decision() -> MatchDecision:
    return MatchDecision(
        decision_id="match_decision_0001",
        learner_snapshot_id=_profile().learner_snapshot_id,
        candidate_version_ids=(CONTENT_VERSION_ID, "matched_reading_02_v1"),
        selected_content_version_id=CONTENT_VERSION_ID,
        policy_version="reading_practice_match_v2",
        conservative=True,
        reason_codes=("profile_evidence_still_low",),
        created_at=NOW,
    )


def _run() -> VerticalSliceRun:
    return VerticalSliceRun.create(
        CreateVerticalSliceRun(
            workflow_run_id="workflow_run_slice_0001",
            learner_id="learner_test_0001",
            learner_profile=_profile(),
            initial_task_id=TASK_ID,
            initial_content_version_id=CONTENT_VERSION_ID,
            predecessor_run_id=None,
            initial_match_decision=_decision(),
            now=NOW,
        )
    ).run


def _advance(
    run: VerticalSliceRun,
    *,
    completed_task_id: str = TASK_ID,
    ended_early: bool = False,
) -> VerticalSliceRun:
    return run.advance(
        AdvanceVerticalSliceRun(
            expected_version=run.version,
            completed_task_id=completed_task_id,
            completed_task_version=4,
            highest_hint_level=0,
            now=NOW + timedelta(minutes=1),
            ended_early=ended_early,
        )
    ).run


def test_first_run_starts_with_a_regular_article_and_wraps_after_one_reading() -> None:
    run = _run()
    assert run.run_kind is RunKind.PRACTICE
    assert run.stage is RunStage.MATCHED_READING
    assert run.current_task is not None and run.current_task.task_type is TaskType.MATCHED_READING
    assert run.match_decisions == (_decision(),)

    run = _advance(run)
    assert run.stage is RunStage.WRAP_UP
    assert run.current_task is None
    assert run.completion_gaps() == (
        "difficulty_feedback_or_explicit_skip",
        "next_task_placeholder",
    )
    run = run.record_difficulty_feedback(
        RecordDifficultyFeedback(
            expected_version=run.version,
            rating=DifficultyRating.MATCHED,
            skipped=False,
            now=NOW + timedelta(minutes=2),
        )
    ).run
    run = run.reserve_next_task(
        ReserveNextTask(
            expected_version=run.version,
            placeholder_id="next_task_placeholder_0001",
            planned_task_type=TaskType.MATCHED_READING,
            reason_code="continue_matched_practice",
            now=NOW + timedelta(minutes=3),
        )
    ).run
    completed = run.complete(CompleteVerticalSliceRun(run.version, NOW + timedelta(minutes=4))).run

    assert completed.stage is RunStage.COMPLETED
    assert completed.completion_gaps() == ()
    assert len(completed.task_refs) == 1
    assert completed.task_refs[0].completed_at is not None


@pytest.mark.parametrize("stage", [RunStage.CALIBRATION_A, RunStage.CALIBRATION_B])
def test_existing_calibration_article_projects_as_reading_and_wraps_without_another_task(
    stage: RunStage,
) -> None:
    run = _run()
    legacy_ref = replace(
        run.task_refs[0],
        role=stage,
        task_type=TaskType.CALIBRATION_READING,
        content_version_id="calibration_reading_a_v1",
    )
    run = replace(
        run,
        run_kind=RunKind.FIRST_EXPERIENCE,
        stage=stage,
        task_refs=(legacy_ref,),
        match_decisions=(),
    )
    view = run_view(run)
    assert view.run_kind == "practice"
    assert view.stage == view.task_refs[0].role == view.task_refs[0].task_type == "matched_reading"
    assert view.current_task_id == TASK_ID

    wrapped = _advance(run)
    assert wrapped.stage is RunStage.WRAP_UP
    assert wrapped.task_refs == (
        replace(
            legacy_ref,
            completed_at=NOW + timedelta(minutes=1),
            completed_task_version=4,
            highest_hint_level=0,
        ),
    )
    assert wrapped.completion_gaps() == (
        "difficulty_feedback_or_explicit_skip",
        "next_task_placeholder",
    )


def test_run_preserves_ended_early_as_distinct_completion_evidence() -> None:
    run = _advance(_run(), ended_early=True)
    assert run.task_refs[0].completed_at is not None
    assert run.task_refs[0].ended_early


def test_run_rejects_completion_for_another_task() -> None:
    with pytest.raises(DomainError) as wrong_task:
        _advance(_run(), completed_task_id="task_not_current_0001")
    assert wrong_task.value.code is PublicErrorCode.SESSION_CONFLICT


def test_old_profile_keeps_the_question_already_seen_in_its_article(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encoded = _profile_to_json(_profile())
    assert "exam_track" not in encoded and "target_score" not in encoded
    assert _profile_from_json(encoded) == _profile()
    old = _profile_from_json(
        dict(
            encoded,
            evidence_count=3,
            language_background={"self_reported_level": "developing"},
            target_score=85,
        )
    )
    catalog = LocalContentCatalog()
    monkeypatch.setattr(
        catalog,
        "learner_item",
        lambda _: {
            "question_bank": [
                {"difficulty_tier": "foundation"},
                {"difficulty_tier": "standard"},
                {"difficulty_tier": "advanced"},
            ]
        },
    )
    question = catalog.reading_question_for(CONTENT_VERSION_ID, TASK_ID, old)
    assert question["difficulty_tier"] == "advanced"


def _candidates() -> tuple[MaterialCandidate, ...]:
    base = MaterialCandidate(
        content_id="matched_reading_01",
        content_version_id=CONTENT_VERSION_ID,
        topic_familiarity="high",
        word_count=351,
        vocabulary_load="moderate",
        syntax_load="moderate",
        evidence_distance="cross_paragraph",
        estimated_minutes=12,
    )
    return (
        base,
        replace(
            base,
            content_id="matched_reading_02",
            content_version_id="matched_reading_02_v1",
            topic_familiarity="medium",
            word_count=352,
        ),
    )


def test_matcher_prefers_familiar_material_when_evidence_is_uncertain() -> None:
    decision = ConservativeMaterialMatcher().select(
        decision_id="match_decision_0001",
        profile=_profile(),
        candidates=_candidates(),
        now=NOW,
        previous_hint_level=3,
    )

    assert decision.selected_content_version_id == CONTENT_VERSION_ID
    assert decision.conservative is True
    assert "high_hint_dependency_observed" in decision.reason_codes


def test_matcher_allows_moderate_novelty_after_independent_reading() -> None:
    profile = replace(
        _profile(),
        current_level="independent",
        evidence_count=4,
        confidence_band="medium",
    )
    decision = ConservativeMaterialMatcher().select(
        decision_id="match_decision_0002",
        profile=profile,
        candidates=_candidates(),
        now=NOW,
        previous_hint_level=0,
    )

    assert decision.selected_content_version_id == "matched_reading_02_v1"
    assert decision.conservative is False
    assert "moderate_topic_novelty_allowed" in decision.reason_codes


def test_exposure_control_prefers_unseen_then_least_recent_material() -> None:
    first, second = _candidates()
    third = replace(
        first,
        content_id="matched_reading_03",
        content_version_id="matched_reading_03_v1",
    )
    candidates = (first, second, third)

    assert least_recent_material_candidates(
        candidates,
        ("matched_reading_02_v1", CONTENT_VERSION_ID),
    ) == (third,)
    assert least_recent_material_candidates(
        candidates,
        (
            "matched_reading_03_v1",
            CONTENT_VERSION_ID,
            "matched_reading_02_v1",
        ),
    ) == (second,)
