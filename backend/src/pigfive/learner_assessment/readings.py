"""Publish pilot packages through the existing full-reading workflow and grade its traces."""

# ruff: noqa: RUF001

from datetime import datetime
from hashlib import sha256
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.agents.grammar_curriculum import GrammarTargetPlan, build_objective_bundle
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
from pigfive.learner_assessment.catalog import (
    BOUNDARY,
    CONCESSION,
    PILOT_VERSION,
    RELATION_ERROR,
    SCOPE_ERROR,
    Article,
    articles,
)
from pigfive.learner_assessment.domain import Outcome
from pigfive.learner_assessment.storage import EvidenceWrite, record
from pigfive.materials.content_quality import (
    ContentArtifact,
    QualityReport,
    QualityResult,
    QualitySeverity,
    QuestionOption,
    ReadingQuestionArtifact,
    SourceSpan,
    stable_content_hash,
)
from pigfive.materials.personalized_operations import new_material_job
from pigfive.persistence import tables
from pigfive.progress.assessment_domain import EvidenceContractLevel
from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_challenges import GRAMMAR_MISTAKE_EVENT
from pigfive.reading.grammar_ontology import GrammarFacet
from pigfive.reading.run import VerticalSliceRun

_GOAL = "阅读整篇文章，判断原文支持的结论范围，并辨认 although 的让步关系。"
_EDITOR = "learner_assessment_editorial"
_RELATION_OPTIONS = {
    "A": "原因与结果",
    "B": "承认一个情况，同时指出预期之外的事实",
    "C": "两个事件先后发生",
}


def pilot_material_id(learner_id: str, key: str) -> str:
    identity = sha256(f"{learner_id}:{PILOT_VERSION}:{key}".encode()).hexdigest()
    return f"training_material_{identity[:32]}"


def _paragraph_index(item: Article, quote: str) -> int:
    indexes = [index for index, paragraph in enumerate(item.paragraphs) if quote in paragraph]
    if len(indexes) != 1 or item.paragraphs[indexes[0]].count(quote) != 1:
        raise ValueError("pilot_evidence_quote_must_be_unique")
    return indexes[0]


def material_values(learner_id: str, item: Article, now: datetime) -> dict[str, Any]:
    material_id = pilot_material_id(learner_id, item.key)
    objective = build_objective_bundle(
        material_id=material_id,
        learner_id=learner_id,
        source_asset_ids=[f"{PILOT_VERSION}:{item.key}"],
        goal=_GOAL,
        adaptation_profile={"overall_level": "developing"},
        plan=GrammarTargetPlan(
            CONCESSION,
            "concession",
            (GrammarFacet.MEANING,),
            (GrammarTaskKind.RELATION_CHOICE,),
            _GOAL,
            ("assessment_pilot",),
        ),
    )
    article = build_imported_article(
        material_id=material_id,
        objective=objective,
        title=item.title,
        paragraphs=item.paragraphs,
        focus_points=[_GOAL],
    )
    artifact = ContentArtifact.model_validate(article["artifact"])
    paragraph_index = _paragraph_index(item, item.evidence_quote)
    start = item.paragraphs[paragraph_index].index(item.evidence_quote)
    question = ReadingQuestionArtifact(
        artifact=ContentArtifact(
            artifact_id=f"{material_id}_question_01",
            version=1,
            objective_bundle_id=objective.objective_bundle_id,
            artifact_type="question",
            generation_inputs_hash=artifact.content_hash,
            content_hash=stable_content_hash(item.model_dump(mode="json")),
            producer_version=PILOT_VERSION,
        ),
        question_type="evidence_reasoning",
        stem=f"依据第 {paragraph_index + 1} 段，哪一项结论有原文支持？",
        options=tuple(
            QuestionOption(
                option_id=key,
                text=text,
                error_mechanism=None if key == item.correct else SCOPE_ERROR,
            )
            for key, text in zip(("A", "B"), item.options, strict=True)
        ),
        answer_option_id=item.correct,
        answer_evidence=(
            SourceSpan(
                source_id=f"personalized_p_{paragraph_index + 1:02d}",
                source_version=artifact.content_hash,
                start=start,
                end=start + len(item.evidence_quote),
                text_quote=item.evidence_quote,
            ),
        ),
        solver_trace_ref=item.reading_item_id,
        hint_texts=(
            "先圈出原文限定的人群。",
            "核对谁参与了事件或观察。",
            "保留原文给出的数量与范围。",
            "指出能直接支持你的原句。",
        ),
    )
    grammar_index = _paragraph_index(item, item.grammar_sentence)
    draft = PersonalizedGrammarOutput(
        paragraph_index=grammar_index,
        construction_id=CONCESSION,
        target_facets=[GrammarFacet.MEANING],
        correct_text=item.grammar_sentence,
        incorrect_text=item.grammar_sentence,
        error_type="concession_relation",
        hint="从句先提供一种情况。看主要陈述是否在这种情况下依然成立。",
        explanation="Although 用于承认一种情况，同时表述与该情况引出的预期相反的事实。",
        task_kind=GrammarTaskKind.RELATION_CHOICE,
        prompt=f"{item.grammar_sentence} 这里 although 引出什么关系？",
        options=[
            PersonalizedQuestionOptionOutput(option_id=key, text=text)
            for key, text in _RELATION_OPTIONS.items()
        ],
        expected_answer="B",
    )
    (grammar,) = build_grammar_artifacts(
        material_id=material_id,
        objective=objective,
        article=article,
        drafts=[draft],
    )
    # The shared artifact builder labels the first clause as concessive. In two
    # pilot passages the subordinate clause comes after the main clause.
    roles = grammar.role_spans
    if not item.grammar_sentence.lower().startswith("although") and len(roles) == 2:
        roles = (
            roles[0].model_copy(update={"role": "main_clause"}),
            roles[1].model_copy(update={"role": "concessive_clause"}),
        )
    grammar = grammar.model_copy(
        update={
            "role_spans": roles,
            "status": "resolved",
            "parser_id": _EDITOR,
            "parser_version": PILOT_VERSION,
            "confidence": 1.0,
        }
    )
    structure, _ = structural_quality_reports(
        {
            "article": article,
            "objective_bundle": objective,
            "questions": [question],
            "grammar_annotations": [grammar],
        }
    )
    editorial = QualityReport(
        report_id=f"{material_id}_pilot_review",
        artifact_id=artifact.artifact_id,
        validator_id=_EDITOR,
        validator_version=PILOT_VERSION,
        result=QualityResult.PASS,
        severity=QualitySeverity.INFO,
        confidence=1.0,
        evidence_refs=(*question.answer_evidence, grammar.span),
    )
    return {
        **new_material_job(
            material_id=material_id,
            learner_id=learner_id,
            title=item.title,
            paragraphs=item.paragraphs,
            focus_points=[_GOAL],
            goal=_GOAL,
            origin="learner_imported",
            now=now,
        ),
        "status": "ready",
        "quality_status": "semantic_reviewed",
        "objective_bundle": objective.model_dump(mode="json"),
        "question_bank": [
            persisted_question(
                question,
                difficulty_tier="standard",
                public_explanation=item.explanation,
                reading_artifact_id=artifact.artifact_id,
            )
        ],
        "grammar_annotations": [
            persisted_grammar(grammar, draft, selection_reason_codes=("assessment_pilot",))
        ],
        "quality_reports": [report.model_dump(mode="json") for report in (structure, editorial)],
        "runtime_kind": "explicit_state_machine",
        "graph_thread_id": None,
        "graph_version": PILOT_VERSION,
        "next_generation_attempt_at": None,
    }


async def prepare_reading(
    connection: AsyncConnection, learner_id: str, key: str, now: datetime
) -> str:
    values = material_values(learner_id, articles()[key], now)
    materials = tables.personalized_training_materials
    await connection.execute(
        pg_insert(materials)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=[materials.c.material_id],
        )
    )
    return str(values["material_id"])


async def record_reading_evidence(connection: AsyncConnection, run: VerticalSliceRun) -> None:
    candidates = {pilot_material_id(run.learner_id, key): item for key, item in articles().items()}
    for ref in run.task_refs:
        item = candidates.get(ref.content_version_id)
        if item is None or ref.completed_at is None:
            continue
        snapshots = tables.reading_evidence_snapshots
        payload = await connection.scalar(
            sa.select(snapshots.c.payload).where(
                snapshots.c.task_id == ref.task_id,
                snapshots.c.learner_id == run.learner_id,
            )
        )
        if payload and payload["contract_level"] == EvidenceContractLevel.STRUCTURED_V1.value:
            await _record_question(connection, run, ref.task_id, item, payload)
        await _record_grammar(connection, run, ref.task_id, ref.content_version_id, item)


async def _record_question(
    connection: AsyncConnection,
    run: VerticalSliceRun,
    task_id: str,
    item: Article,
    payload: dict[str, Any],
) -> None:
    first = payload["answer_events"][0]
    observed_at = datetime.fromisoformat(first["occurred_at"])
    selected = first["selected_option_id"]
    hints = tables.ai_interventions
    had_hint = await connection.scalar(
        sa.select(
            sa.exists().where(
                hints.c.task_id == task_id,
                hints.c.created_at <= observed_at,
            )
        )
    )
    is_correct = selected == payload["question"]["correct_option_id"]
    outcome: Outcome = "missed"
    if is_correct:
        outcome = (
            "supported" if had_hint or first["independence"] != "independent" else "independent"
        )
    await record(
        connection,
        EvidenceWrite(
            run.learner_id,
            BOUNDARY,
            "reading",
            item.reading_item_id,
            item.key,
            first["attempt_version_id"],
            outcome,
            observed_at,
            error_key=SCOPE_ERROR
            if not is_correct
            else ("needed_hint" if outcome == "supported" else None),
            run_id=run.workflow_run_id,
            detail={
                "title": item.title,
                "quote": item.evidence_quote,
                "explanation": item.explanation,
                "first_answer": selected,
                "response": dict(zip(("A", "B"), item.options, strict=True)).get(selected),
                "hint_before_answer": bool(had_hint),
                "question_version": payload["question"]["scorer_version"],
                "shown_artifact_id": payload["question"]["question_artifact_id"],
                "mapping_version": PILOT_VERSION,
            },
        ),
        now=run.updated_at,
    )


async def _record_grammar(
    connection: AsyncConnection,
    run: VerticalSliceRun,
    task_id: str,
    content_version_id: str,
    item: Article,
) -> None:
    challenge = tables.task_grammar_challenges
    row = (
        (
            await connection.execute(
                sa.select(challenge).where(
                    challenge.c.task_id == task_id,
                    challenge.c.content_version_id == content_version_id,
                    challenge.c.construction_id == CONCESSION,
                    challenge.c.tested_facet == "meaning",
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return
    events = tables.domain_events
    mistake = (
        (
            await connection.execute(
                sa.select(events.c.payload, events.c.occurred_at)
                .where(
                    events.c.aggregate_id == task_id,
                    events.c.event_type == GRAMMAR_MISTAKE_EVENT,
                    events.c.payload["content_version_id"].astext == content_version_id,
                )
                .order_by(events.c.aggregate_version)
                .limit(1)
            )
        )
        .mappings()
        .one_or_none()
    )
    first = str(mistake["payload"]["submission"]).strip().upper() if mistake else None
    result = row["resolution_kind"]
    outcome: Outcome
    if result == "answer_revealed" and not row["attempt_count"]:
        outcome = "exposure"
    elif result in ("independent_response", "supported_response"):
        outcome = "supported" if row["hint_revealed"] or row["attempt_count"] > 1 else "independent"
    elif row["attempt_count"]:
        outcome = "missed"
    else:
        return
    error_key = RELATION_ERROR if first == "A" else None
    if first is None and outcome == "supported":
        error_key = "needed_hint"
    response = first or ("B" if row["resolved"] and result != "answer_revealed" else "")
    await record(
        connection,
        EvidenceWrite(
            run.learner_id,
            CONCESSION,
            "reading",
            item.grammar_item_id,
            item.key,
            task_id,
            outcome,
            mistake["occurred_at"] if mistake else row["updated_at"],
            error_key=error_key,
            run_id=run.workflow_run_id,
            detail={
                "title": item.title,
                "quote": item.grammar_sentence,
                "first_answer": response or None,
                "response": _RELATION_OPTIONS.get(response),
                "hint_revealed": row["hint_revealed"],
                "answer_revealed": result == "answer_revealed",
                "shown_artifact_id": row["challenge_id"],
                "mapping_version": PILOT_VERSION,
            },
        ),
        now=run.updated_at,
    )
