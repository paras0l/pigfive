from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    generated_article_grammar_target,
    imported_article_target_plan,
)
from pigfive.agent.runtime.langgraph_runtime import GRAPH_VERSION
from pigfive.agent.workflows import personalized_generation
from pigfive.agent.workflows.personalized_article_repair import (
    apply_concession_repair,
    duplicate_concession_repair,
)
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_content_graph import (
    RepairInstruction,
    build_personalized_content_graph,
)
from pigfive.agent.workflows.personalized_graph import decide_personalized_review
from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedQuestionRepair,
    PersonalizedQuestionRepairsOutput,
    PersonalizedReadingOutput,
)
from pigfive.agent.workflows.personalized_package import (
    build_imported_article,
    build_question_artifacts,
)
from pigfive.agent.workflows.personalized_question_repair import (
    QuestionRepairUnavailable,
    apply_question_repairs,
    plan_question_repair,
)
from pigfive.materials.content_quality import (
    LearningObjectiveBundle,
    QualityIssueCode,
    QualityReport,
    QualityResult,
    QualitySeverity,
    ReadingQuestionArtifact,
)

_OPENING = "The museum decided to print a new guide before the summer exhibition."
_CONCESSION = "Although the paper was costly, the museum kept the longer guide."
_CLOSING = "Visitors received the new guide at the exhibition entrance."
_QUOTED = 'The editor circled the word "although" because it had been misspelled.'
_ALTERNATIVE = "Volunteers collected the corrected pages on Tuesday."


@pytest.fixture
def objective() -> LearningObjectiveBundle:
    return build_objective_bundle(
        material_id="material_repair",
        learner_id="learner_repair",
        source_asset_ids=["source_repair"],
        goal="Read and recognize a concession in context",
        adaptation_profile={},
        construction_id="clause.adverbial.concession.although.v1",
    )


def test_question_repair_locks_a_new_sentence_and_preserves_other_questions() -> None:
    paragraphs = [_OPENING, f"{_QUOTED} {_ALTERNATIVE}", f"{_CONCESSION} {_CLOSING}"]
    objective, article = imported_fixture(paragraphs)
    original = deterministic_assessment(article=article, objective=objective)
    plan = plan_question_repair(
        paragraphs,
        original.questions,
        required_fixes=["question_bank[1].correct_answer: A quoted word does not signal contrast."],
        attempt=1,
    )
    assert list(plan.evidence_by_index) == [1]
    evidence = plan.evidence_by_index[1]
    assert evidence.evidence_quote == _ALTERNATIVE
    assert evidence.evidence_paragraph_index == 1
    draft = repaired_detail_question()
    repaired = apply_question_repairs(
        original.questions, plan, PersonalizedQuestionRepairsOutput(questions=[draft])
    )
    assert repaired[0] == original.questions[0]
    assert repaired[2] == original.questions[2]
    assert repaired[1].evidence_quote == _ALTERNATIVE
    assert repaired[1].answer_option_id == "C"

    with pytest.raises(QuestionRepairUnavailable, match="question_repair_scope_mismatch"):
        apply_question_repairs(
            original.questions,
            plan,
            PersonalizedQuestionRepairsOutput(
                questions=[draft, draft.model_copy(update={"question_index": 0})]
            ),
        )


@pytest.mark.parametrize(
    "ambiguous",
    [_QUOTED, "Although the doors were open, readers left because the lights went out."],
)
def test_repair_rejects_relationship_questions_on_ambiguous_evidence(
    ambiguous: str,
) -> None:
    paragraphs = [_OPENING, ambiguous, _CONCESSION]
    objective, article = imported_fixture(paragraphs)
    original = deterministic_assessment(article=article, objective=objective)
    plan = plan_question_repair(
        paragraphs,
        original.questions,
        required_fixes=["question_bank[1].correct_answer: The relationship is not supported."],
        attempt=1,
    )
    assert plan.evidence_by_index[1].detail_only
    wrong_relation = repaired_detail_question().model_copy(
        update={"question_type": "evidence_reasoning"}
    )
    with pytest.raises(QuestionRepairUnavailable, match="question_repair_ambiguous_relationship"):
        apply_question_repairs(
            original.questions, plan, PersonalizedQuestionRepairsOutput(questions=[wrong_relation])
        )


def imported_fixture(paragraphs: list[str]) -> tuple[LearningObjectiveBundle, dict[str, Any]]:
    plan, _, _, _ = imported_article_target_plan(paragraphs)
    objective = build_objective_bundle(
        material_id="material_repair",
        learner_id="learner_repair",
        source_asset_ids=["source_repair"],
        goal="Read and recognize a concession in context",
        adaptation_profile={},
        plan=plan,
    )
    article = build_imported_article(
        material_id="material_repair",
        objective=objective,
        title="A new guide",
        paragraphs=paragraphs,
        focus_points=[],
    )
    return objective, article


def repaired_detail_question() -> PersonalizedQuestionRepair:
    return PersonalizedQuestionRepair.model_validate(
        {
            "question_index": 1,
            "question_type": "detail_comprehension",
            "difficulty_tier": "standard",
            "stem": "On which day did the volunteers collect the corrected pages?",
            "options": [
                {"option_id": "A", "text": "Monday", "error_mechanism": "moves the date earlier"},
                {"option_id": "B", "text": "Wednesday", "error_mechanism": "moves the date later"},
                {"option_id": "C", "text": "Tuesday"},
            ],
            "answer_option_id": "C",
            "hints": [
                "Find the sentence about the volunteers.",
                "Locate the action they performed.",
                "Look for the time expression next to that action.",
                "Eliminate dates that do not match the time expression.",
            ],
            "public_explanation": "The sentence explicitly gives the day of the collection.",
        }
    )


def test_duplicate_concession_repair_keeps_the_target_in_the_second_paragraph(
    objective: LearningObjectiveBundle,
) -> None:
    repeated = "Although the design was ready, the editor waited for the corrected pages."
    draft = PersonalizedReadingOutput(
        title="A new guide",
        paragraphs=[f"{_OPENING} {repeated} {_ALTERNATIVE}", _CONCESSION, _CLOSING],
        focus_points=["Recognize the concessive clause."],
        source_titles=["A source retained in the draft"],
    )
    with pytest.raises(ValueError, match="personalized_article_grammar_target_not_unique"):
        generated_article_grammar_target(paragraphs=draft.paragraphs, objective=objective)
    repair = duplicate_concession_repair(draft.paragraphs, objective)
    assert repair is not None
    assert repair.paragraph_index == 0
    assert repair.sentence == repeated
    rewritten = "The design was ready. Even so, the editor waited for the corrected pages."
    output = apply_concession_repair(draft, repair, rewritten)
    assert output == draft.model_copy(
        update={"paragraphs": [f"{_OPENING} {rewritten} {_ALTERNATIVE}", _CONCESSION, _CLOSING]}
    )
    target = generated_article_grammar_target(paragraphs=output.paragraphs, objective=objective)
    assert target[:2] == (1, "Although")
    assert duplicate_concession_repair([_OPENING, _CONCESSION, _QUOTED], objective) is None
    assert (
        duplicate_concession_repair([repeated, _CONCESSION, f"{_CLOSING} {repeated}"], objective)
        is None
    )


@pytest.mark.asyncio
async def test_unavailable_question_repair_cannot_release_the_rejected_draft() -> None:
    material_id = "material_repair"
    objective, article = imported_fixture([_OPENING, _QUOTED, _CONCESSION])
    drafts = deterministic_assessment(article=article, objective=objective)
    questions = build_question_artifacts(
        material_id=material_id, objective=objective, article=article, assessment=drafts
    )
    repairs = []

    def generate_questions(
        *_: object, repair_instruction: RepairInstruction | None
    ) -> tuple[ReadingQuestionArtifact, ...]:
        if repair_instruction is not None:
            repairs.append(repair_instruction["attempt"])
            raise QuestionRepairUnavailable("question_repair_no_complete_evidence")
        return questions

    report = QualityReport(
        report_id="fix_answer",
        artifact_id=article["artifact"]["artifact_id"],
        validator_id="scripted_gate",
        validator_version="v1",
        result=QualityResult.REVISE,
        issue_code=QualityIssueCode.QUESTION_NOT_ANSWERABLE,
        repair_scope=("question_bank",),
        severity=QualitySeverity.ERROR,
        confidence=1,
    )
    review = Mock(return_value=(report,))
    publish = Mock()
    observe = AsyncMock()
    graph = build_personalized_content_graph(
        article_generator=lambda *_: article,
        question_generator=generate_questions,
        quality_validator=review,
        review_decider=decide_personalized_review,
        publisher=publish,
        checkpointer=InMemorySaver(),
        observe_step=observe,
    )
    result = await graph.ainvoke(
        {"objective_bundle": objective.model_dump(mode="json"), "graph_version": GRAPH_VERSION},
        {"configurable": {"thread_id": "unavailable-question-repair"}},
    )
    assert result["workflow_status"] == "rejected"
    assert result["question_revision"] == 0
    assert repairs == [1, 2]
    review.assert_called_once()
    publish.assert_not_called()
    routes = [call.args for call in observe.await_args_list if call.args[2] is not None]
    assert routes == [
        ("quality", "finished", "review"),
        ("review", "finished", "question"),
        ("quality", "reused", "review"),
        ("review", "finished", "question"),
        ("quality", "reused", "review"),
        ("review", "finished", "end"),
    ]
    assert ("question", "reused", None) in [call.args for call in observe.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("still_repeated", [False, True])
async def test_article_retry_uses_one_scoped_rewrite_and_checks_the_entire_result(
    monkeypatch: pytest.MonkeyPatch, objective: LearningObjectiveBundle, still_repeated: bool
) -> None:
    repeated = "Although the design was ready, the editor waited for the corrected pages."
    draft = PersonalizedReadingOutput(
        title="A new guide",
        paragraphs=[_OPENING, _CONCESSION, f"{repeated} {_CLOSING}"],
        focus_points=["Recognize the concessive clause."],
    )
    replacement = (
        repeated if still_repeated else "The editor waited despite the design being ready."
    )
    generate = AsyncMock(return_value=draft)
    rewrite = AsyncMock(return_value=replacement)
    complete = AsyncMock()
    release = AsyncMock()
    adapter = SimpleNamespace(rewrite_repeated_concession=rewrite)
    for name, replacement_fn in {
        "_reserve_or_load_model_invocation": AsyncMock(return_value=None),
        "_record_event": AsyncMock(),
        "_complete_material_model_invocation": complete,
        "_release_model_invocation": release,
        "get_settings": lambda: SimpleNamespace(model_adapter="ollama"),
        "generate_personalized_reading": generate,
        "personalized_reading_adapter": lambda _: adapter,
    }.items():
        monkeypatch.setattr(personalized_generation, name, replacement_fn)
    kwargs = {
        "material_id": "material_repair",
        "revision": 0,
        "contexts": (),
        "goal": "Recognize a concession",
        "adaptation_profile": {},
        "objective": objective,
    }
    if still_repeated:
        with pytest.raises(ValueError, match="personalized_article_grammar_target_not_unique"):
            await personalized_generation._cached_personalized_reading(**kwargs)
        complete.assert_not_called()
        release.assert_awaited_once()
    else:
        result = await personalized_generation._cached_personalized_reading(**kwargs)
        assert result.paragraphs == [_OPENING, _CONCESSION, f"{replacement} {_CLOSING}"]
        complete.assert_awaited_once()
        release.assert_not_called()
    generate.assert_awaited_once()
    rewrite.assert_awaited_once_with(paragraph=draft.paragraphs[2], sentence=repeated)
