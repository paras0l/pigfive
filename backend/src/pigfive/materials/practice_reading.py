"""Adapt the shipped, source-checked practice passages to the reading lab."""

# ruff: noqa: RUF001

import re
from datetime import datetime
from typing import Any

from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    deterministic_task_blueprint,
    target_plan_from_objective,
)
from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedGrammarOutput,
    PersonalizedQuestionOptionOutput,
)
from pigfive.agent.workflows.personalized_package import (
    build_grammar_artifacts,
    build_imported_article,
    persisted_grammar,
    persisted_question,
    structural_quality_reports,
)
from pigfive.integrations.obsidian.learning_graph import PRACTICE_ORIGIN, RawRecord
from pigfive.materials.content_quality import (
    ContentArtifact,
    QualityReport,
    QualityResult,
    QualitySeverity,
    QualityStatus,
    QuestionOption,
    ReadingQuestionArtifact,
    SourceSpan,
    stable_content_hash,
)
from pigfive.materials.personalized_operations import new_material_job

_REVIEWER = "pigfive_practice_pack_editorial"
_CAUSE = "clause.adverbial.cause.because.v1"
_GOAL = "定位阅读证据，并识别 because 引出的原因从句。"


def practice_material_values(
    *,
    material_id: str,
    learner_id: str,
    reading: RawRecord,
    mistake: RawRecord,
    asset_ids: list[str],
    now: datetime,
) -> dict[str, Any]:
    paragraphs = [item["text"] for item in reading.payload["paragraphs"]]
    title = f"练习包 · {reading.title}"
    focus_points = [_GOAL, f"模拟排程 {reading.occurred_at.date().isoformat()}"]
    objective = build_objective_bundle(
        material_id=material_id,
        learner_id=learner_id,
        source_asset_ids=asset_ids,
        goal=_GOAL,
        adaptation_profile={"overall_level": "developing"},
        construction_id=_CAUSE,
    )
    article = build_imported_article(
        material_id=material_id,
        objective=objective,
        title=title,
        paragraphs=paragraphs,
        focus_points=focus_points,
    )
    article_artifact = ContentArtifact.model_validate(article["artifact"])
    question = _question(material_id, article_artifact, paragraphs, mistake)

    plan = target_plan_from_objective(objective)
    index, anchor = _cause_anchor(paragraphs)
    blueprint = deterministic_task_blueprint(plan, source_anchor=anchor)
    draft = PersonalizedGrammarOutput(
        paragraph_index=index,
        construction_id=_CAUSE,
        target_facets=list(plan.target_facets),
        correct_text=anchor,
        incorrect_text=anchor,
        error_type="cause_clause_function",
        hint="Read the clause after the connector and ask how it relates to the main clause.",
        explanation="Because introduces the reason for the event or claim in the main clause.",
        task_kind=blueprint.task_kind,
        prompt=blueprint.prompt,
        options=[
            PersonalizedQuestionOptionOutput(option_id=key, text=text)
            for key, text in blueprint.options
        ],
        expected_answer=blueprint.expected_answer,
    )
    (grammar,) = build_grammar_artifacts(
        material_id=material_id, objective=objective, article=article, drafts=[draft]
    )
    structure_report, _ = structural_quality_reports(
        {
            "article": article,
            "objective_bundle": objective,
            "questions": [question],
            "grammar_annotations": [grammar],
        }
    )
    # This bundled passage and its two choices were authored with supporting evidence.
    # Record the editorial provenance of that package under its own version.
    editorial_report = QualityReport(
        report_id=f"{material_id}_practice_pack_review_v1",
        artifact_id=article_artifact.artifact_id,
        validator_id=_REVIEWER,
        validator_version=PRACTICE_ORIGIN,
        result=QualityResult.PASS,
        severity=QualitySeverity.INFO,
        confidence=1.0,
        evidence_refs=(*question.answer_evidence, grammar.span),
    )
    grammar = grammar.model_copy(
        update={
            "status": "resolved",
            "parser_id": _REVIEWER,
            "parser_version": PRACTICE_ORIGIN,
            "confidence": 1.0,
        }
    )
    return {
        **new_material_job(
            material_id=material_id,
            learner_id=learner_id,
            title=title,
            paragraphs=paragraphs,
            focus_points=focus_points,
            goal=_GOAL,
            origin="learner_imported",
            now=now,
        ),
        "status": "ready",
        "quality_status": QualityStatus.SEMANTIC_REVIEWED.value,
        "objective_bundle": objective.model_dump(mode="json"),
        "question_bank": [
            persisted_question(
                question,
                difficulty_tier="foundation",
                public_explanation=mistake.payload["correction"],
                reading_artifact_id=article_artifact.artifact_id,
            )
        ],
        "grammar_annotations": [
            persisted_grammar(
                grammar, draft, selection_reason_codes=("practice_pack_cause_clause",)
            )
        ],
        "quality_reports": [
            report.model_dump(mode="json") for report in (structure_report, editorial_report)
        ],
        "next_generation_attempt_at": None,
        "runtime_kind": "explicit_state_machine",
        "graph_thread_id": None,
        "graph_version": PRACTICE_ORIGIN,
        "completed_at": now,
    }


def _cause_anchor(paragraphs: list[str]) -> tuple[int, str]:
    for index, paragraph in enumerate(paragraphs):
        occurrences = re.findall(r"\bbecause\b", paragraph, re.IGNORECASE)
        if len(occurrences) == 1:
            return index, occurrences[0]
    raise ValueError("practice_pack_cause_clause_missing")


def _question(
    material_id: str,
    article: ContentArtifact,
    paragraphs: list[str],
    mistake: RawRecord,
) -> ReadingQuestionArtifact:
    source = mistake.payload["question"]
    quote = source["evidence_quote"]
    locations = [
        (i, paragraph.index(quote)) for i, paragraph in enumerate(paragraphs) if quote in paragraph
    ]
    if len(locations) != 1 or paragraphs[locations[0][0]].count(quote) != 1:
        raise ValueError(f"practice_pack_question_evidence_invalid:{mistake.source_id}")
    index, start = locations[0]
    answer = source["correct_answer"]
    return ReadingQuestionArtifact(
        artifact=ContentArtifact(
            artifact_id=f"{material_id}_question_01",
            version=1,
            objective_bundle_id=article.objective_bundle_id,
            artifact_type="question",
            generation_inputs_hash=article.content_hash,
            content_hash=stable_content_hash(
                {"question": source, "correction": mistake.payload["correction"]}
            ),
            producer_version=PRACTICE_ORIGIN,
        ),
        question_type="detail_comprehension",
        stem=source["prompt"],
        options=tuple(
            QuestionOption(
                **option,
                error_mechanism=None
                if option["option_id"] == answer
                else mistake.payload["correction"],
            )
            for option in source["options"]
        ),
        answer_option_id=answer,
        answer_evidence=(
            SourceSpan(
                source_id=f"personalized_p_{index + 1:02d}",
                source_version=article.content_hash,
                start=start,
                end=start + len(quote),
                text_quote=quote,
            ),
        ),
        solver_trace_ref=f"{PRACTICE_ORIGIN}/{mistake.source_id}",
        hint_texts=(
            "Identify exactly what the question asks, then mark the matching words in the passage.",
            f"Look for the supporting information in paragraph {index + 1}.",
            "Check the sentence in context and point to the words that support your choice.",
            "Explain how the evidence supports your choice before comparing the options.",
        ),
    )
