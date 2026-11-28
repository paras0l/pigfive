"""Deterministic question and grammar candidates for a frozen reading objective."""

from __future__ import annotations

import re
from typing import Any

from pigfive.agent.agents.grammar_curriculum import (
    deterministic_task_blueprint,
    generated_article_grammar_target,
    imported_article_target_plan,
    target_plan_from_objective,
)
from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedAssessmentOutput,
    PersonalizedGrammarOutput,
    PersonalizedQuestionOptionOutput,
    PersonalizedQuestionOutput,
)
from pigfive.materials.content_quality import LearningObjectiveBundle
from pigfive.reading.grammar_challenge import GrammarTaskKind, grammar_task_supported_facets


def deterministic_assessment(
    *,
    article: dict[str, Any],
    objective: LearningObjectiveBundle,
    repair_scope: str | None = None,
    repair_attempt: int = 0,
    repair_issue_code: str | None = None,
) -> PersonalizedAssessmentOutput:
    paragraphs = [str(value) for value in article["paragraphs"]]
    if len(paragraphs) < 3:
        raise ValueError("personalized_assessment_requires_three_paragraphs")
    if repair_scope not in {None, "grammar_annotations"}:
        raise ValueError("personalized_assessment_repair_scope_invalid")
    if repair_scope is None and repair_attempt != 0:
        raise ValueError("personalized_assessment_repair_attempt_without_scope")
    if repair_scope is None and repair_issue_code is not None:
        raise ValueError("personalized_assessment_repair_issue_without_scope")
    if repair_scope is not None and repair_attempt not in {1, 2}:
        raise ValueError("personalized_assessment_repair_attempt_invalid")
    if repair_scope is not None and not repair_issue_code:
        raise ValueError("personalized_assessment_repair_issue_missing")
    return _deterministic_grounded_assessment(
        article=article,
        objective=objective,
        repair_scope=repair_scope,
        repair_attempt=repair_attempt,
    )


def _deterministic_grounded_assessment(
    *,
    article: dict[str, Any],
    objective: LearningObjectiveBundle,
    repair_scope: str | None,
    repair_attempt: int,
) -> PersonalizedAssessmentOutput:
    paragraphs = [str(value) for value in article["paragraphs"]]
    opening_evidence = _evidence_excerpt(paragraphs[0])
    second_paragraph_evidence = _evidence_excerpt(paragraphs[1])
    closing_evidence = _closing_evidence_excerpt(paragraphs[-1])
    questions = [
        PersonalizedQuestionOutput(
            question_type="detail_comprehension",
            difficulty_tier="foundation",
            stem="What function does the opening paragraph serve in the passage?",
            options=[
                PersonalizedQuestionOptionOutput(
                    option_id="A",
                    text="It presents the final conclusion after all evidence is considered.",
                    error_mechanism="assigns a concluding function to the opening paragraph",
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="B",
                    text="It introduces the central situation developed by the later paragraphs.",
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="C",
                    text="It adds an unrelated example that the passage immediately abandons.",
                    error_mechanism="treats the opening situation as unrelated to the passage",
                ),
            ],
            answer_option_id="B",
            evidence_paragraph_index=0,
            evidence_quote=opening_evidence,
            hints=[
                "Focus on the opening paragraph's role rather than one isolated word.",
                "Compare the opening situation with what the later paragraphs develop.",
                "Eliminate choices that describe a conclusion or an abandoned detail.",
                "Choose the option that explains why the passage begins this way.",
            ],
            public_explanation=(
                "The opening paragraph establishes the situation that the middle and final "
                "paragraphs continue to develop."
            ),
        ),
        PersonalizedQuestionOutput(
            question_type="evidence_reasoning",
            difficulty_tier="standard",
            stem=(f'A reader cites "{second_paragraph_evidence}". What does a source check show?'),
            options=[
                PersonalizedQuestionOptionOutput(
                    option_id="A",
                    text="It comes from the opening paragraph.",
                    error_mechanism="assigns the quotation to the wrong source location",
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="B",
                    text="It is not present in the article and should not be cited.",
                    error_mechanism="rejects a quotation that is present in the source",
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="C",
                    text="It appears in the second paragraph exactly as cited.",
                ),
            ],
            answer_option_id="C",
            evidence_paragraph_index=1,
            evidence_quote=second_paragraph_evidence,
            hints=[
                "Identify the exact quotation being checked.",
                "Scan the second paragraph for its first distinctive words.",
                "Compare the cited wording with the source word for word.",
                "Choose the option that reports the verified source location.",
            ],
            public_explanation=(
                "The cited wording occurs verbatim in the second paragraph, so the source check "
                "confirms it."
            ),
        ),
        PersonalizedQuestionOutput(
            question_type="inference",
            difficulty_tier="advanced",
            stem=(
                "What can a reader infer about the passage's overall development from the "
                f'closing sentence "{closing_evidence}"?'
            ),
            options=[
                PersonalizedQuestionOptionOutput(
                    option_id="A",
                    text=(
                        "The passage moves from an initial situation through development to a "
                        "concluding implication."
                    ),
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="B",
                    text="The passage repeats its opening without developing the idea.",
                    error_mechanism="ignores the progression across the passage",
                ),
                PersonalizedQuestionOptionOutput(
                    option_id="C",
                    text="The passage ends with an unrelated detail rather than an implication.",
                    error_mechanism="misreads the final sentence's concluding relationship",
                ),
            ],
            answer_option_id="A",
            evidence_paragraph_index=len(paragraphs) - 1,
            evidence_quote=closing_evidence,
            hints=[
                "Track how the passage changes from the opening to the final paragraph.",
                "Identify what the intervening paragraphs add to the opening situation.",
                "Decide whether the final sentence repeats, abandons, or concludes "
                "that development.",
                "Choose the option that describes the complete progression.",
            ],
            public_explanation=(
                "The final sentence completes a progression from the opening situation through "
                "the passage's development to a concluding implication."
            ),
        ),
    ]
    if article["artifact"].get("producer_version") == "imported-reading-v1":
        target_plan, correct_text, incorrect_text, paragraph_index = imported_article_target_plan(
            paragraphs
        )
    else:
        target_plan = target_plan_from_objective(objective)
        paragraph_index, correct_text, incorrect_text = generated_article_grammar_target(
            paragraphs=paragraphs,
            objective=objective,
        )
    construction_id = target_plan.construction_id
    if construction_id != objective.target_grammar_structures[0].construction_id:
        raise ValueError("imported_article_objective_target_mismatch")
    blueprint = deterministic_task_blueprint(target_plan, source_anchor=correct_text)
    grammar = PersonalizedGrammarOutput(
        paragraph_index=paragraph_index,
        construction_id=construction_id,
        target_facets=[
            facet
            for facet in target_plan.target_facets
            if facet in grammar_task_supported_facets(blueprint.task_kind)
        ][:1],
        correct_text=correct_text,
        incorrect_text=(
            incorrect_text if blueprint.task_kind is GrammarTaskKind.CORRECT_FORM else correct_text
        ),
        error_type="source_text_structure",
        hint="Use the surrounding clause to restore the wording from the source article.",
        explanation=(
            "This span occurs verbatim in the article and is reviewed in its original "
            "sentence context."
        ),
        task_kind=blueprint.task_kind,
        prompt=blueprint.prompt,
        options=[
            PersonalizedQuestionOptionOutput(option_id=option_id, text=text)
            for option_id, text in blueprint.options
        ],
        expected_answer=blueprint.expected_answer,
    )
    if repair_scope == "grammar_annotations":
        grammar = _revised_grounded_grammar(grammar, repair_attempt=repair_attempt)

    return PersonalizedAssessmentOutput(
        questions=questions,
        grammar_annotations=[grammar],
    )


def _revised_grounded_grammar(
    grammar: PersonalizedGrammarOutput,
    *,
    repair_attempt: int,
) -> PersonalizedGrammarOutput:
    if repair_attempt == 1:
        return grammar.model_copy(
            update={
                "error_type": "source_form_repair",
                "hint": "Match the connector to the exact source span before judging its use.",
                "explanation": (
                    "The repaired annotation checks both the connector's exact form and its "
                    "function in the source sentence."
                ),
            }
        )
    return grammar.model_copy(
        update={
            "error_type": "source_meaning_repair",
            "hint": "Compare the linked clauses and identify the relationship licensed here.",
            "explanation": (
                "The second bounded repair keeps the same verified span while focusing on the "
                "meaning and use of the frozen construction."
            ),
        }
    )


def _evidence_excerpt(paragraph: str) -> str:
    sentence = paragraph.split(".", maxsplit=1)[0].strip()
    if len(sentence) < 20:
        sentence = paragraph[:160].strip()
    return sentence


def _closing_evidence_excerpt(paragraph: str) -> str:
    sentences = [value.strip() for value in re.split(r"(?<=[.!?])\s+", paragraph) if value.strip()]
    sentence = sentences[-1] if sentences else paragraph.strip()
    if len(sentence) < 20:
        sentence = paragraph[-160:].strip()
    return sentence
