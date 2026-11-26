"""Build and verify the reading artifacts shared by both material sources."""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from pigfive.agent.workflows.personalized_model_outputs import (
    PersonalizedAssessmentOutput,
    PersonalizedGrammarOutput,
    PersonalizedQuestionOutput,
    PersonalizedReadingOutput,
)
from pigfive.materials.content_quality import (
    ContentArtifact,
    GrammarAnalysisArtifact,
    GrammarRoleSpan,
    LearningObjectiveBundle,
    QualityIssueCode,
    QualityReport,
    QualityResult,
    QualitySeverity,
    QuestionOption,
    ReadingQuestionArtifact,
    SourceSpan,
    stable_content_hash,
    validate_source_span,
)
from pigfive.reading.grammar_challenge import (
    GrammarTaskKind,
    grammar_task_supported_facets,
)
from pigfive.reading.grammar_ontology import load_grammar_catalog


def build_article(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    output: PersonalizedReadingOutput,
) -> dict[str, Any]:
    artifact = ContentArtifact(
        artifact_id=f"{material_id}_article",
        version=1,
        objective_bundle_id=objective.objective_bundle_id,
        artifact_type="article",
        generation_inputs_hash=stable_content_hash(objective),
        content_hash=stable_content_hash({"title": output.title, "paragraphs": output.paragraphs}),
        producer_version="personalized-reading-v2",
    )
    return {
        "artifact": artifact.model_dump(mode="json"),
        "title": output.title,
        "paragraphs": list(output.paragraphs),
        "focus_points": list(output.focus_points),
        "source_titles": list(output.source_titles),
    }


def build_imported_article(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    title: str,
    paragraphs: list[str],
    focus_points: list[str],
) -> dict[str, Any]:
    """Wrap learner-supplied text in the same artifact contract as generated readings."""
    artifact = ContentArtifact(
        artifact_id=f"{material_id}_article",
        version=1,
        objective_bundle_id=objective.objective_bundle_id,
        artifact_type="article",
        generation_inputs_hash=stable_content_hash(
            {"source_kind": "imported", "title": title, "paragraphs": paragraphs}
        ),
        content_hash=stable_content_hash({"title": title, "paragraphs": paragraphs}),
        producer_version="imported-reading-v1",
    )
    return {
        "artifact": artifact.model_dump(mode="json"),
        "title": title,
        "paragraphs": paragraphs,
        "focus_points": focus_points,
        "source_titles": [],
    }


def build_question_artifacts(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    assessment: PersonalizedAssessmentOutput,
) -> tuple[ReadingQuestionArtifact, ...]:
    article_artifact = ContentArtifact.model_validate(article["artifact"])
    paragraphs = [str(value) for value in article["paragraphs"]]
    results: list[ReadingQuestionArtifact] = []
    for index, draft in enumerate(assessment.questions, start=1):
        paragraph = _paragraph(paragraphs, draft.evidence_paragraph_index)
        start = paragraph.find(draft.evidence_quote)
        if start < 0:
            raise ValueError(f"question_evidence_not_in_article:{index}")
        answer_options = [
            option for option in draft.options if option.option_id == draft.answer_option_id
        ]
        if len(answer_options) != 1:
            raise ValueError(f"question_answer_option_invalid:{index}")
        options = tuple(
            QuestionOption(
                option_id=option.option_id,
                text=option.text,
                error_mechanism=(
                    None if option.option_id == draft.answer_option_id else option.error_mechanism
                ),
            )
            for option in draft.options
        )
        artifact_id = f"{material_id}_question_{index:02d}"
        results.append(
            ReadingQuestionArtifact(
                artifact=ContentArtifact(
                    artifact_id=artifact_id,
                    version=1,
                    objective_bundle_id=objective.objective_bundle_id,
                    artifact_type="question",
                    generation_inputs_hash=stable_content_hash(
                        {
                            "objective": objective.model_dump(mode="json"),
                            "article_hash": article_artifact.content_hash,
                            "ordinal": index,
                        }
                    ),
                    content_hash=stable_content_hash(draft),
                    producer_version="personalized-assessment-v1",
                ),
                question_type=draft.question_type,
                stem=draft.stem,
                options=options,
                answer_option_id=draft.answer_option_id,
                answer_evidence=(
                    SourceSpan(
                        source_id=f"personalized_p_{draft.evidence_paragraph_index + 1:02d}",
                        source_version=article_artifact.content_hash,
                        start=start,
                        end=start + len(draft.evidence_quote),
                        text_quote=draft.evidence_quote,
                    ),
                ),
                solver_trace_ref=f"human_review_required:{artifact_id}",
                hint_texts=tuple(draft.hints),
            )
        )
    artifact_ids = [question.artifact.artifact_id for question in results]
    if len(artifact_ids) != len(set(artifact_ids)):
        raise ValueError("question_artifact_ids_not_unique")
    return tuple(results)


def build_grammar_artifacts(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    assessment: PersonalizedAssessmentOutput,
) -> tuple[GrammarAnalysisArtifact, ...]:
    article_artifact = ContentArtifact.model_validate(article["artifact"])
    paragraphs = [str(value) for value in article["paragraphs"]]
    results: list[GrammarAnalysisArtifact] = []
    allowed_targets = {
        target.construction_id: target for target in objective.target_grammar_structures
    }
    for index, draft in enumerate(assessment.grammar_annotations, start=1):
        if draft.construction_id not in allowed_targets:
            raise ValueError(f"grammar_construction_outside_objective:{index}")
        selected_target = allowed_targets[draft.construction_id]
        if len(draft.target_facets) != 1:
            raise ValueError(f"grammar_challenge_requires_one_tested_facet:{index}")
        if draft.task_kind not in selected_target.task_strategies:
            raise ValueError(f"grammar_task_kind_outside_objective:{index}")
        if not set(draft.target_facets).issubset(set(selected_target.target_facets)):
            raise ValueError(f"grammar_target_facets_outside_objective:{index}")
        if not set(draft.target_facets).issubset(grammar_task_supported_facets(draft.task_kind)):
            raise ValueError(f"grammar_task_facets_incompatible:{index}")
        if draft.task_kind is GrammarTaskKind.CORRECT_FORM and len(draft.correct_text) != len(
            draft.incorrect_text
        ):
            raise ValueError(f"grammar_replacement_length_mismatch:{index}")
        paragraph = _paragraph(paragraphs, draft.paragraph_index)
        challenge_start = paragraph.find(draft.correct_text)
        if challenge_start < 0:
            raise ValueError(f"grammar_span_not_in_article:{index}")
        if paragraph.count(draft.correct_text) != 1:
            raise ValueError(f"grammar_replacement_not_unique:{index}")
        start, analysis_text = _sentence_containing(paragraph, challenge_start)
        span = SourceSpan(
            source_id=f"personalized_p_{draft.paragraph_index + 1:02d}",
            source_version=article_artifact.content_hash,
            start=start,
            end=start + len(analysis_text),
            text_quote=analysis_text,
        )
        construction = load_grammar_catalog().by_id(draft.construction_id)
        role_spans = (
            _concession_role_spans(
                paragraph=paragraph,
                sentence_start=start,
                sentence=analysis_text,
                source_id=span.source_id,
                source_version=span.source_version,
            )
            if draft.construction_id == "clause.adverbial.concession.although.v1"
            else ()
        )
        results.append(
            GrammarAnalysisArtifact(
                artifact=ContentArtifact(
                    artifact_id=f"{material_id}_grammar_{index:02d}",
                    version=1,
                    objective_bundle_id=objective.objective_bundle_id,
                    artifact_type="grammar_annotation",
                    generation_inputs_hash=stable_content_hash(
                        {
                            "article_hash": article_artifact.content_hash,
                            "construction_id": draft.construction_id,
                            "construction_version": construction.version,
                        }
                    ),
                    content_hash=stable_content_hash(draft),
                    source_spans=(span,),
                    producer_version="personalized-assessment-v1",
                ),
                construction_id=draft.construction_id,
                construction_version=construction.version,
                target_facets=tuple(draft.target_facets),
                span=span,
                role_spans=role_spans,
                form=construction.form,
                meaning=construction.meaning,
                use=construction.use,
                explanation=draft.explanation,
                parser_id="model_candidate_unverified",
                parser_version="v1",
                parser_evidence=construction.parser_signatures,
                confidence=0.5,
                status="review_required",
                alternatives=(),
            )
        )
    return tuple(results)


def structural_quality_reports(
    state: dict[str, Any],
) -> tuple[QualityReport, ...]:
    article = dict(state["article"])
    article_artifact = ContentArtifact.model_validate(article["artifact"])
    paragraphs = [str(value) for value in article["paragraphs"]]
    questions = tuple(ReadingQuestionArtifact.model_validate(value) for value in state["questions"])
    grammar = tuple(
        GrammarAnalysisArtifact.model_validate(value) for value in state["grammar_annotations"]
    )
    objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
    if not questions:
        raise ValueError("reading_package_questions_missing")
    if {annotation.construction_id for annotation in grammar} != {
        target.construction_id for target in objective.target_grammar_structures
    }:
        raise ValueError("reading_package_grammar_targets_mismatch")
    if any(
        artifact.objective_bundle_id != objective.objective_bundle_id
        for artifact in (
            article_artifact,
            *(question.artifact for question in questions),
            *(annotation.artifact for annotation in grammar),
        )
    ):
        raise ValueError("reading_package_objective_mismatch")
    for question in questions:
        for span in question.answer_evidence:
            paragraph = _paragraph_for_source(paragraphs, span.source_id)
            if not validate_source_span(span, paragraph):
                raise ValueError("question_evidence_span_invalid")
    for annotation in grammar:
        paragraph = _paragraph_for_source(paragraphs, annotation.span.source_id)
        if not validate_source_span(annotation.span, paragraph):
            raise ValueError("grammar_evidence_span_invalid")
    return (
        QualityReport(
            report_id=f"{article_artifact.artifact_id}_structure_v2",
            artifact_id=article_artifact.artifact_id,
            validator_id="personalized_package_deterministic_gate",
            validator_version="v2",
            result=QualityResult.PASS,
            severity=QualitySeverity.INFO,
            confidence=1.0,
        ),
        QualityReport(
            report_id=f"{article_artifact.artifact_id}_human_review_v1",
            artifact_id=article_artifact.artifact_id,
            validator_id="personalized_package_human_gate",
            validator_version="v1",
            result=QualityResult.REVIEW_REQUIRED,
            issue_code=QualityIssueCode.SEMANTIC_REVIEW_NOT_RUN,
            severity=QualitySeverity.BLOCKER,
            repair_scope=(
                "article",
                "question_bank",
                "grammar_annotations",
            ),
            confidence=1.0,
        ),
    )


def persisted_question(
    question: ReadingQuestionArtifact,
    *,
    draft: PersonalizedQuestionOutput,
    reading_artifact_id: str,
) -> dict[str, Any]:
    evidence = question.answer_evidence[0]
    return {
        "question_id": question.artifact.artifact_id,
        "reading_artifact_id": reading_artifact_id,
        "question_type": question.question_type,
        "difficulty_tier": draft.difficulty_tier,
        "prompt": question.stem,
        "answer_type": "single_choice_with_explanation",
        "options": [option.model_dump(mode="json") for option in question.options],
        "correct_answer": question.answer_option_id,
        "minimum_evidence": {
            "paragraph_id": evidence.source_id,
            "start": evidence.start,
            "end": evidence.end,
            "text_quote": evidence.text_quote,
            "text_hash": sha256(evidence.text_quote.encode()).hexdigest(),
        },
        "acceptable_alternative_evidence": [],
        "common_error_candidates": [
            option.error_mechanism
            for option in question.options
            if option.error_mechanism is not None
        ],
        "hints": {f"h{index}": value for index, value in enumerate(question.hint_texts, start=1)},
        "public_explanation": draft.public_explanation,
        "reveal_gate": "after_independent_output",
        "artifact": question.artifact.model_dump(mode="json"),
    }


def persisted_grammar(
    annotation: GrammarAnalysisArtifact,
    draft: PersonalizedGrammarOutput,
    *,
    selection_reason_codes: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "challenge_id": annotation.artifact.artifact_id,
        "paragraph_id": annotation.span.source_id,
        "correct_text": draft.correct_text,
        "incorrect_text": draft.incorrect_text,
        "error_type": draft.error_type,
        "construction_id": annotation.construction_id,
        "construction_version": annotation.construction_version,
        "tested_facet": annotation.target_facets[0].value,
        "hint": draft.hint,
        "task_kind": draft.task_kind.value,
        "prompt": draft.prompt,
        "options": [option.model_dump(mode="json") for option in draft.options],
        "expected_answer": draft.expected_answer,
        "selection_reason_codes": list(selection_reason_codes),
        "analysis": annotation.model_dump(mode="json"),
    }


def _paragraph(paragraphs: list[str], index: int) -> str:
    if index >= len(paragraphs):
        raise ValueError("personalized_paragraph_index_invalid")
    return paragraphs[index]


def _paragraph_for_source(paragraphs: list[str], source_id: str) -> str:
    prefix = "personalized_p_"
    if not source_id.startswith(prefix):
        raise ValueError("personalized_span_source_invalid")
    return _paragraph(paragraphs, int(source_id.removeprefix(prefix)) - 1)


def _sentence_containing(paragraph: str, offset: int) -> tuple[int, str]:
    start = paragraph.rfind(".", 0, offset)
    start = 0 if start < 0 else start + 1
    while start < len(paragraph) and paragraph[start].isspace():
        start += 1
    end = paragraph.find(".", offset)
    end = len(paragraph) if end < 0 else end + 1
    sentence = paragraph[start:end]
    if not sentence:
        raise ValueError("grammar_analysis_sentence_missing")
    return start, sentence


def _concession_role_spans(
    *,
    paragraph: str,
    sentence_start: int,
    sentence: str,
    source_id: str,
    source_version: str,
) -> tuple[GrammarRoleSpan, ...]:
    comma = sentence.find(",")
    if comma < 0:
        return ()
    subordinate = sentence[:comma]
    main_local_start = comma + 1
    while main_local_start < len(sentence) and sentence[main_local_start].isspace():
        main_local_start += 1
    main = sentence[main_local_start:]
    if not subordinate or not main:
        return ()
    roles = (
        GrammarRoleSpan(
            role="concessive_clause",
            span=SourceSpan(
                source_id=source_id,
                source_version=source_version,
                start=sentence_start,
                end=sentence_start + len(subordinate),
                text_quote=subordinate,
            ),
        ),
        GrammarRoleSpan(
            role="main_clause",
            span=SourceSpan(
                source_id=source_id,
                source_version=source_version,
                start=sentence_start + main_local_start,
                end=sentence_start + main_local_start + len(main),
                text_quote=main,
            ),
        ),
    )
    if all(validate_source_span(role.span, paragraph) for role in roles):
        return roles
    raise ValueError("grammar_role_span_invalid")
