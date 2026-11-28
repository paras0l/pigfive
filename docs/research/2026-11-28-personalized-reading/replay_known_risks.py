"""Replay the article and question risks with synthetic text and no services."""

from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    generated_article_grammar_target,
    imported_article_target_plan,
)
from pigfive.agent.workflows.personalized_article_repair import (
    apply_concession_repair,
    duplicate_concession_repair,
)
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedQuestionRepair,
    PersonalizedQuestionRepairsOutput,
    PersonalizedReadingOutput,
)
from pigfive.agent.workflows.personalized_package import build_imported_article
from pigfive.agent.workflows.personalized_question_repair import (
    QuestionRepairUnavailable,
    apply_question_repairs,
    plan_question_repair,
)

OBJECTIVE = build_objective_bundle(
    material_id="material_fixture_although",
    learner_id="learner_fixture",
    source_asset_ids=["source_fixture"],
    goal="Read and recognize a concession in context",
    adaptation_profile={},
    construction_id="clause.adverbial.concession.although.v1",
)
INTRO = "The team planned to hold an outdoor workshop."
KEEP = "Although the rain was heavy, the team held the workshop."
DUPLICATE = "Although the path was muddy, volunteers guided visitors to the tent."
REWRITE = "The path was muddy. Even so, volunteers guided visitors to the tent."
END = "More visitors arrived after lunch."

assert generated_article_grammar_target(paragraphs=[INTRO, KEEP, END], objective=OBJECTIVE)[:2] == (
    1,
    "Although",
)
draft = PersonalizedReadingOutput(
    title="The workshop",
    paragraphs=[INTRO, KEEP, f"{DUPLICATE} {END}"],
    focus_points=["Recognize the concession."],
)
try:
    generated_article_grammar_target(paragraphs=draft.paragraphs, objective=OBJECTIVE)
except ValueError as error:
    assert str(error).startswith("personalized_article_grammar_target_not_unique:")
else:
    raise AssertionError("Expected existing duplicate guard to reject two anchors")
repair = duplicate_concession_repair(draft.paragraphs, OBJECTIVE)
assert repair is not None and repair.sentence == DUPLICATE
repaired = apply_concession_repair(draft, repair, REWRITE)
assert repaired.paragraphs == [INTRO, KEEP, f"{REWRITE} {END}"]
target = generated_article_grammar_target(paragraphs=repaired.paragraphs, objective=OBJECTIVE)
assert target[:2] == (1, "Although")
print("Article: duplicate rejected; one sentence replaced; the preferred target still passes.")

causal_quote = 'The editor circled the word "although" because it had been misspelled.'
paragraphs = [INTRO, causal_quote, KEEP]
target_plan, _, _, _ = imported_article_target_plan(paragraphs)
objective = build_objective_bundle(
    material_id="material_fixture_question",
    learner_id="learner_fixture",
    source_asset_ids=["source_fixture"],
    goal="Find the reason an editor marked a word",
    adaptation_profile={},
    plan=target_plan,
)
article = build_imported_article(
    material_id="material_fixture_question",
    objective=objective,
    title="The workshop",
    paragraphs=paragraphs,
    focus_points=[],
)
original = deterministic_assessment(article=article, objective=objective)
relationship_draft = PersonalizedQuestionRepair.model_validate(
    {
        **original.questions[1].model_dump(exclude={"evidence_quote", "evidence_paragraph_index"}),
        "question_index": 1,
    }
)
for repair_round in (1, 2):
    plan = plan_question_repair(
        paragraphs,
        original.questions,
        required_fixes=["question_bank[1].correct_answer: The quote does not express concession."],
        attempt=repair_round,
    )
    assert plan.evidence_by_index[1].detail_only
    try:
        apply_question_repairs(
            original.questions,
            plan,
            PersonalizedQuestionRepairsOutput(questions=[relationship_draft]),
        )
    except QuestionRepairUnavailable as error:
        assert str(error) == "question_repair_ambiguous_relationship"
    else:
        raise AssertionError("Expected the ambiguous relationship question to be excluded")
print("Questions: both repair rounds block a relationship question on the quoted keyword.")

that_objective = build_objective_bundle(
    material_id="material_fixture_that",
    learner_id="learner_fixture",
    source_asset_ids=["source_fixture"],
    goal="Recognize a reported fact",
    adaptation_profile={},
    construction_id="clause.nominal.that.v1",
)
that_cases = (
    ("one complement", "Mia reported that the sensor worked.", "passes_lexical_gate"),
    (
        "one complement plus demonstrative",
        "Mia reported that the sensor worked. That result changed the plan.",
        "not_unique",
    ),
    (
        "two complements",
        "Mia reported that the sensor worked. Omar confirmed that it was reliable.",
        "not_unique",
    ),
    ("demonstrative only", "That result changed the plan.", "passes_lexical_gate"),
)
for name, sentence, expected in that_cases:
    try:
        generated_article_grammar_target(paragraphs=[sentence], objective=that_objective)
    except ValueError as error:
        assert str(error).startswith("personalized_article_grammar_target_not_unique:")
        observed = "not_unique"
    else:
        observed = "passes_lexical_gate"
    assert observed == expected, (name, observed, expected)
    print(f"Nominal that: {name} -> {observed}")
