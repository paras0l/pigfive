import asyncio
import logging
from decimal import Decimal
from typing import Any, get_args
from uuid import uuid4

import sqlalchemy as sa
from langgraph.types import Command

from pigfive.agent.agents.content_reviewer import (
    CONTENT_REVIEW_PROMPT_VERSION,
    ContentReviewIssue,
    ContentReviewRequest,
    ContentReviewResult,
)
from pigfive.agent.agents.grammar_curriculum import (
    build_objective_bundle,
    imported_article_target_plan,
)
from pigfive.agent.runtime.model_errors import provider_balance_error_from
from pigfive.agent.runtime.provider_usage import capture_review_attempts
from pigfive.agent.runtime.usage_context import model_input_guard
from pigfive.agent.workflows import (
    GRAPH_VERSION,
    build_personalized_content_graph,
    open_postgres_checkpointer,
)
from pigfive.agent.workflows.personalized_content_graph import (
    PersonalizedContentState,
    RepairInstruction,
    StepPhase,
)
from pigfive.agent.workflows.personalized_generation import (
    _cached_personalized_assessment,
    _cached_personalized_question_repair,
    _cached_personalized_reading,
    _handle_langgraph_generation_failure,
    _revision_from_key,
)
from pigfive.agent.workflows.personalized_package import (
    build_article,
    build_grammar_artifacts,
    build_imported_article,
    build_question_artifacts,
    structural_quality_reports,
)
from pigfive.agent.workflows.personalized_question_repair import (
    evidence_has_ambiguous_relationship,
)
from pigfive.agent.workflows.personalized_runtime import MaterialLeaseLostError
from pigfive.identity.learner_usage import (
    ensure_model_usage_available,
    learner_usage_scope,
    provider_token_usage,
    record_model_usage,
)
from pigfive.integrations.models.content_review import build_content_reviewer_adapter
from pigfive.integrations.models.model_adapters import personalized_assessment_adapter
from pigfive.integrations.models.provider_attempts import record_provider_attempt
from pigfive.materials.content_quality import (
    ContentArtifact,
    GrammarAnalysisArtifact,
    LearningObjectiveBundle,
    QualityIssueCode,
    QualityReport,
    QualityResult,
    QualitySeverity,
    ReadingQuestionArtifact,
    ReadingQuestionTier,
    ReadingQuestionType,
)
from pigfive.materials.grammar_curriculum_service import plan_next_grammar_target
from pigfive.materials.personalized_operations import (
    MaterialSourcesChanged,
    _graph_config,
    _record_event,
    check_material_sources,
    record_material_generation_step,
    requeue_after_source_change,
    run_with_material_lease,
)
from pigfive.materials.personalized_review_persistence import (
    _claim_personalized_review,
    _persist_objective,
    _persist_review_candidate,
    _persisted_reading_components,
    _personalized_graph_context,
    _publish_reviewed_material,
    _reject_reviewed_material,
    _release_personalized_review_claim,
)
from pigfive.materials.published_material_checkpoint import (
    acknowledge_published_material_checkpoint,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.reading.vocabulary_import import VOCABULARY_IMPORT_SOURCE, vocabulary_words_in_text
from pigfive.settings import get_settings

_LOGGER = logging.getLogger(__name__)


async def _generate_langgraph_with_claim(
    row: dict[str, Any],
    *,
    contexts: tuple[dict[str, Any], ...],
    context_rows: list[dict[str, Any]],
    adaptation_profile: dict[str, Any],
) -> str:
    material_id = str(row["material_id"])
    stage = "prepare_objective"
    try:
        if row.get("objective_bundle"):
            objective = LearningObjectiveBundle.model_validate(row["objective_bundle"])
        else:
            if row.get("source_kind") == "imported":
                target_plan, _, _, _ = imported_article_target_plan(
                    [str(value) for value in row["paragraphs"]]
                )
            else:
                async with get_engine().connect() as connection:
                    target_plan = await plan_next_grammar_target(
                        connection,
                        learner_id=str(row["learner_id"]),
                        goal=str(row["requested_goal"]),
                        adaptation_level=str(adaptation_profile.get("overall_level", "developing")),
                    )
            objective = build_objective_bundle(
                material_id=material_id,
                learner_id=str(row["learner_id"]),
                source_asset_ids=[str(value["asset_id"]) for value in context_rows]
                or [f"{material_id}_article"],
                goal=str(row["requested_goal"]),
                adaptation_profile=adaptation_profile,
                plan=target_plan,
            )
        await _persist_objective(row, objective)
        stage = "checkpoint"
        database_url = get_settings().database_url.get_secret_value()
        async with open_postgres_checkpointer(database_url) as saver:
            graph = _build_personalized_material_graph(
                row=row,
                contexts=contexts,
                adaptation_profile=adaptation_profile,
                checkpointer=saver,
            )
            config = _graph_config(row)
            snapshot = await graph.aget_state(config)
            resume_from_checkpoint = bool(snapshot.values and snapshot.next)
            failed_node = str(snapshot.next[0]) if snapshot.next else None
            if resume_from_checkpoint:
                await _record_event(
                    material_id,
                    event_type="checkpoint_resume_started",
                    stage="generating",
                    message="已从保留的失败节点检查点继续执行",
                    detail={
                        "failed_node": failed_node,
                        "recovery_mode": "checkpoint_resume",
                    },
                )
            await record_material_generation_step(row, "prepare", "finished")
            stage = "graph_execution"
            try:
                result = await graph.ainvoke(
                    (
                        None
                        if resume_from_checkpoint
                        else {
                            "objective_bundle": objective.model_dump(mode="json"),
                            "repair_attempts": 0,
                            "workflow_status": "queued",
                            "graph_version": GRAPH_VERSION,
                        }
                    ),
                    config,
                    durability="sync",
                )
            except MaterialLeaseLostError:
                raise
            except Exception:
                try:
                    failed_snapshot = await graph.aget_state(config)
                    if len(failed_snapshot.next) == 1:
                        stage = str(failed_snapshot.next[0])
                except Exception:
                    _LOGGER.warning(
                        "Could not read the material's failed checkpoint", exc_info=True
                    )
                raise
        workflow_status = str(result.get("workflow_status", ""))
        if workflow_status == "completed":
            await acknowledge_published_material_checkpoint(
                material_id, str(row["graph_thread_id"])
            )
            return "ready"
        if workflow_status == "rejected":
            stage = "review"
            decision = dict(result.get("review_decision", {}))
            await _reject_reviewed_material(
                material_id=material_id,
                claimed_by=str(row["claimed_by"]),
                reviewer_id=str(decision.get("reviewer_id", "personalized_content_review_agent")),
                reason=str(decision.get("reason", "automated_quality_review_rejected")),
                issue_code=decision.get("issue_code"),
                repair_attempts=int(result.get("repair_attempts", 0)),
                repair_history=list(result.get("repair_history", [])),
                graph_thread_id=str(row["graph_thread_id"]),
            )
            return "rejected"
        if result.get("__interrupt__"):
            stage = "review"
            await _persist_review_candidate(row, dict(result))
            return "awaiting_review"
        raise RuntimeError("personalized_graph_terminal_state_missing")
    except MaterialLeaseLostError:
        raise
    except Exception as exc:
        return await _handle_langgraph_generation_failure(row, exc, failed_node=stage)


def _build_personalized_material_graph(
    *,
    row: dict[str, Any],
    contexts: tuple[dict[str, Any], ...],
    adaptation_profile: dict[str, Any],
    checkpointer: Any,
) -> Any:
    material_id = str(row["material_id"])
    reviewer = build_content_reviewer_adapter(get_settings())

    async def generate_article(
        objective: LearningObjectiveBundle,
        key: str,
        repair_instruction: RepairInstruction | None = None,
        previous_article: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if row.get("source_kind") == "imported":
            return build_imported_article(
                material_id=material_id,
                objective=objective,
                title=str(row["title"]),
                paragraphs=[str(value) for value in row["paragraphs"]],
                focus_points=[str(value) for value in row["focus_points"]],
            )
        revision = _revision_from_key(key)
        output = await _cached_personalized_reading(
            material_id=material_id,
            revision=revision,
            contexts=contexts,
            material_row=row,
            goal=str(row["requested_goal"]),
            adaptation_profile=adaptation_profile,
            objective=objective,
            repair_instruction=repair_instruction,
            previous_article=previous_article,
        )
        article = build_article(material_id=material_id, objective=objective, output=output)
        cited_titles = set(output.source_titles)
        article_words = {
            word.casefold() for word in vocabulary_words_in_text("\n".join(output.paragraphs))
        }
        sources_by_title: dict[str, set[str]] = {}
        for context in contexts:
            title = str(context["title"])
            if (
                context.get("evidence_kind") == VOCABULARY_IMPORT_SOURCE
                and title.casefold() not in article_words
            ):
                continue
            if title in cited_titles:
                sources_by_title.setdefault(title, set()).add(str(context["asset_id"]))
        article["source_asset_ids"] = sorted(
            {
                next(iter(asset_ids))
                for asset_ids in sources_by_title.values()
                if len(asset_ids) == 1
            }
        )
        return article

    async def generate_questions(
        objective: LearningObjectiveBundle,
        article: dict[str, Any],
        key: str,
        repair_instruction: RepairInstruction | None = None,
        previous_question_revision: int | None = None,
    ) -> tuple[ReadingQuestionArtifact, ...]:
        await check_material_sources(row)
        revision = _revision_from_key(key)
        if repair_instruction is not None and repair_instruction["scope"] == "question_bank":
            if previous_question_revision is None:
                raise RuntimeError("personalized_previous_question_revision_missing")
            assessment = await _cached_personalized_question_repair(
                material_id=material_id,
                revision=revision,
                previous_revision=previous_question_revision,
                objective=objective,
                article=article,
                repair_instruction=repair_instruction,
            )
        else:
            assessment = await _cached_personalized_assessment(
                material_id=material_id,
                revision=revision,
                objective=objective,
                article=article,
                repair_instruction=repair_instruction,
            )
        return build_question_artifacts(
            material_id=material_id,
            objective=objective,
            article=article,
            assessment=assessment,
        )

    async def generate_language(
        objective: LearningObjectiveBundle,
        article: dict[str, Any],
        key: str,
        repair_instruction: RepairInstruction | None = None,
    ) -> tuple[GrammarAnalysisArtifact, ...]:
        await check_material_sources(row)
        assessment = await _cached_personalized_assessment(
            material_id=material_id,
            revision=_revision_from_key(key),
            objective=objective,
            article=article,
            repair_instruction=repair_instruction,
        )
        return build_grammar_artifacts(
            material_id=material_id,
            objective=objective,
            article=article,
            drafts=assessment.grammar_annotations,
        )

    async def publish(state: PersonalizedContentState, key: str) -> str:
        await check_material_sources(row)
        return await _publish_reviewed_material(
            material_id=material_id,
            claimed_by=str(row["claimed_by"]),
            state=dict(state),
            publish_key=key,
            graph_thread_id=str(row["graph_thread_id"]),
        )

    async def validate_package(
        state: PersonalizedContentState,
    ) -> tuple[QualityReport, ...] | dict[str, Any]:
        structural_report = structural_quality_reports(dict(state))[0]
        article = dict(state["article"])
        article_artifact = ContentArtifact.model_validate(article["artifact"])
        if reviewer is None:
            return (
                structural_report,
                QualityReport(
                    report_id=f"{article_artifact.artifact_id}_review_agent_fixture_v1",
                    artifact_id=article_artifact.artifact_id,
                    validator_id="personalized_content_review_agent_fixture",
                    validator_version="v1",
                    result=QualityResult.PASS,
                    severity=QualitySeverity.INFO,
                    confidence=1.0,
                ),
            )
        objective = LearningObjectiveBundle.model_validate(state["objective_bundle"])
        questions, grammar = await _persisted_reading_components(
            material_id, dict(state), objective, article_artifact.artifact_id
        )
        guidance = objective.reading_question_guidance
        allowed_tiers = (
            guidance.allowed_difficulty_tiers if guidance else get_args(ReadingQuestionTier)
        )
        candidate = {
            "title": article["title"],
            "paragraphs": [
                {"paragraph_id": f"personalized_p_{index:02d}", "text": paragraph}
                for index, paragraph in enumerate(article["paragraphs"], start=1)
            ],
            "focus_points": article.get("focus_points", []),
            "question_bank": [
                {
                    "question_type": question["question_type"],
                    "difficulty_tier": question["difficulty_tier"],
                    "prompt": question["prompt"],
                    "options": question["options"],
                    "correct_answer": question["correct_answer"],
                    "evidence_quote": question["minimum_evidence"]["text_quote"],
                    "evidence_paragraph": question["minimum_evidence"]["paragraph_id"],
                    "hints": question["hints"],
                    "public_explanation": question["public_explanation"],
                }
                for question in questions
            ],
            "grammar_annotations": [
                {
                    "construction_id": annotation["construction_id"],
                    "tested_facet": annotation["tested_facet"],
                    "paragraph": annotation["paragraph_id"],
                    "example_sentence": annotation["analysis"]["span"]["text_quote"],
                    "explanation": annotation["analysis"]["explanation"],
                    "task_kind": annotation["task_kind"],
                    "prompt": annotation["prompt"],
                    "hint": annotation["hint"],
                    "options": annotation["options"],
                    "expected_answer": annotation["expected_answer"],
                    "correct_text": annotation["correct_text"],
                    "incorrect_text": annotation["incorrect_text"],
                }
                for annotation in grammar
            ],
        }
        await check_material_sources(row)
        await ensure_model_usage_available()
        with capture_review_attempts() as provider_attempts:
            try:
                result = await asyncio.to_thread(
                    reviewer.review,
                    ContentReviewRequest(
                        content_type="matched_reading",
                        source_item={
                            "title": "learner-supplied reading"
                            if row["source_kind"] == "imported"
                            else "learning goal",
                            "difficulty": {
                                key: value
                                for key, value in adaptation_profile.items()
                                if key != "next_evidence_constraint"
                            },
                            "reading_question_guidance": {
                                "allowed_question_types": get_args(ReadingQuestionType),
                                "allowed_difficulty_tiers": allowed_tiers,
                                "preferred_question_types": (
                                    guidance.preferred_question_types if guidance else ()
                                ),
                            },
                            "grammar_targets": [
                                target.model_dump(
                                    mode="json",
                                    include={"construction_id", "target_facets", "task_strategies"},
                                )
                                for target in objective.target_grammar_structures
                            ],
                            "generation_boundary": (
                                "The article is supplied by the learner and is kept verbatim. "
                                "Review the text, questions and grammar activities. "
                                "Any proposed repairs must preserve the supplied text."
                                if row["source_kind"] == "imported"
                                else "Review the generated article and exercises together."
                            ),
                        },
                        candidate_item=candidate,
                    ),
                )
            except Exception as exc:
                balance_error = provider_balance_error_from(
                    exc,
                    provider=str(getattr(reviewer, "name", get_settings().model_adapter)),
                )
                if balance_error is not None:
                    raise balance_error from exc
                raise
            finally:
                for attempt in provider_attempts:
                    await record_provider_attempt(attempt)
        provider_attempt = provider_attempts[-1] if provider_attempts else None
        input_tokens, output_tokens, counting_method = provider_token_usage(
            provider_attempt.usage if provider_attempt is not None else None,
            request_payload=candidate,
            output=result.model_dump_json(),
        )
        settings = get_settings()
        reviewer_provider = str(getattr(reviewer, "name", settings.model_adapter))
        requested_model = (
            provider_attempt.requested_model
            if provider_attempt is not None
            else {
                "ollama": settings.ollama_chat_model,
                "deepseek": settings.deepseek_chat_model,
                "longcat": settings.longcat_chat_model,
            }.get(reviewer_provider, reviewer_provider)
        )
        await record_model_usage(
            provider=reviewer_provider,
            model=(provider_attempt.usage.model if provider_attempt is not None else None)
            or requested_model,
            requested_model=requested_model,
            operation="personalized_content_review",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=Decimal(
                str(getattr(reviewer, "estimated_cost_usd", settings.model_estimated_cost_usd))
            ),
            counting_method=counting_method,
        )
        result = _check_question_tiers(result, questions, allowed_tiers)
        result = await _blind_check_reviewed_questions(
            result,
            candidate,
            repaired_indices=state.get("repaired_question_indices", []),
        )
        return build_personalized_review_validation(
            state=state,
            structural_report=structural_report,
            result=result,
        )

    async def decide_review(
        state: PersonalizedContentState,
        reports: tuple[QualityReport, ...],
    ) -> dict[str, Any]:
        return decide_personalized_review(state, reports)

    async def observe_step(step: str, phase: StepPhase, next_step: str | None) -> None:
        await record_material_generation_step(row, step, phase, next_step=next_step)

    return build_personalized_content_graph(
        article_generator=generate_article,
        question_generator=generate_questions,
        quality_validator=lambda _objective, _article, _questions: (),
        language_generator=generate_language,
        package_quality_validator=validate_package,
        review_decider=decide_review,
        publisher=publish,
        observe_step=observe_step,
        checkpointer=checkpointer,
        graph_version=str(row["graph_version"] or GRAPH_VERSION),
    )


def _check_question_tiers(
    result: ContentReviewResult,
    questions: list[dict[str, Any]],
    allowed_tiers: tuple[str, ...],
) -> ContentReviewResult:
    violations = [
        ContentReviewIssue(
            severity="high",
            field_path=f"question_bank[{index}].difficulty_tier",
            explanation=f"Tier {question['difficulty_tier']} is outside the frozen tiers.",
            required_fix=f"Write a question at one of these tiers: {', '.join(allowed_tiers)}.",
        )
        for index, question in enumerate(questions)
        if question["difficulty_tier"] not in allowed_tiers
    ]
    if not violations:
        return result
    violation_paths = {issue.field_path for issue in violations}
    existing = [issue for issue in result.issues if issue.field_path not in violation_paths]
    issues = sorted(
        [*existing, *violations],
        key=lambda issue: issue.severity not in {"critical", "high"},
    )
    return result.model_copy(
        update={
            "verdict": "revise" if result.verdict == "approve" else result.verdict,
            "scores": result.scores.model_copy(
                update={"difficulty_alignment": min(result.scores.difficulty_alignment, 3)}
            ),
            "issues": issues[:8],
            "summary": (
                "Some questions are outside the difficulty tiers frozen for this material."
                if result.verdict == "approve"
                else result.summary
            ),
        }
    )


async def _blind_check_reviewed_questions(
    result: ContentReviewResult,
    candidate: dict[str, Any],
    *,
    repaired_indices: list[int],
) -> ContentReviewResult:
    if not result.passes_release_gate():
        return result

    questions = candidate["question_bank"]
    paragraphs = {item["paragraph_id"]: item["text"] for item in candidate["paragraphs"]}
    passage = "\n\n".join(paragraphs.values())
    blind_inputs = [
        {
            "question_index": index,
            "evidence": (
                passage
                if question.get("question_type") == "main_idea"
                else (
                    question["evidence_quote"]
                    if index in repaired_indices
                    else paragraphs[question["evidence_paragraph"]]
                )
            ),
            "stem": question["prompt"],
            "options": [
                {"option_id": option["option_id"], "text": option["text"]}
                for option in question["options"]
            ],
        }
        for index, question in enumerate(questions)
        if index in repaired_indices
        or evidence_has_ambiguous_relationship(question["evidence_quote"])
    ]
    if not blind_inputs:
        return result
    adapter = personalized_assessment_adapter(get_settings())
    if adapter is None:
        raise RuntimeError("personalized_blind_review_model_unavailable")
    review = await adapter.blind_review_questions(blind_inputs)
    expected_indices = {question["question_index"] for question in blind_inputs}
    if {item.question_index for item in review.questions} != expected_indices or len(
        review.questions
    ) != len(expected_indices):
        raise ValueError("personalized_blind_review_scope_mismatch")

    issues = [
        ContentReviewIssue(
            severity="high",
            field_path=f"question_bank[{item.question_index}].correct_answer",
            explanation=item.reason,
            required_fix="Replace the question with one answer that follows from its evidence.",
        )
        for item in review.questions
        if item.supported_option_ids != [questions[item.question_index]["correct_answer"]]
    ]
    if not issues:
        return result
    return result.model_copy(
        update={
            "verdict": "revise",
            "scores": result.scores.model_copy(
                update={"answerability": 3, "evidence_grounding": 3}
            ),
            "issues": [*issues, *result.issues][:8],
            "summary": (
                "Blind review did not confirm the marked answer as the sole supported choice."
            ),
        }
    )


def build_personalized_review_validation(
    *,
    state: PersonalizedContentState,
    structural_report: QualityReport,
    result: ContentReviewResult,
) -> dict[str, Any]:
    """Map a reviewer result to the production quality-report contract."""

    article = dict(state["article"])
    article_artifact = ContentArtifact.model_validate(article["artifact"])
    revision = int(state.get("repair_attempts", 0))
    if result.passes_release_gate(minimum_score=4):
        review_report = QualityReport(
            report_id=f"{article_artifact.artifact_id}_review_agent_r{revision}_v1",
            artifact_id=article_artifact.artifact_id,
            validator_id="personalized_content_review_agent",
            validator_version=CONTENT_REVIEW_PROMPT_VERSION,
            result=QualityResult.PASS,
            severity=QualitySeverity.INFO,
            confidence=0.9,
        )
    else:
        scope = _review_repair_scope(result, article_editable=_article_editable(state))
        review_report = QualityReport(
            report_id=f"{article_artifact.artifact_id}_review_agent_r{revision}_v1",
            artifact_id=article_artifact.artifact_id,
            validator_id="personalized_content_review_agent",
            validator_version=CONTENT_REVIEW_PROMPT_VERSION,
            result=(QualityResult.REJECT if result.verdict == "reject" else QualityResult.REVISE),
            issue_code=_review_issue_code(scope),
            severity=(
                QualitySeverity.BLOCKER if result.verdict == "reject" else QualitySeverity.ERROR
            ),
            repair_scope=(scope,),
            confidence=0.9,
        )
    return {
        "reports": [
            structural_report.model_dump(mode="json"),
            review_report.model_dump(mode="json"),
        ],
        "review_evidence": result.model_dump(mode="json"),
    }


def decide_personalized_review(
    state: PersonalizedContentState,
    reports: tuple[QualityReport, ...],
) -> dict[str, Any]:
    """Apply the production repair policy to persisted reviewer evidence."""

    revision = int(state.get("repair_attempts", 0))
    article_editable = _article_editable(state)
    raw_result = state.get("review_evidence")
    if not isinstance(raw_result, dict):
        legacy_report = next(
            (item for item in reports if item.result is not QualityResult.PASS),
            reports[-1],
        )
        legacy_scope = legacy_report.repair_scope[0] if legacy_report.repair_scope else "article"
        repairable = article_editable or legacy_scope != "article"
        return {
            "action": "revise" if repairable and revision < 2 else "reject",
            "reviewer_id": "personalized_content_review_agent",
            "reason": "legacy_checkpoint_review_feedback_unavailable",
            "reviewer_verdict": legacy_report.result.value,
            "repairable": repairable,
            "repair_scope": legacy_scope,
            "required_fixes": [
                "Regenerate the scoped candidate and satisfy the independent quality report."
            ],
            "issue_code": (
                legacy_report.issue_code.value
                if legacy_report.issue_code is not None
                else QualityIssueCode.SEMANTIC_REVIEW_NOT_RUN.value
            ),
            "source_report_id": legacy_report.report_id,
        }
    result = ContentReviewResult.model_validate(raw_result)
    scope = _review_repair_scope(result, article_editable=article_editable)
    repairable = article_editable or scope != "article"
    report = next(
        (item for item in reports if item.validator_id == "personalized_content_review_agent"),
        reports[-1],
    )
    scoped = [
        issue for issue in result.issues if _review_issue_scope(issue.field_path) in {scope, None}
    ]
    decision: dict[str, Any] = {
        "action": "revise" if repairable and revision < 2 else "reject",
        "reviewer_id": "personalized_content_review_agent",
        "reason": result.summary,
        "reviewer_verdict": result.verdict,
        "repairable": repairable,
        "repair_scope": scope,
        "required_fixes": list(result.model_copy(update={"issues": scoped}).revision_feedback()),
        "issue_code": _review_issue_code(scope).value,
        "source_report_id": report.report_id,
    }
    if scope == "question_bank":
        question_findings = [
            f"{issue.field_path}: {issue.explanation}"
            for issue in scoped
            if _review_issue_scope(issue.field_path) == "question_bank"
            and issue.severity in {"critical", "high", "medium"}
        ]
        grammar_issues = [
            issue
            for issue in result.issues
            if _review_issue_scope(issue.field_path) == "grammar_annotations"
        ]
        grammar_fixes = [
            f"{issue.field_path}: {issue.required_fix}"
            for issue in grammar_issues
            if issue.severity in {"critical", "high", "medium"}
        ]
        if grammar_fixes:
            decision["grammar_fixes"] = grammar_fixes
        if result.scores.question_diversity < 4 and not any(
            issue.field_path.lstrip("$.") == "question_diversity"
            and issue.severity in {"critical", "high", "medium"}
            for issue in scoped
        ):
            decision["required_fixes"].insert(
                0,
                "question_diversity: Use distinct cognitive operations supported by this article.",
            )
            question_findings.insert(
                0, "question_diversity: The bank did not meet the diversity score."
            )
        if question_findings:
            decision["question_findings"] = question_findings
    return decision


def _article_editable(state: PersonalizedContentState) -> bool:
    artifact = state.get("article", {}).get("artifact", {})
    producer_version: object = artifact.get("producer_version")
    return producer_version != "imported-reading-v1"


def _review_issue_scope(field_path: str) -> str | None:
    field = field_path.lstrip("$.").partition("[")[0].partition(".")[0].lower()
    if field in {"article", "paragraph", "paragraphs", "title", "focus_points"}:
        return "article"
    if field in {"grammar", "grammar_annotations"}:
        return "grammar_annotations"
    if field in {"question", "questions", "question_bank", "question_diversity"}:
        return "question_bank"
    return None


def _review_repair_scope(result: ContentReviewResult, *, article_editable: bool = True) -> str:
    scoped = [(_review_issue_scope(issue.field_path), issue.severity) for issue in result.issues]
    if article_editable and any(
        scope == "article" and severity in {"high", "critical"} for scope, severity in scoped
    ):
        return "article"
    scopes = {scope for scope, _ in scoped}
    if "question_bank" in scopes:
        return "question_bank"
    if "grammar_annotations" in scopes:
        return "grammar_annotations"
    if (
        "article" not in scopes
        and min(
            result.scores.answerability,
            result.scores.evidence_grounding,
            result.scores.difficulty_alignment,
            result.scores.question_diversity,
            result.scores.hint_progression,
        )
        < 4
    ):
        return "question_bank"
    return "article"


def _review_issue_code(scope: str) -> QualityIssueCode:
    return {
        "article": QualityIssueCode.ARTICLE_COHERENCE_FAILED,
        "question_bank": QualityIssueCode.QUESTION_NOT_ANSWERABLE,
        "grammar_annotations": QualityIssueCode.GRAMMAR_PARSE_LOW_CONFIDENCE,
    }[scope]


async def review_personalized_material(
    *,
    material_id: str,
    reviewer_id: str,
    action: str,
    reason: str,
    repair_scope: str | None = None,
) -> dict[str, Any]:
    row, contexts, adaptation_profile, requeued = await _personalized_graph_context(material_id)
    if requeued:
        return dict(row)
    if row["status"] not in {"awaiting_review", "ready", "rejected"}:
        raise ValueError("personalized_material_not_reviewable")
    if row["status"] == "ready" and row["quality_status"] == "semantic_reviewed":
        return dict(row)
    if row["status"] == "rejected":
        raise ValueError("personalized_material_already_rejected")
    review_claim = f"review:{reviewer_id}:{uuid4().hex}"
    claimed_row = await _claim_personalized_review(
        row=dict(row),
        review_claim=review_claim,
    )
    database_url = get_settings().database_url.get_secret_value()

    async def resume_review() -> None:
        async with open_postgres_checkpointer(database_url) as saver:
            graph = _build_personalized_material_graph(
                row=claimed_row,
                contexts=contexts,
                adaptation_profile=adaptation_profile,
                checkpointer=saver,
            )
            result = await graph.ainvoke(
                Command(
                    resume={
                        "action": action,
                        "reviewer_id": reviewer_id,
                        "reason": reason,
                        "repair_scope": repair_scope,
                    }
                ),
                _graph_config(claimed_row),
                durability="sync",
            )
        if result.get("__interrupt__"):
            await _persist_review_candidate(claimed_row, dict(result))
        elif result.get("workflow_status") == "completed":
            await acknowledge_published_material_checkpoint(
                material_id, str(claimed_row["graph_thread_id"])
            )
        elif result.get("workflow_status") == "rejected":
            await _reject_reviewed_material(
                material_id=material_id,
                claimed_by=review_claim,
                reviewer_id=reviewer_id,
                reason=reason,
                graph_thread_id=str(claimed_row["graph_thread_id"]),
            )

    try:
        with (
            learner_usage_scope(
                str(claimed_row["learner_id"]),
                workflow_run_id=material_id,
                workflow_budget_started_at=claimed_row.get("workflow_budget_started_at"),
            ),
            model_input_guard(lambda: check_material_sources(claimed_row)),
        ):
            await run_with_material_lease(material_id, review_claim, resume_review())
    except MaterialSourcesChanged:
        await requeue_after_source_change(claimed_row)
    finally:
        await _release_personalized_review_claim(
            material_id=material_id,
            review_claim=review_claim,
        )
    async with get_engine().connect() as connection:
        updated = (
            (
                await connection.execute(
                    sa.select(tables.personalized_training_materials).where(
                        tables.personalized_training_materials.c.material_id == material_id
                    )
                )
            )
            .mappings()
            .one()
        )
    return dict(updated)
