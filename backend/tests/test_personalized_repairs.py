from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pigfive.agent.agents.content_reviewer import (
    ContentQualityScores,
    ContentReviewIssue,
    ContentReviewResult,
)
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
from pigfive.agent.workflows.personalized_graph import (
    _check_question_tiers,
    _review_repair_scope,
    build_personalized_review_validation,
    decide_personalized_review,
)
from pigfive.agent.workflows.personalized_model_outputs import (
    FRESH_QUESTION_OUTPUT_CONTEXT,
    PersonalizedQuestionBankOutput,
    PersonalizedQuestionRepair,
    PersonalizedQuestionRepairsOutput,
    PersonalizedReadingOutput,
)
from pigfive.agent.workflows.personalized_package import (
    build_article,
    build_grammar_artifacts,
    build_imported_article,
    build_question_artifacts,
    structural_quality_reports,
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
from pydantic import ValidationError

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


def _review(*issues: ContentReviewIssue) -> ContentReviewResult:
    return ContentReviewResult(
        verdict="revise" if issues else "approve",
        scores=ContentQualityScores(**dict.fromkeys(ContentQualityScores.model_fields, 4)),
        issues=list(issues),
        summary="Review of the evidence and teaching goals for the supplied material.",
        limitations=["Review is limited to the supplied passage."],
    )


def test_frozen_question_guidance_uses_reading_tiers(objective: LearningObjectiveBundle) -> None:
    legacy = objective.model_dump(mode="json")
    assert "reading_question_guidance" not in legacy
    assert LearningObjectiveBundle.model_validate(legacy).model_dump(mode="json") == legacy
    adapted = build_objective_bundle(
        material_id="material_adapted",
        learner_id="learner_repair",
        source_asset_ids=["source_repair"],
        goal="Read words in context",
        adaptation_profile={
            "next_evidence_constraint": {
                "allowed_difficulty_tiers": ["foundation", "developing"],
                "allowed_question_types": ["vocabulary_in_context", "grammar_cloze"],
            }
        },
    )
    guidance = adapted.reading_question_guidance
    assert guidance is not None
    assert guidance.allowed_difficulty_tiers == ("foundation", "standard")
    assert guidance.preferred_question_types == ("vocabulary_in_context",)
    assert LearningObjectiveBundle.model_validate(adapted.model_dump(mode="json")) == adapted
    result = _check_question_tiers(
        _review(),
        [{"difficulty_tier": "standard"}, {"difficulty_tier": "advanced"}],
        guidance.allowed_difficulty_tiers,
    )
    assert not result.passes_release_gate()
    assert [issue.field_path for issue in result.issues] == ["question_bank[1].difficulty_tier"]


@pytest.mark.parametrize("path", ["paragraphs[1].text", "$.focus_points[2]"])
def test_mixed_review_repairs_blocking_upstream_issue_on_editable_article(path: str) -> None:
    upstream = ContentReviewIssue(
        severity="high",
        field_path=path,
        explanation="A teaching claim is unsupported by the text.",
        required_fix="Correct the unsupported teaching claim.",
    )
    question = ContentReviewIssue(
        severity="medium",
        field_path="question_bank[2].question_type",
        explanation="The marked inference can be lifted from a single sentence.",
        required_fix="Ask for a decision that requires combining information.",
    )
    result = _review(upstream, question)
    assert _review_repair_scope(result) == "article"
    assert _review_repair_scope(result, article_editable=False) == "question_bank"
    assert (
        _review_repair_scope(_review(upstream.model_copy(update={"severity": "low"}), question))
        == "question_bank"
    )


def test_diversity_score_below_gate_rebuilds_bank_even_with_one_indexed_issue() -> None:
    paragraphs = [_OPENING, _CONCESSION, _CLOSING]
    objective, article = imported_fixture(paragraphs)
    original = deterministic_assessment(article=article, objective=objective)
    issue = ContentReviewIssue(
        severity="medium",
        field_path="question_bank[2].question_type",
        explanation="The marked inference reads the same kind of fact as the second item.",
        required_fix="Copy this proposed rewrite of the final question.",
    )
    review = _review(issue)
    review.scores.question_diversity = 3
    report = QualityReport(
        report_id="fix_diversity",
        artifact_id=article["artifact"]["artifact_id"],
        validator_id="personalized_content_review_agent",
        validator_version="v1",
        result=QualityResult.REVISE,
        issue_code=QualityIssueCode.QUESTION_NOT_ANSWERABLE,
        repair_scope=("question_bank",),
        severity=QualitySeverity.ERROR,
        confidence=1,
    )
    decision = decide_personalized_review(
        {"article": article, "review_evidence": review.model_dump(mode="json")}, (report,)
    )
    plan = plan_question_repair(
        paragraphs, original.questions, required_fixes=decision["required_fixes"], attempt=1
    )
    assert plan.rebuild_bank
    assert decision["question_findings"][1] == f"{issue.field_path}: {issue.explanation}"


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
    invalid_fields = [{"path": "questions.0.hints", "code": "too_short"}]

    def generate_questions(
        *_: object, repair_instruction: RepairInstruction | None
    ) -> tuple[ReadingQuestionArtifact, ...]:
        if repair_instruction is not None:
            repairs.append(
                (repair_instruction["attempt"], repair_instruction.get("invalid_candidate_fields"))
            )
            raise QuestionRepairUnavailable(
                "question_repair_invalid_candidate", invalid_fields=invalid_fields
            )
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
    assert repairs == [(1, None), (2, invalid_fields)]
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


@pytest.mark.asyncio
async def test_focus_repair_preserves_article_text_questions_and_grammar(
    monkeypatch: pytest.MonkeyPatch, objective: LearningObjectiveBundle
) -> None:
    material_id = "material_repair"
    draft = PersonalizedReadingOutput(
        title="The museum guide",
        paragraphs=[_OPENING, _CONCESSION, _CLOSING],
        focus_points=["Find the word lengths in the passage."],
    )
    article = build_article(material_id=material_id, objective=objective, output=draft)
    assessment = deterministic_assessment(article=article, objective=objective)
    questions = Mock(
        return_value=build_question_artifacts(
            material_id=material_id, objective=objective, article=article, assessment=assessment
        )
    )
    grammar = Mock(
        return_value=build_grammar_artifacts(
            material_id=material_id,
            objective=objective,
            article=article,
            drafts=assessment.grammar_annotations,
        )
    )
    fixed_focus = "Recognize the concession about the cost of paper."
    generate = AsyncMock(
        return_value=PersonalizedReadingOutput(
            title="Rewritten title",
            paragraphs=[_OPENING, _CONCESSION, _ALTERNATIVE],
            focus_points=[fixed_focus],
        )
    )
    monkeypatch.setattr(personalized_generation, "generate_personalized_reading", generate)
    monkeypatch.setattr(
        personalized_generation, "_reserve_or_load_model_invocation", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(personalized_generation, "_complete_material_model_invocation", AsyncMock())

    async def generate_article(
        objective: LearningObjectiveBundle,
        key: str,
        repair_instruction: RepairInstruction | None = None,
        previous_article: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if repair_instruction is None:
            return article
        assert key.endswith(":r1")
        output = await personalized_generation._cached_personalized_reading(
            material_id=material_id,
            revision=1,
            contexts=(),
            goal="Recognize a concession",
            adaptation_profile={},
            objective=objective,
            repair_instruction=repair_instruction,
            previous_article=previous_article,
        )
        return build_article(material_id=material_id, objective=objective, output=output)

    def review(state: Any) -> dict[str, Any]:
        issues = (
            ()
            if state["article"]["focus_points"] == [fixed_focus]
            else (
                ContentReviewIssue(
                    severity="high",
                    field_path="focus_points[0]",
                    explanation="The word lengths is absent from the supplied text.",
                    required_fix="Name an actual focus supported by the text.",
                ),
            )
        )
        return build_personalized_review_validation(
            state=state,
            structural_report=structural_quality_reports(state)[0],
            result=_review(*issues),
        )

    observe, publish = AsyncMock(), Mock(return_value=material_id)
    graph = build_personalized_content_graph(
        article_generator=generate_article,
        question_generator=questions,
        language_generator=grammar,
        quality_validator=lambda *_: (),
        package_quality_validator=review,
        review_decider=decide_personalized_review,
        publisher=publish,
        observe_step=observe,
        checkpointer=InMemorySaver(),
    )
    result = await graph.ainvoke(
        {"objective_bundle": objective.model_dump(mode="json"), "graph_version": GRAPH_VERSION},
        {"configurable": {"thread_id": "focus-only"}},
    )
    assert result["workflow_status"] == "completed"
    assert result["article"] == {**article, "focus_points": [fixed_focus]}
    assert result["question_revision"] == result["grammar_revision"] == 0
    questions.assert_called_once()
    grammar.assert_called_once()
    generate.assert_awaited_once()
    assert generate.await_args.kwargs["previous_article"] == draft
    for step in ("question", "language"):
        assert (step, "reused", None) in [call.args for call in observe.await_args_list]
    publish.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cached", "bad_field", "error_code"),
    [
        (False, "evidence_quote", "question_evidence_not_in_article"),
        (True, "evidence_quote", "question_evidence_not_in_article"),
        (False, "hints", "too_short"),
    ],
)
@pytest.mark.parametrize("still_invalid", [False, True])
async def test_remote_question_contract_retry_keeps_authored_questions_and_valid_grammar(
    monkeypatch: pytest.MonkeyPatch,
    cached: bool,
    bad_field: str,
    error_code: str,
    still_invalid: bool,
) -> None:
    material_id = "material_repair"
    objective, article = imported_fixture([_OPENING, _CONCESSION, _CLOSING])
    assessment = deterministic_assessment(article=article, objective=objective)
    first = assessment.model_dump(mode="json")
    if bad_field == "hints":
        first["questions"][0]["hints"].pop()
    else:
        first["questions"][0]["evidence_quote"] = "This sentence does not occur in the article."
    second = assessment.model_dump(mode="json")
    second["questions"][0]["stem"] = "What connects the production and distribution of the guide?"
    second["grammar_annotations"] = []
    if still_invalid:
        second["questions"][0][bad_field] = first["questions"][0][bad_field]
    generate = AsyncMock(side_effect=[second] if cached else [first, second])
    complete, release, record = AsyncMock(), AsyncMock(), AsyncMock()
    for name, replacement in {
        "get_settings": lambda: SimpleNamespace(personalized_compact_prompts_enabled=False),
        "personalized_assessment_adapter": lambda _: SimpleNamespace(generate=generate),
        "_reserve_or_load_model_invocation": AsyncMock(return_value=first if cached else None),
        "_complete_material_model_invocation": complete,
        "_release_model_invocation": release,
        "_record_event": record,
    }.items():
        monkeypatch.setattr(personalized_generation, name, replacement)
    kwargs = {"material_id": material_id, "revision": 0, "objective": objective, "article": article}
    if still_invalid:
        with pytest.raises(ValueError, match="personalized_question_contract_invalid"):
            await personalized_generation._cached_personalized_assessment(**kwargs)
        complete.assert_not_called()
        release.assert_awaited_once()
    else:
        result = await personalized_generation._cached_personalized_assessment(**kwargs)
        assert result.questions[0].stem == second["questions"][0]["stem"]
        assert result.grammar_annotations == assessment.grammar_annotations
        complete.assert_awaited_once()
        release.assert_not_called()
    assert generate.await_count == (1 if cached else 2)
    feedback = generate.await_args.kwargs["question_feedback"]
    assert feedback["reason_code"] == (
        "schema_invalid" if bad_field == "hints" else "question_contract_invalid"
    )
    assert feedback["invalid_fields"] == [{"path": f"questions.0.{bad_field}", "code": error_code}]
    assert [call.kwargs["event_type"] for call in record.await_args_list] == [
        "assessment_candidate_retried"
    ]


def test_older_bank_with_three_hints_loads_but_fresh_bank_requires_authored_hints() -> None:
    objective, article = imported_fixture([_OPENING, _CONCESSION, _CLOSING])
    assessment = deterministic_assessment(article=article, objective=objective)
    payload = {"questions": [question.model_dump(mode="json") for question in assessment.questions]}
    hints = payload["questions"][0]["hints"]
    authored_last_hint = hints.pop()
    historical = PersonalizedQuestionBankOutput.model_validate(payload)
    assert len(historical.questions[0].hints) == 4
    with pytest.raises(ValidationError, match="too_short"):
        PersonalizedQuestionBankOutput.model_validate(
            payload, context=FRESH_QUESTION_OUTPUT_CONTEXT
        )
    hints.append(historical.questions[0].hints[-1])
    with pytest.raises(ValidationError, match="question_hints_must_use_question_specific_evidence"):
        PersonalizedQuestionBankOutput.model_validate(
            payload, context=FRESH_QUESTION_OUTPUT_CONTEXT
        )
    hints[-1] = hints[0].upper()
    with pytest.raises(ValidationError, match="question_hints_must_be_nonempty_and_distinct"):
        PersonalizedQuestionBankOutput.model_validate(
            payload, context=FRESH_QUESTION_OUTPUT_CONTEXT
        )
    hints[-1] = authored_last_hint
    PersonalizedQuestionBankOutput.model_validate(payload, context=FRESH_QUESTION_OUTPUT_CONTEXT)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("paragraphs", "question_types"),
    [
        (
            [_OPENING, _CONCESSION, _CLOSING],
            ("vocabulary_in_context", "detail_comprehension", "detail_comprehension"),
        ),
        (
            [
                "The hall was empty when Inez arrived with an envelope.",
                _CONCESSION,
                "Inez left the envelope by the door so the person cleaning at night could see it.",
            ],
            ("inference", "vocabulary_in_context", "main_idea"),
        ),
    ],
)
async def test_whole_bank_repair_accepts_passage_specific_question_types(
    monkeypatch: pytest.MonkeyPatch,
    paragraphs: list[str],
    question_types: tuple[str, ...],
) -> None:
    material_id = "material_repair"
    objective, article = imported_fixture(paragraphs)
    original = deterministic_assessment(article=article, objective=objective)
    draft = PersonalizedQuestionBankOutput.model_validate(
        {
            "questions": [
                {**question.model_dump(mode="json"), "question_type": question_type}
                for question, question_type in zip(original.questions, question_types, strict=True)
            ],
        }
    )
    rebuild = AsyncMock(return_value=draft)
    for name, replacement in {
        "_load_cached_assessment": AsyncMock(return_value=original),
        "_reserve_or_load_model_invocation": AsyncMock(return_value=None),
        "_complete_material_model_invocation": AsyncMock(),
        "personalized_assessment_adapter": lambda _: SimpleNamespace(rebuild_question_bank=rebuild),
    }.items():
        monkeypatch.setattr(personalized_generation, name, replacement)
    result = await personalized_generation._cached_personalized_question_repair(
        material_id=material_id,
        revision=1,
        previous_revision=0,
        objective=objective,
        article=article,
        repair_instruction={
            "scope": "question_bank",
            "required_fixes": ["question_bank: Copy this suggested stem word for word."],
            "question_findings": ["question_bank: The two items both look up the same detail."],
            "attempt": 1,
            "source_report_id": "review_a",
            "issue_code": QualityIssueCode.QUESTION_NOT_ANSWERABLE.value,
        },
    )
    assert tuple(item.question_type for item in result.questions) == question_types
    assert result.grammar_annotations == original.grammar_annotations
    rebuild.assert_awaited_once()
    assert rebuild.await_args.kwargs["request"]["review_feedback"] == {
        "attempt": 1,
        "scope": "question_bank",
        "question_findings": ["question_bank: The two items both look up the same detail."],
    }
    (activity,) = rebuild.await_args.kwargs["request"]["existing_grammar_activities"]
    assert activity["sentence"] == original.grammar_annotations[0].correct_text
    assert activity["prompt"] == original.grammar_annotations[0].prompt
    assert "expected_answer" not in activity
