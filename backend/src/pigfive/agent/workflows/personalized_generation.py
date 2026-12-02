from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Literal

import httpx2
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert

from pigfive.agent.agents.grammar_curriculum import (
    deterministic_generated_grammar_sentence,
    generated_article_grammar_requirements,
    generated_article_grammar_target,
)
from pigfive.agent.runtime.model_errors import ModelProviderRequestError
from pigfive.agent.runtime.provider_admission import (
    ProviderAdmissionRejected,
    ProviderAdmissionUnavailable,
)
from pigfive.agent.workflows.personalized_article_repair import (
    apply_concession_repair,
    duplicate_concession_repair,
)
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_content_graph import RepairInstruction
from pigfive.agent.workflows.personalized_model_outputs import FRESH_QUESTION_OUTPUT_CONTEXT
from pigfive.agent.workflows.personalized_package import (
    build_grammar_artifacts,
    build_question_artifacts,
)
from pigfive.agent.workflows.personalized_question_repair import (
    QuestionRepairUnavailable,
    apply_question_repairs,
    plan_question_repair,
)
from pigfive.agent.workflows.personalized_runtime import (
    GENERATION_LEASE,
    MAX_GENERATION_ATTEMPTS,
    MaterialLeaseLostError,
    _model_balance_failure,
)
from pigfive.integrations.models.model_adapters import (
    PersonalizedAssessmentOutput,
    PersonalizedReadingOutput,
    personalized_assessment_adapter,
    personalized_reading_adapter,
)
from pigfive.materials.content_quality import LearningObjectiveBundle, stable_content_hash
from pigfive.materials.generation_failures import material_failure_code
from pigfive.materials.personalized_operations import (
    MaterialSourcesChanged,
    _insert_event,
    _record_event,
    check_material_sources,
    requeue_after_source_change,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings


async def _cached_personalized_reading(
    *,
    material_id: str,
    revision: int,
    contexts: tuple[dict[str, Any], ...],
    material_row: dict[str, Any] | None = None,
    goal: str,
    adaptation_profile: dict[str, Any],
    objective: LearningObjectiveBundle,
    repair_instruction: RepairInstruction | None = None,
    previous_article: dict[str, Any] | None = None,
) -> PersonalizedReadingOutput:
    required_targets = generated_article_grammar_requirements(objective)
    previous = (
        PersonalizedReadingOutput.model_validate(
            {key: previous_article[key] for key in PersonalizedReadingOutput.model_fields}
        )
        if previous_article is not None
        else None
    )
    fixes = repair_instruction["required_fixes"] if repair_instruction else []
    focus_only = bool(fixes) and all(
        fix.partition(":")[0].strip().lstrip("$.").partition("[")[0].partition(".")[0].lower()
        == "focus_points"
        for fix in fixes
    )
    request = {
        "contexts": contexts,
        "goal": goal,
        "adaptation_profile": adaptation_profile,
        "objective": objective.model_dump(mode="json"),
        "revision": revision,
        "repair_instruction": repair_instruction,
    }
    if previous is not None:
        request["previous_article"] = previous.model_dump(mode="json")
    invocation_key = _model_invocation_key(material_id, "article", revision)
    request_hash = stable_content_hash(request)
    cached = await _reserve_or_load_model_invocation(
        invocation_key=invocation_key,
        material_id=material_id,
        tool_name="personalized_reading.generate",
        request_hash=request_hash,
    )
    if cached is not None:
        try:
            cached_output = PersonalizedReadingOutput.model_validate(cached)
            _validate_reading_candidate(cached_output, contexts, objective)
        except (ValidationError, ValueError) as exc:
            await _record_event(
                material_id,
                event_type="reading_cache_rejected",
                stage="generating",
                message="缓存文章未通过校验。正在重新生成同目标的文章",
                detail={"reason_type": type(exc).__name__, "revision": revision},
            )
        else:
            return cached_output

    async def generate_candidate(
        validation_feedback: str | None = None,
    ) -> PersonalizedReadingOutput:
        if material_row is not None:
            await check_material_sources(material_row)
        candidate = await generate_personalized_reading(
            contexts,
            goal=goal,
            adaptation_profile=adaptation_profile,
            required_grammar_targets=required_targets,
            repair_instruction=repair_instruction,
            validation_feedback=validation_feedback,
            previous_article=previous,
        )
        if previous is not None and focus_only:
            return previous.model_copy(update={"focus_points": candidate.focus_points})
        return candidate

    draft: PersonalizedReadingOutput | None = None
    try:
        try:
            draft = await generate_candidate()
            _validate_reading_candidate(draft, contexts, objective)
            output = draft
        except (ValidationError, ValueError) as exc:
            if get_settings().model_adapter == "deterministic_fixture":
                raise
            feedback = (
                "reading_schema_invalid"
                if isinstance(exc, ValidationError)
                else str(exc).split(":", maxsplit=1)[0]
            )
            repair = (
                duplicate_concession_repair(draft.paragraphs, objective)
                if draft is not None
                and feedback == "personalized_article_grammar_target_not_unique"
                else None
            )
            detail: dict[str, Any] = {"reason_code": feedback, "revision": revision}
            if repair is not None:
                detail.update(
                    repair_mode="sentence",
                    paragraph_index=repair.paragraph_index,
                    sentence_start=repair.start,
                    sentence_end=repair.end,
                )
            else:
                detail["repair_mode"] = "full_article"
            await _record_event(
                material_id,
                event_type="reading_candidate_retried",
                stage="generating",
                message=(
                    "文章含有第二处让步句。模型将只改写该句"
                    if repair is not None
                    else "文章未通过结构校验。模型将按同一目标重试一次"
                ),
                detail=detail,
            )
            if draft is not None and repair is not None:
                if material_row is not None:
                    await check_material_sources(material_row)
                adapter = personalized_reading_adapter(get_settings())
                assert adapter is not None
                replacement = await adapter.rewrite_repeated_concession(
                    paragraph=draft.paragraphs[repair.paragraph_index],
                    sentence=repair.sentence,
                )
                output = apply_concession_repair(draft, repair, replacement)
            else:
                output = await generate_candidate(feedback)
            _validate_reading_candidate(output, contexts, objective)
    except Exception:
        await _release_model_invocation(invocation_key, request_hash)
        raise
    await _complete_material_model_invocation(
        invocation_key=invocation_key,
        request_hash=request_hash,
        response_payload=output.model_dump(mode="json"),
    )
    return output


def _validate_reading_candidate(
    output: PersonalizedReadingOutput,
    contexts: tuple[dict[str, Any], ...],
    objective: LearningObjectiveBundle,
) -> None:
    normalized_paragraphs = {
        " ".join(paragraph.casefold().split()) for paragraph in output.paragraphs
    }
    if len(normalized_paragraphs) != len(output.paragraphs):
        raise ValueError("personalized_paragraph_duplicate")
    if set(output.source_titles).difference(str(context["title"]) for context in contexts):
        raise ValueError("personalized_source_titles_invalid")
    generated_article_grammar_target(paragraphs=output.paragraphs, objective=objective)


async def _cached_personalized_question_repair(
    *,
    material_id: str,
    revision: int,
    previous_revision: int,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    repair_instruction: RepairInstruction,
) -> PersonalizedAssessmentOutput:
    _validated_assessment_fallback_repair(repair_instruction, revision=revision)
    previous = await _load_cached_assessment(material_id=material_id, revision=previous_revision)
    previous_questions = [question.model_dump(mode="json") for question in previous.questions]
    invocation_key = _model_invocation_key(material_id, "question_repair", revision)
    request_hash = stable_content_hash(
        {
            "article": article,
            "objective": objective.model_dump(mode="json"),
            "previous_questions": previous_questions,
            "repair_instruction": repair_instruction,
        }
    )
    cached = await _reserve_or_load_model_invocation(
        invocation_key=invocation_key,
        material_id=material_id,
        tool_name="personalized_reading.repair_questions",
        request_hash=request_hash,
    )
    if cached is not None:
        return PersonalizedAssessmentOutput.model_validate(cached)
    try:
        adapter = personalized_assessment_adapter(get_settings())
        if adapter is None:
            raise QuestionRepairUnavailable("question_repair_model_unavailable")
        paragraphs = [str(value) for value in article["paragraphs"]]
        plan = plan_question_repair(
            paragraphs,
            previous.questions,
            required_fixes=repair_instruction["required_fixes"],
            attempt=revision,
        )
        try:
            request = {
                "previous_question_shapes": [
                    {
                        "question_index": index,
                        "stem": question.stem,
                        "question_type": question.question_type,
                        "difficulty_tier": question.difficulty_tier,
                        "answer_option_id": question.answer_option_id,
                    }
                    for index, question in enumerate(previous.questions)
                ],
                "review_feedback": repair_instruction,
            }
            if guidance := objective.reading_question_guidance:
                request["reading_question_guidance"] = guidance.model_dump(mode="json")
            if invalid_fields := repair_instruction.get("invalid_candidate_fields"):
                request["invalid_candidate_fields"] = invalid_fields
            if plan.rebuild_bank:
                bank = await adapter.rebuild_question_bank(
                    request={
                        **request,
                        "review_feedback": {
                            "attempt": repair_instruction["attempt"],
                            "scope": "question_bank",
                            "question_findings": repair_instruction.get(
                                "question_findings", repair_instruction["required_fixes"]
                            ),
                        },
                        "paragraphs": paragraphs,
                        "existing_grammar_activities": [
                            {
                                "construction_id": annotation.construction_id,
                                "task_kind": annotation.task_kind,
                                "sentence": annotation.correct_text,
                                "prompt": annotation.prompt,
                            }
                            for annotation in previous.grammar_annotations
                        ],
                        "objective": objective.model_dump(
                            mode="json", exclude={"generation_adaptation_profile"}
                        ),
                    }
                )
                questions = bank.questions
                if len(questions) != len(previous.questions):
                    raise QuestionRepairUnavailable("question_repair_scope_mismatch")
                if questions == previous.questions:
                    raise QuestionRepairUnavailable("question_repair_unchanged")
            else:
                repaired = await adapter.repair_questions(
                    request={
                        **request,
                        "indexed_feedback": plan.indexed_feedback,
                        "evidence_by_index": {
                            index: asdict(evidence)
                            for index, evidence in plan.evidence_by_index.items()
                        },
                    }
                )
                questions = apply_question_repairs(previous.questions, plan, repaired)
            output = previous.model_copy(update={"questions": questions})
            build_question_artifacts(
                material_id=material_id, objective=objective, article=article, assessment=output
            )
        except QuestionRepairUnavailable:
            raise
        except (ValidationError, ValueError) as exc:
            invalid_fields = (
                _invalid_schema_fields(exc)
                if isinstance(exc, ValidationError)
                else _invalid_question_contract_fields(exc)
            )
            raise QuestionRepairUnavailable(
                "question_repair_invalid_candidate", invalid_fields=invalid_fields
            ) from exc
        except ModelProviderRequestError as exc:
            if exc.reason_code not in {
                "model_output_json_invalid",
                "model_response_content_missing",
                "model_response_json_invalid",
            }:
                raise
            raise QuestionRepairUnavailable(exc.reason_code) from exc
    except Exception as exc:
        await _release_model_invocation(invocation_key, request_hash)
        if isinstance(exc, QuestionRepairUnavailable):
            detail: dict[str, Any] = {"reason_code": str(exc), "revision": revision}
            if exc.invalid_fields:
                detail["invalid_fields"] = exc.invalid_fields
            await _record_event(
                material_id,
                event_type="question_repair_unavailable",
                stage="generating",
                message="阅读题返修没有产出满足校验要求的候选题包",
                detail=detail,
            )
        raise
    await _complete_material_model_invocation(
        invocation_key=invocation_key,
        request_hash=request_hash,
        response_payload=output.model_dump(mode="json"),
    )
    return output


async def _cached_personalized_assessment(
    *,
    material_id: str,
    revision: int,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    repair_instruction: RepairInstruction | None = None,
) -> PersonalizedAssessmentOutput:
    repair_scope, repair_attempt, repair_issue_code = _validated_assessment_fallback_repair(
        repair_instruction,
        revision=revision,
    )
    request = {
        "objective": objective.model_dump(mode="json"),
        "article": article,
        "revision": revision,
        "repair_instruction": repair_instruction,
    }
    invocation_key = _model_invocation_key(material_id, "assessment", revision)
    request_hash = stable_content_hash(request)
    cached = await _reserve_or_load_model_invocation(
        invocation_key=invocation_key,
        material_id=material_id,
        tool_name="personalized_reading.assess",
        request_hash=request_hash,
    )
    settings = get_settings()
    adapter = personalized_assessment_adapter(settings)

    def validate_candidate(
        candidate: object,
        *,
        fresh_questions: bool = True,
    ) -> tuple[PersonalizedAssessmentOutput, Exception | None, tuple[str, ...]]:
        return _validated_component_fallback(
            material_id=material_id,
            objective=objective,
            article=article,
            candidate=candidate,
            repair_scope=repair_scope,
            repair_attempt=repair_attempt,
            repair_issue_code=repair_issue_code,
            fresh_questions=fresh_questions,
        )

    model_input: dict[str, Any] = {
        "title": str(article["title"]),
        "paragraphs": [str(value) for value in article["paragraphs"]],
        "objective_bundle": objective.model_dump(
            mode="json", exclude={"generation_adaptation_profile"}
        ),
        "repair_instruction": repair_instruction,
        "compact_objective": settings.personalized_compact_prompts_enabled,
    }
    output: PersonalizedAssessmentOutput | None = None
    fallback_error: Exception | None = None
    replaced_components: tuple[str, ...] = ()
    try:
        if cached is not None:
            output, fallback_error, replaced_components = validate_candidate(
                cached, fresh_questions=False
            )
            if fallback_error is None:
                return output
        elif adapter is None:
            output = _deterministic_assessment_fallback(
                objective=objective,
                article=article,
                repair_scope=repair_scope,
                repair_attempt=repair_attempt,
                repair_issue_code=repair_issue_code,
            )
        else:
            try:
                candidate = await adapter.generate(**model_input)
            except (ValueError, ModelProviderRequestError) as exc:
                if isinstance(exc, ModelProviderRequestError) and exc.reason_code not in {
                    "model_output_json_invalid",
                    "model_response_content_missing",
                    "model_response_json_invalid",
                }:
                    raise
                fallback_error = exc
                replaced_components = _ALL_ASSESSMENT_COMPONENTS
            else:
                output, fallback_error, replaced_components = validate_candidate(candidate)
        if adapter is not None and repair_scope is None and "question_bank" in replaced_components:
            assert fallback_error is not None
            details = _assessment_fallback_detail(
                fallback_error,
                revision=revision,
                article=article,
                replaced_components=replaced_components,
            )
            await _record_event(
                material_id,
                event_type="assessment_candidate_retried",
                stage="generating",
                message="阅读题未通过结构校验。正在基于同一篇正文重新出题",
                detail=details,
            )
            candidate = await adapter.generate(**model_input, question_feedback=details)
            if output is not None and "grammar_annotations" not in replaced_components:
                if isinstance(candidate, PersonalizedAssessmentOutput):
                    candidate = candidate.model_dump(mode="json")
                if isinstance(candidate, dict):
                    candidate = {**candidate, "grammar_annotations": output.grammar_annotations}
            output, fallback_error, replaced_components = validate_candidate(candidate)
            if "question_bank" in replaced_components:
                raise ValueError("personalized_question_contract_invalid") from fallback_error
        if output is None:
            output = _deterministic_assessment_fallback(
                objective=objective,
                article=article,
                repair_scope=repair_scope,
                repair_attempt=repair_attempt,
                repair_issue_code=repair_issue_code,
            )
        _validate_personalized_assessment(
            material_id=material_id,
            objective=objective,
            article=article,
            assessment=output,
        )
    except Exception:
        await _release_model_invocation(invocation_key, request_hash)
        raise
    if repair_scope == "grammar_annotations":
        replaced_components = tuple(
            component for component in replaced_components if component == repair_scope
        )
    if fallback_error is not None and replaced_components:
        await _record_event(
            material_id,
            event_type="assessment_deterministic_fallback",
            stage="generating",
            message="模型题包未通过确定性门, 已基于同一篇个性化文章生成可验证题包",
            detail=_assessment_fallback_detail(
                fallback_error,
                revision=revision,
                article=article,
                replaced_components=replaced_components,
            ),
        )
    await _complete_material_model_invocation(
        invocation_key=invocation_key,
        request_hash=request_hash,
        response_payload=output.model_dump(mode="json"),
    )
    return output


_ASSESSMENT_FIELDS = {
    "questions": "question_bank",
    "grammar_annotations": "grammar_annotations",
}
_ALL_ASSESSMENT_COMPONENTS = tuple(_ASSESSMENT_FIELDS.values())
_QUESTION_CONTRACT_FIELDS = {
    "question_evidence_not_in_article": "evidence_quote",
    "personalized_paragraph_index_invalid": "evidence_paragraph_index",
    "question_answer_option_invalid": "answer_option_id",
    "question_answer_option_missing": "answer_option_id",
    "question_option_ids_must_be_unique": "options",
    "question_distractor_requires_error_mechanism": "options.error_mechanism",
    "question_hint_leaks_answer": "hints",
}


def _deterministic_assessment_fallback(
    *,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    repair_scope: str | None,
    repair_attempt: int,
    repair_issue_code: str | None,
) -> PersonalizedAssessmentOutput:
    return deterministic_assessment(
        article=article,
        objective=objective,
        repair_scope=repair_scope,
        repair_attempt=repair_attempt,
        repair_issue_code=repair_issue_code,
    )


def _validated_component_fallback(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    candidate: object,
    repair_scope: str | None,
    repair_attempt: int,
    repair_issue_code: str | None,
    fresh_questions: bool = False,
) -> tuple[PersonalizedAssessmentOutput, Exception | None, tuple[str, ...]]:
    """Replace each attributable invalid component once, validating the full hybrid each time."""

    def deterministic_candidate() -> PersonalizedAssessmentOutput:
        return _deterministic_assessment_fallback(
            objective=objective,
            article=article,
            repair_scope=repair_scope,
            repair_attempt=repair_attempt,
            repair_issue_code=repair_issue_code,
        )

    safe: PersonalizedAssessmentOutput | None = None
    first_error: Exception | None = None
    replaced: list[str] = []
    context = FRESH_QUESTION_OUTPUT_CONTEXT if fresh_questions else None
    try:
        output = PersonalizedAssessmentOutput.model_validate(candidate, context=context)
    except ValidationError as exc:
        first_error = exc
        safe = deterministic_candidate()
        missing_or_invalid = {
            error["loc"][0] if error["loc"] else None
            for error in exc.errors(include_input=False, include_context=False, include_url=False)
        }
        if isinstance(candidate, dict) and missing_or_invalid.issubset(_ASSESSMENT_FIELDS):
            replacements = {
                field: getattr(safe, field)
                for field in _ASSESSMENT_FIELDS
                if field in missing_or_invalid
            }
            output = PersonalizedAssessmentOutput.model_validate(
                {**candidate, **replacements}, context=context
            )
            replaced = [_ASSESSMENT_FIELDS[field] for field in replacements]
        else:
            output = safe
            replaced = list(_ALL_ASSESSMENT_COMPONENTS)

    while True:
        try:
            _validate_personalized_assessment(
                material_id=material_id,
                objective=objective,
                article=article,
                assessment=output,
            )
            return output, first_error, tuple(replaced)
        except (ValidationError, ValueError) as exc:
            if len(replaced) == len(_ALL_ASSESSMENT_COMPONENTS):
                raise ValueError("personalized_assessment_component_fallback_exhausted") from exc
            component = _assessment_component_for_error(exc)
            if first_error is None or (repair_scope is None and component == "question_bank"):
                first_error = exc
        safe = safe or deterministic_candidate()
        if component is None or component in replaced:
            output = safe
            replaced = list(_ALL_ASSESSMENT_COMPONENTS)
        else:
            replaced.append(component)
            field = "questions" if component == "question_bank" else "grammar_annotations"
            output = output.model_copy(update={field: getattr(safe, field)})


def _assessment_component_for_error(error: Exception) -> str | None:
    return {
        "question_contract_invalid": "question_bank",
        "grammar_targets_mismatch": "grammar_annotations",
        "grammar_contract_invalid": "grammar_annotations",
    }.get(_assessment_fallback_reason(error))


def _validated_assessment_fallback_repair(
    repair_instruction: RepairInstruction | None,
    *,
    revision: int,
) -> tuple[str | None, int, str | None]:
    """Accept only graph-sanitized assessment repair control data for fallback variants."""

    if repair_instruction is None:
        return None, 0, None
    scope = repair_instruction.get("scope")
    if scope not in {"question_bank", "grammar_annotations"}:
        return None, 0, None
    attempt = repair_instruction.get("attempt")
    issue_code = repair_instruction.get("issue_code")
    required_fixes = repair_instruction.get("required_fixes")
    if (
        isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt != revision
        or attempt not in {1, 2}
        or not isinstance(required_fixes, list)
        or not required_fixes
        or not all(isinstance(item, str) and item.strip() for item in required_fixes)
        or not isinstance(issue_code, str)
        or not issue_code.strip()
        or not str(repair_instruction.get("source_report_id", "")).strip()
    ):
        raise ValueError("personalized_assessment_repair_instruction_invalid")
    return scope, attempt, issue_code


def _assessment_fallback_detail(
    error: Exception,
    *,
    revision: int,
    article: dict[str, Any],
    replaced_components: tuple[str, ...] = _ALL_ASSESSMENT_COMPONENTS,
) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "reason_code": _assessment_fallback_reason(error),
        "revision": revision,
        "article_content_hash": _article_content_hash(article),
        "replaced_components": list(replaced_components),
    }
    if isinstance(error, ValidationError):
        detail["invalid_fields"] = _invalid_schema_fields(error)
    elif detail["reason_code"] == "question_contract_invalid":
        detail["invalid_fields"] = _invalid_question_contract_fields(error.__cause__)
    return detail


def _invalid_schema_fields(error: ValidationError) -> list[dict[str, str]]:
    errors = error.errors(include_input=False, include_context=False, include_url=False)
    return [{"path": ".".join(map(str, item["loc"])), "code": item["type"]} for item in errors[:5]]


def _invalid_question_contract_fields(error: BaseException | None) -> list[dict[str, str]]:
    if isinstance(error, ValidationError):
        details = [
            (str(item.get("ctx", {}).get("error", "")), "")
            for item in error.errors(include_input=False, include_url=False)
        ]
    else:
        code, _, ordinal = str(error).partition(":")
        details = [(code, ordinal)]
    return [
        {
            "path": (
                f"questions.{int(ordinal) - 1}.{_QUESTION_CONTRACT_FIELDS[code]}"
                if ordinal.isdecimal()
                else f"questions[].{_QUESTION_CONTRACT_FIELDS[code]}"
            ),
            "code": code,
        }
        for code, ordinal in details
        if code in _QUESTION_CONTRACT_FIELDS
    ]


def _assessment_fallback_reason(error: Exception) -> str:
    if isinstance(error, ModelProviderRequestError):
        return error.reason_code
    if isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return "provider_timeout"
    if isinstance(error, httpx2.HTTPStatusError):
        return "provider_http"
    if isinstance(error, httpx2.TransportError):
        return "provider_transport"
    if isinstance(error, ValidationError):
        return "schema_invalid"
    message = str(error).split(":", maxsplit=1)[0]
    return {
        "personalized_question_contract_invalid": "question_contract_invalid",
        "personalized_assessment_grammar_targets_mismatch": "grammar_targets_mismatch",
        "personalized_grammar_contract_invalid": "grammar_contract_invalid",
    }.get(message, "contract_invalid")


def _article_content_hash(article: dict[str, Any]) -> str:
    artifact = article.get("artifact")
    if isinstance(artifact, dict):
        content_hash = artifact.get("content_hash")
        if isinstance(content_hash, str) and content_hash:
            return content_hash
    return stable_content_hash(
        {
            "title": article.get("title"),
            "paragraphs": article.get("paragraphs"),
            "focus_points": article.get("focus_points", []),
        }
    )


def _validate_personalized_assessment(
    *,
    material_id: str,
    objective: LearningObjectiveBundle,
    article: dict[str, Any],
    assessment: PersonalizedAssessmentOutput,
) -> None:
    try:
        build_question_artifacts(
            material_id=material_id, objective=objective, article=article, assessment=assessment
        )
    except (ValidationError, ValueError) as exc:
        raise ValueError("personalized_question_contract_invalid") from exc

    required_targets = {target.construction_id for target in objective.target_grammar_structures}
    matched_targets = {item.construction_id for item in assessment.grammar_annotations}
    if matched_targets != required_targets or len(assessment.grammar_annotations) != len(
        required_targets
    ):
        raise ValueError("personalized_assessment_grammar_targets_mismatch")
    try:
        build_grammar_artifacts(
            material_id=material_id,
            objective=objective,
            article=article,
            drafts=assessment.grammar_annotations,
        )
    except (ValidationError, ValueError) as exc:
        raise ValueError("personalized_grammar_contract_invalid") from exc


async def _load_cached_assessment(
    *,
    material_id: str,
    revision: int,
    component: Literal["question_bank", "grammar_annotations"] = "question_bank",
) -> PersonalizedAssessmentOutput:
    assessment_key = _model_invocation_key(material_id, "assessment", revision)
    question_repair_key = _model_invocation_key(material_id, "question_repair", revision)
    keys = (
        (assessment_key, question_repair_key) if component == "question_bank" else (assessment_key,)
    )
    invocation = tables.model_invocation_ledger.c
    async with get_engine().connect() as connection:
        payload = await connection.scalar(
            sa.select(invocation.response_payload)
            .where(
                invocation.invocation_key.in_(keys),
                invocation.status == "completed",
            )
            .order_by((invocation.invocation_key == question_repair_key).desc())
            .limit(1)
        )
    if not isinstance(payload, dict):
        raise RuntimeError("personalized_assessment_cache_missing")
    return PersonalizedAssessmentOutput.model_validate(payload)


async def _reserve_or_load_model_invocation(
    *,
    invocation_key: str,
    material_id: str,
    tool_name: str,
    request_hash: str,
) -> dict[str, Any] | None:
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        inserted = await connection.execute(
            pg_insert(tables.model_invocation_ledger)
            .values(
                invocation_key=invocation_key,
                tool_name=tool_name,
                workflow_run_id=material_id,
                task_id=material_id,
                request_hash=request_hash,
                status="pending",
                response_payload=None,
                output_hash=None,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["invocation_key"])
        )
        if inserted.rowcount:
            return None
        row = (
            (
                await connection.execute(
                    sa.select(tables.model_invocation_ledger)
                    .where(tables.model_invocation_ledger.c.invocation_key == invocation_key)
                    .with_for_update()
                )
            )
            .mappings()
            .one()
        )
        if row["request_hash"] != request_hash:
            raise RuntimeError("personalized_model_invocation_hash_mismatch")
        if row["status"] == "completed" and isinstance(row["response_payload"], dict):
            return dict(row["response_payload"])
        if row["updated_at"] <= now - GENERATION_LEASE:
            await connection.execute(
                tables.model_invocation_ledger.update()
                .where(tables.model_invocation_ledger.c.invocation_key == invocation_key)
                .values(updated_at=now)
            )
            return None
    raise RuntimeError("personalized_model_invocation_in_progress")


async def _complete_material_model_invocation(
    *,
    invocation_key: str,
    request_hash: str,
    response_payload: dict[str, Any],
) -> None:
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.model_invocation_ledger.update()
            .where(
                tables.model_invocation_ledger.c.invocation_key == invocation_key,
                tables.model_invocation_ledger.c.request_hash == request_hash,
            )
            .values(
                status="completed",
                response_payload=response_payload,
                output_hash=stable_content_hash(response_payload),
                updated_at=datetime.now(UTC),
            )
        )


async def _release_model_invocation(invocation_key: str, request_hash: str) -> None:
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.model_invocation_ledger.delete().where(
                tables.model_invocation_ledger.c.invocation_key == invocation_key,
                tables.model_invocation_ledger.c.status == "pending",
                tables.model_invocation_ledger.c.request_hash == request_hash,
            )
        )


def _generation_failure_reason(exc: Exception, error_code: str) -> str:
    if isinstance(exc, ModelProviderRequestError):
        if exc.reason_code == "provider_transport_error" and isinstance(
            exc.__cause__, httpx2.TimeoutException
        ):
            return "provider_timeout"
        return exc.reason_code
    if isinstance(exc, ProviderAdmissionRejected):
        return exc.reason_code
    if isinstance(exc, ProviderAdmissionUnavailable):
        return "provider_admission_unavailable"
    if isinstance(exc, httpx2.TimeoutException):
        return "provider_timeout"
    if isinstance(exc, httpx2.TransportError):
        return "provider_transport_error"
    if isinstance(exc, httpx2.HTTPStatusError):
        if exc.response.status_code == 429:
            return "provider_rate_limited"
        return (
            "provider_server_error"
            if exc.response.status_code >= 500
            else "provider_request_rejected"
        )
    return material_failure_code(error_code)


async def _handle_langgraph_generation_failure(
    row: dict[str, Any],
    exc: Exception,
    *,
    failed_node: str | None,
) -> str:
    if isinstance(exc, MaterialSourcesChanged):
        try:
            await requeue_after_source_change(row)
        except PermissionError as revalidation_error:
            exc = revalidation_error
        else:
            return "requested"
    now = datetime.now(UTC)
    attempts = int(row["generation_attempt_count"])
    balance_failure = _model_balance_failure(exc)
    invalid_source = isinstance(exc, PermissionError) or str(exc) == (
        "imported_article_grammar_target_unavailable"
    )
    terminal = invalid_source or balance_failure is not None or attempts >= MAX_GENERATION_ATTEMPTS
    delay = timedelta(seconds=30 * 2 ** max(0, attempts - 1))
    status = "generation_failed" if terminal else "requested"
    error_code = (
        balance_failure[0]
        if balance_failure is not None
        else f"{type(exc).__name__}:{str(exc)[:80]}"
    )
    async with get_engine().begin() as connection:
        result = await connection.execute(
            tables.personalized_training_materials.update()
            .where(
                tables.personalized_training_materials.c.material_id == row["material_id"],
                tables.personalized_training_materials.c.claimed_by == row["claimed_by"],
            )
            .values(
                status=status,
                generation_error_code=error_code,
                next_generation_attempt_at=None if terminal else now + delay,
                claimed_by=None,
                lease_expires_at=None,
                updated_at=now,
            )
        )
        if not result.rowcount:
            raise MaterialLeaseLostError(str(row["material_id"])) from exc
        await _insert_event(
            connection,
            material_id=str(row["material_id"]),
            event_type="generation_failed" if terminal else "generation_retry_scheduled",
            stage=status,
            attempt=attempts,
            message=(
                balance_failure[1]
                if balance_failure is not None
                else "材料来源无法通过阅读训练校验"
                if invalid_source
                else "失败节点已保留检查点, 等待人工修复后继续"
                if terminal
                else "失败节点已保留检查点, 已安排从该节点自动恢复"
            ),
            detail={
                "error_code": error_code,
                "reason_code": _generation_failure_reason(exc, error_code),
                "diagnostic": str(exc)[:1000],
                "runtime_kind": "langgraph",
                "graph_thread_id": row.get("graph_thread_id"),
                "failed_node": failed_node,
                "recovery_mode": (
                    "human_checkpoint_resume" if terminal else "automatic_checkpoint_resume"
                ),
            },
            occurred_at=now,
        )
    return status


def _model_invocation_key(material_id: str, component: str, revision: int) -> str:
    return sha256(f"{material_id}:{component}:r{revision}".encode()).hexdigest()


def _revision_from_key(key: str) -> int:
    marker = key.rsplit(":r", maxsplit=1)
    if len(marker) != 2 or not marker[1].isdigit():
        raise ValueError("personalized_component_revision_missing")
    return int(marker[1])


async def generate_personalized_reading(
    contexts: tuple[dict[str, Any], ...],
    *,
    goal: str,
    adaptation_profile: dict[str, Any] | None = None,
    required_grammar_targets: list[str] | None = None,
    repair_instruction: RepairInstruction | None = None,
    validation_feedback: str | None = None,
    previous_article: PersonalizedReadingOutput | None = None,
) -> PersonalizedReadingOutput:
    resolved_profile = adaptation_profile or {
        "overall_level": "developing",
        "dimensions": {},
        "confidence_band": "low",
        "instruction": "证据不足, 采用保守负荷。",
    }
    adapter = personalized_reading_adapter(get_settings())
    if adapter is not None:
        return await adapter.generate(
            contexts,
            goal=goal,
            adaptation_profile=resolved_profile,
            required_grammar_targets=required_grammar_targets or [],
            repair_instruction=repair_instruction,
            validation_feedback=validation_feedback,
            previous_article=previous_article,
        )
    return deterministic_personalized_reading(
        contexts,
        goal=goal,
        adaptation_profile=resolved_profile,
        required_grammar_targets=required_grammar_targets or [],
    )


def deterministic_personalized_reading(
    contexts: tuple[dict[str, Any], ...],
    *,
    goal: str,
    adaptation_profile: dict[str, Any],
    required_grammar_targets: list[str] | None = None,
) -> PersonalizedReadingOutput:
    constraint = adaptation_profile.get("next_evidence_constraint")
    constraint_focus = ""
    if isinstance(constraint, dict):
        targets = constraint.get("target_dimensions")
        if isinstance(targets, list) and all(isinstance(item, str) for item in targets):
            constraint_focus = f"下一证据约束: {', '.join(targets)}"
    return PersonalizedReadingOutput(
        title="A Second Look at Familiar Ideas",
        paragraphs=[
            "A learner may meet the same idea across very different settings. Recent notes "
            "about a familiar language pattern become more useful through testing in a new "
            "context instead of simple rereading.",
            "Imagine a small research team changing its plan after an early result appears "
            "convincing. "
            + deterministic_generated_grammar_sentence(required_grammar_targets or []),
            "The team does not discard earlier knowledge. Instead, the members transfer prior "
            "learning carefully, asking what still applies and what depends on the new "
            "situation. Deliberate comparison turns a remembered rule into a flexible reading "
            "skill.",
        ],
        focus_points=[
            f"目标: {goal}",
            f"当前适配水平: {adaptation_profile['overall_level']}",
            *([constraint_focus] if constraint_focus else []),
            *[f"迁移复现: {item['title']}" for item in contexts[:3]],
        ][:5],
        source_titles=[str(item["title"]) for item in contexts[:3]],
    )
