from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256

import sqlalchemy as sa
from fastapi import Request
from sqlalchemy.dialects.postgresql import insert as pg_insert

from pigfive.agent import AnnotationAnalysisGateway, GatewayOutcome, ModelBudget
from pigfive.agent import AnnotationAnalysisRequest as GatewayAnnotationAnalysisRequest
from pigfive.agent.runtime.model_tool_runtime import SqlAlchemyModelToolRuntime
from pigfive.agent.tools import ToolContext, ToolResult, ToolStatus
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.agent.workflows.context_lab import ContextLabWorkflow
from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.integrations.models.model_adapters import annotation_analysis_adapter
from pigfive.materials.personalized_reading_content import material_row_for_task
from pigfive.materials.personalized_reading_content import (
    paragraph_text as personalized_paragraph_text,
)
from pigfive.materials.personalized_reading_content import (
    validate_span as personalized_validate_span,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.learner_level_service import enqueue_level_assessment
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.commands import AddAnnotation, RemoveAnnotation
from pigfive.reading.errors import DomainError
from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_challenges import (
    reveal_grammar_challenge_answer,
    reveal_grammar_challenge_hint,
    verify_grammar_correction,
)
from pigfive.reading.models import TaskType, TextSpan
from pigfive.reading.route_runtime import (
    IdempotencyKey,
    content_catalog,
    learner_router,
    repository,
    tool_executor,
)
from pigfive.reading.route_support import (
    _find_replay,
    _grammar_challenge_update,
    _id,
    _model_tool_context,
    _reading_grammar_challenge,
    _recall_agent_memory,
    _request_hash,
    _require_tool_success,
    _save,
    learner_task_view,
)
from pigfive.reading.schemas import (
    AnnotationAnalysisRequest,
    AnnotationAnalysisView,
    AnnotationRequest,
    GrammarChallengeUpdateView,
    GrammarCorrectionRequest,
    LearnerTaskView,
    MaterialFeedbackRequest,
    MaterialFeedbackView,
    RemoveAnnotationRequest,
)
from pigfive.reading.vocabulary_dictionary import (
    netem_vocabulary_dictionary,
    record_vocabulary_learning,
)
from pigfive.settings import get_settings


@learner_router.get("/tasks/{task_id}", response_model=LearnerTaskView)
async def get_task(task_id: str) -> LearnerTaskView:
    async with get_engine().connect() as connection:
        task = await repository.load(connection, task_id)
    return learner_task_view(task)


@learner_router.post(
    "/tasks/{task_id}/material-feedback",
    response_model=MaterialFeedbackView,
)
async def submit_material_feedback(
    request: Request,
    task_id: str,
    body: MaterialFeedbackRequest,
) -> MaterialFeedbackView:
    identity: LearnerIdentity = request.state.learner_identity
    now = datetime.now(UTC)
    async with get_engine().begin() as connection:
        task = await repository.load(connection, task_id)
        if task.task_type not in {TaskType.CALIBRATION_READING, TaskType.MATCHED_READING}:
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "material_feedback_requires_reading_task",
                task.version,
            )
        inserted = await connection.scalar(
            pg_insert(tables.material_feedback_events)
            .values(
                feedback_id=_id("material_feedback"),
                learner_id=identity.learner_id,
                workflow_run_id=task.workflow_run_id,
                task_id=task.task_id,
                content_version_id=task.current_material.content_version_id,
                sentiment=body.sentiment,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=[tables.material_feedback_events.c.task_id])
            .returning(tables.material_feedback_events.c.feedback_id)
        )
        row = (
            (
                await connection.execute(
                    sa.select(tables.material_feedback_events).where(
                        tables.material_feedback_events.c.task_id == task.task_id
                    )
                )
            )
            .mappings()
            .one()
        )
        if inserted is not None:
            await enqueue_level_assessment(
                connection,
                learner_id=identity.learner_id,
                workflow_run_id=task.workflow_run_id,
                trigger_kind="material_feedback",
                trigger_key=f"material_feedback:{task.task_id}",
                now=now,
            )
    return MaterialFeedbackView(
        sentiment=str(row["sentiment"]),
        created_at=row["created_at"],
    )


@learner_router.post(
    "/tasks/{task_id}/grammar-challenge/hint",
    response_model=GrammarChallengeUpdateView,
)
async def reveal_grammar_hint(task_id: str) -> GrammarChallengeUpdateView:
    async with get_engine().begin() as connection:
        task = await repository.load(connection, task_id)
        challenge = await _reading_grammar_challenge(connection, task)
        state = await reveal_grammar_challenge_hint(
            connection,
            task.task_id,
            task.current_material.content_version_id,
            challenge,
        )
        return await _grammar_challenge_update(connection, task, challenge, state)


@learner_router.post(
    "/tasks/{task_id}/grammar-challenge/answer",
    response_model=GrammarChallengeUpdateView,
)
async def reveal_grammar_answer(task_id: str) -> GrammarChallengeUpdateView:
    async with get_engine().begin() as connection:
        task = await repository.load(connection, task_id)
        challenge = await _reading_grammar_challenge(connection, task)
        state = await reveal_grammar_challenge_answer(
            connection,
            task.task_id,
            task.current_material.content_version_id,
            challenge,
        )
        return await _grammar_challenge_update(
            connection,
            task,
            challenge,
            state,
            feedback=(
                "已放弃本次作答，正确写法和恢复后的原文已显示。"
                if challenge.task_kind is GrammarTaskKind.CORRECT_FORM
                else "已放弃本次作答，参考答案已显示。"
            ),
        )


@learner_router.post(
    "/tasks/{task_id}/grammar-challenge/verify",
    response_model=GrammarChallengeUpdateView,
)
async def verify_grammar_challenge(
    task_id: str,
    body: GrammarCorrectionRequest,
) -> GrammarChallengeUpdateView:
    async with get_engine().begin() as connection:
        task = await repository.load(connection, task_id)
        challenge = await _reading_grammar_challenge(connection, task)
        state, correct = await verify_grammar_correction(
            connection,
            task.task_id,
            task.current_material.content_version_id,
            challenge,
            body.correction,
        )
        success_feedback, retry_feedback = _grammar_task_feedback(challenge.task_kind)
        return await _grammar_challenge_update(
            connection,
            task,
            challenge,
            state,
            verification_correct=correct,
            feedback=success_feedback if correct else retry_feedback,
        )


def _grammar_task_feedback(task_kind: GrammarTaskKind) -> tuple[str, str]:
    return {
        GrammarTaskKind.CORRECT_FORM: (
            "修改正确，文章已恢复为正确原文。",
            "还不正确，文章暂未修改。请结合句子结构再检查一次。",
        ),
        GrammarTaskKind.IDENTIFY_SPAN: (
            "定位正确，本次结构识别证据已记录。",
            "定位还不正确，请回到原句核对结构边界。",
        ),
        GrammarTaskKind.RELATION_CHOICE: (
            "判断正确，本次意义或作用证据已记录。",
            "判断还不正确，请回到原句核对两部分的关系。",
        ),
        GrammarTaskKind.RECONSTRUCT: (
            "还原正确，本次结构恢复证据已记录。",
            "还原还不正确，请检查省略、语序和目标结构。",
        ),
    }[task_kind]


@learner_router.post("/tasks/{task_id}/annotations", response_model=LearnerTaskView)
async def add_annotation(
    task_id: str, body: AnnotationRequest, idempotency_key: IdempotencyKey
) -> LearnerTaskView:
    idempotency_key = sha256(f"{task_id}:{idempotency_key}".encode()).hexdigest()
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "add_annotation")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        span = TextSpan(**body.span.model_dump())
        personalized_row = await material_row_for_task(connection, previous)
        if personalized_row is not None:
            personalized_validate_span(personalized_row, span)
        else:
            content_catalog.validate_span(previous.current_material.content_version_id, span)
        transition = previous.add_annotation(
            AddAnnotation(
                expected_version=body.expected_version,
                annotation_id=_id("annotation"),
                kind=body.kind,
                span=span,
                user_explanation=body.user_explanation,
                analysis_snapshot=(
                    AnnotationAnalysisView.model_validate(body.analysis).model_dump(mode="json")
                    if body.analysis is not None
                    else None
                ),
                now=datetime.now(UTC),
            )
        )
        task, replayed = await _save(
            connection,
            previous,
            transition,
            idempotency_key,
            body,
            "add_annotation",
        )
    return learner_task_view(task, replayed)


@learner_router.post(
    "/tasks/{task_id}/annotations/{annotation_id}/undo",
    response_model=LearnerTaskView,
)
async def undo_annotation(
    task_id: str,
    annotation_id: str,
    body: RemoveAnnotationRequest,
    idempotency_key: IdempotencyKey,
) -> LearnerTaskView:
    idempotency_key = sha256(f"{task_id}:{idempotency_key}".encode()).hexdigest()
    async with get_engine().begin() as connection:
        replay = await _find_replay(connection, idempotency_key, body, "remove_annotation")
        if replay is not None:
            return learner_task_view(replay, True)
        previous = await repository.load(connection, task_id)
        transition = previous.remove_annotation(
            RemoveAnnotation(
                expected_version=body.expected_version,
                annotation_id=annotation_id,
                now=datetime.now(UTC),
            )
        )
        task, replayed = await _save(
            connection,
            previous,
            transition,
            idempotency_key,
            body,
            "remove_annotation",
        )
    return learner_task_view(task, replayed)


@learner_router.post(
    "/tasks/{task_id}/annotations/analyze",
    response_model=AnnotationAnalysisView,
)
async def analyze_annotation(
    task_id: str,
    body: AnnotationAnalysisRequest,
    request: Request,
) -> AnnotationAnalysisView:
    identity: LearnerIdentity = request.state.learner_identity
    async with get_engine().begin() as connection:
        task = await repository.load(connection, task_id)
        if body.expected_version != task.version:
            raise DomainError(
                PublicErrorCode.SESSION_CONFLICT,
                "expected_version_mismatch",
                task.version,
            )
        if task.task_type is TaskType.MICRO_EXPRESSION:
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "annotation_analysis_reading_only",
            )

        span = TextSpan(**body.span.model_dump())
        if body.analysis_mode == "intensive_reading":
            if not body.learner_translation or not body.learner_component_marks:
                raise DomainError(
                    PublicErrorCode.SAVE_NOT_CONFIRMED,
                    "intensive_reading_attempt_required",
                )
            for mark in body.learner_component_marks:
                if (
                    mark.end <= mark.start
                    or mark.end > len(span.text_quote)
                    or span.text_quote[mark.start : mark.end] != mark.text_quote
                ):
                    raise DomainError(
                        PublicErrorCode.SAVE_NOT_CONFIRMED,
                        "intensive_reading_component_span_invalid",
                    )
        elif body.follow_up is not None:
            raise DomainError(
                PublicErrorCode.SAVE_NOT_CONFIRMED,
                "intensive_reading_follow_up_requires_context",
            )
        content_version_id = task.current_material.content_version_id
        personalized_row = await material_row_for_task(connection, task)
        if personalized_row is not None:
            personalized_validate_span(personalized_row, span)
            paragraph_context = personalized_paragraph_text(personalized_row, span.paragraph_id)
        else:
            content_catalog.validate_span(content_version_id, span)
            paragraph_context = content_catalog.paragraph_text(
                content_version_id, span.paragraph_id
            )
        plan = ContextLabWorkflow().plan_annotation_analysis(
            learner_question=body.learner_question,
            selected_text=span.text_quote,
            paragraph_context=paragraph_context,
        )
        dictionary_entry = (
            netem_vocabulary_dictionary().lookup(span.text_quote)
            if plan.selection_scope == "word_or_phrase"
            else None
        )
        dictionary_familiar_word_senses = (
            dictionary_entry.contextual_familiar_senses(span.text_quote, paragraph_context)
            if dictionary_entry is not None
            else ()
        )
        settings = get_settings()
        budget_row = (
            (
                await connection.execute(
                    sa.select(
                        tables.workflow_runs.c.model_call_count,
                        tables.workflow_runs.c.cost_usd,
                    ).where(tables.workflow_runs.c.workflow_run_id == task.workflow_run_id)
                )
            )
            .mappings()
            .one()
        )
        gateway = AnnotationAnalysisGateway(
            annotation_analysis_adapter(settings),
            timeout_seconds=settings.annotation_analysis_timeout_seconds,
            allow_remote=bool(settings.enable_remote_model_calls),
        )
        if dictionary_entry is not None:
            analysis_cache_variant = dictionary_entry.provider_ref
        elif settings.model_adapter == "deepseek":
            analysis_cache_variant = f"deepseek:{settings.deepseek_chat_model}"
        elif settings.model_adapter == "longcat":
            analysis_cache_variant = f"longcat:{settings.longcat_chat_model}"
        elif settings.model_adapter == "ollama":
            analysis_cache_variant = f"ollama:{settings.ollama_chat_model}"
        else:
            analysis_cache_variant = settings.model_adapter
        request_digest = sha256(
            (
                f"{_request_hash(body)}:netem-5530-v1:intensive-agent-v1:"
                f"contextual-familiar-sense-v1:{analysis_cache_variant}"
            ).encode()
        ).hexdigest()

        async def invoke_annotation_model(tool_runtime: ToolContext) -> ToolResult[object]:
            memories = (
                ()
                if dictionary_entry is not None
                else await _recall_agent_memory(
                    tool_runtime,
                    agent_name="reading.analyze_selection.v1",
                    query=f"{span.text_quote}\n{body.learner_question}",
                )
            )
            gateway_result = await gateway.generate(
                GatewayAnnotationAnalysisRequest(
                    workflow_run_id=task.workflow_run_id,
                    task_id=task.task_id,
                    content_version_id=content_version_id,
                    selected_text=span.text_quote,
                    paragraph_context=paragraph_context,
                    selection_scope=plan.selection_scope,
                    learner_question=body.learner_question,
                    analysis_mode=body.analysis_mode,
                    learner_translation=body.learner_translation,
                    learner_component_marks=tuple(
                        (mark.role, mark.start, mark.end, mark.text_quote)
                        for mark in body.learner_component_marks
                    ),
                    follow_up_target_kind=(
                        body.follow_up.target_kind if body.follow_up is not None else None
                    ),
                    follow_up_target_label=(
                        body.follow_up.target_label if body.follow_up is not None else None
                    ),
                    follow_up_target_content=(
                        body.follow_up.target_content if body.follow_up is not None else None
                    ),
                    follow_up_question=(
                        body.follow_up.question if body.follow_up is not None else None
                    ),
                    fallback_focus=plan.fallback_focus,
                    fallback_diagnosis=plan.fallback_diagnosis,
                    fallback_breakdown=plan.fallback_breakdown,
                    fallback_next_check=plan.fallback_next_check,
                    fallback_translation=plan.fallback_translation,
                    fallback_vocabulary_note=plan.fallback_vocabulary_note,
                    fallback_grammar_structure=plan.fallback_grammar_structure,
                    dictionary_vocabulary_note=(
                        dictionary_entry.note if dictionary_entry is not None else None
                    ),
                    dictionary_provider_ref=(
                        (
                            f"{dictionary_entry.provider_ref}:contextual-familiar-sense-v1"
                            if dictionary_familiar_word_senses
                            else dictionary_entry.provider_ref
                        )
                        if dictionary_entry is not None
                        else None
                    ),
                    dictionary_familiar_word_senses=dictionary_familiar_word_senses,
                    learner_memory=tuple((memory.title, memory.content) for memory in memories),
                ),
                ModelBudget(
                    call_count=int(budget_row["model_call_count"]),
                    cost_usd=Decimal(str(budget_row["cost_usd"])),
                    max_calls=settings.annotation_analysis_max_calls_per_slice,
                    max_cost_usd=settings.annotation_analysis_max_cost_usd_per_slice,
                ),
            )
            return ToolResult(
                status=ToolStatus.SUCCEEDED,
                data=gateway_result,
                used_fallback=gateway_result.used_fallback,
                estimated_cost_usd=gateway_result.estimated_cost_usd,
                actual_cost_usd=gateway_result.actual_cost_usd,
            )

        tool_name = "reading.analyze_selection.v1"
        tool_context = _model_tool_context(
            task=task,
            learner_id=identity.learner_id,
            expected_task_version=body.expected_version,
            tool_name=tool_name,
            request_digest=request_digest,
            # The gateway must have time to return and persist its fallback on timeout.
            timeout_seconds=settings.annotation_analysis_timeout_seconds + 10,
            annotation_guidance_requested=plan.annotation_guidance_requested,
            intensive_reading_requested=body.analysis_mode == "intensive_reading",
        )
        model_tool_runtime = SqlAlchemyModelToolRuntime(connection)
        cached_response = await model_tool_runtime.reserve(
            context=tool_context,
            tool_name=tool_name,
            request_hash=request_digest,
        )
        if cached_response is not None:
            cached_response["replayed"] = True
            cached_response["learning_count"] = (
                await record_vocabulary_learning(
                    connection,
                    learner_id=identity.learner_id,
                    entry=dictionary_entry,
                    increment=False,
                )
                if dictionary_entry is not None
                else None
            )
            cached_response.setdefault(
                "analysis_status",
                "review_required" if cached_response.get("source") == "model" else "abstained",
            )
            cached_response.setdefault("confidence", None)
            cached_response.setdefault("provider_ref", None)
            return AnnotationAnalysisView.model_validate(cached_response)

        async def analyze_selection_application(tool_runtime: ToolContext) -> ToolResult[object]:
            gateway_tool_result = await invoke_annotation_model(tool_runtime)
            result = _require_tool_success(gateway_tool_result)
            now = datetime.now(UTC)
            await connection.execute(
                tables.model_invocations.insert().values(
                    invocation_id=_id("model_invocation"),
                    invocation_key=tool_runtime.invocation_key,
                    workflow_run_id=task.workflow_run_id,
                    task_id=task.task_id,
                    input_attempt_version_id=f"annotation_analysis_{request_digest[:48]}",
                    purpose="annotation_confusion_analysis",
                    adapter=result.adapter,
                    prompt_version=result.prompt_version,
                    outcome=result.outcome.value,
                    is_remote=result.used_remote_call,
                    estimated_cost_usd=result.estimated_cost_usd,
                    actual_cost_usd=result.actual_cost_usd,
                    latency_ms=result.latency_ms,
                    output_hash=result.output_hash,
                    focus=result.focus,
                    evidence_start=result.evidence_start,
                    evidence_end=result.evidence_end,
                    evidence_hash=result.evidence_hash,
                    rejection_code=result.rejection_code,
                    created_at=now,
                )
            )
            if result.used_remote_call:
                await connection.execute(
                    tables.workflow_runs.update()
                    .where(tables.workflow_runs.c.workflow_run_id == task.workflow_run_id)
                    .values(
                        model_call_count=tables.workflow_runs.c.model_call_count + 1,
                        cost_usd=tables.workflow_runs.c.cost_usd + result.actual_cost_usd,
                        updated_at=now,
                    )
                )
            learning_count = (
                await record_vocabulary_learning(
                    connection,
                    learner_id=identity.learner_id,
                    entry=dictionary_entry,
                    increment=True,
                )
                if result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
                and dictionary_entry is not None
                else None
            )
            response = AnnotationAnalysisView(
                analysis_id=_id("annotation_analysis"),
                analysis_status=(
                    "resolved"
                    if result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
                    else (
                        "review_required"
                        if result.outcome is GatewayOutcome.VALIDATED_MODEL
                        else "abstained"
                    )
                ),
                confidence=None,
                provider_ref=(
                    f"dictionary:{result.prompt_version}"
                    if result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
                    else (
                        f"model:{result.adapter}:{result.prompt_version}"
                        if result.outcome is GatewayOutcome.VALIDATED_MODEL
                        else None
                    )
                ),
                focus=result.focus,
                selection_scope=result.selection_scope,
                translation=result.translation,
                vocabulary_note=result.vocabulary_note,
                learning_count=learning_count,
                grammar_structure=list(result.grammar_structure),
                sentence_components=[
                    {
                        "role": role,
                        "start": start,
                        "end": end,
                        "text_quote": text_quote,
                        "explanation": explanation,
                    }
                    for role, start, end, text_quote, explanation in result.sentence_components
                ],
                component_map_status=result.component_map_status,
                component_map_reason_codes=list(result.component_map_reason_codes),
                grammar_points=[
                    {"text_quote": text_quote, "explanation": explanation}
                    for text_quote, explanation in result.grammar_points
                ],
                collocations=[
                    {"text_quote": text_quote, "explanation": explanation}
                    for text_quote, explanation in result.collocations
                ],
                familiar_word_senses=[
                    {"text_quote": text_quote, "explanation": explanation}
                    for text_quote, explanation in result.familiar_word_senses
                ],
                translation_review=(
                    result.translation_review.model_dump(mode="json")
                    if result.translation_review is not None
                    else None
                ),
                knowledge_cards=[card.model_dump(mode="json") for card in result.knowledge_cards],
                follow_up_answer=(
                    result.follow_up_answer.model_dump(mode="json")
                    if result.follow_up_answer is not None
                    else None
                ),
                diagnosis=result.diagnosis,
                breakdown=list(result.breakdown),
                next_check=result.next_check,
                source=(
                    "local_dictionary"
                    if result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
                    else (
                        "model"
                        if result.outcome is GatewayOutcome.VALIDATED_MODEL
                        else "local_fallback"
                    )
                ),
                reason_code=result.reason_code,
                boundary_note=(
                    "词典释义可作参考。请结合原句的词性、搭配和逻辑判断具体含义。"
                    if result.outcome is GatewayOutcome.VALIDATED_LOCAL_RESOURCE
                    else (
                        "当前结果尚未经过已冻结词典或句法 Provider 验证, 只能作为分析建议；"
                        "低置信度结果不会写成已确认知识。"
                        if result.outcome is GatewayOutcome.VALIDATED_MODEL
                        else (
                            "当前仅提供分析步骤, 未完成可靠词义或句法解析；不回答题目、不代读全文。"
                        )
                    )
                ),
            )
            await model_tool_runtime.complete(
                context=tool_runtime,
                response_payload=response.model_dump(mode="json"),
                output_hash=result.output_hash,
            )
            return ToolResult(
                status=ToolStatus.SUCCEEDED,
                data=response,
                used_fallback=result.used_fallback,
                estimated_cost_usd=result.estimated_cost_usd,
                actual_cost_usd=result.actual_cost_usd,
                version_before=task.version,
                version_after=task.version,
            )

        tool_result = await tool_executor.execute(
            tool_name,
            tool_context,
            analyze_selection_application,
            payload=body.model_dump(mode="json"),
            usage_port=model_tool_runtime,
            audit_port=SqlAlchemyToolAuditPort(connection),
            policy_port=SqlAlchemyToolPolicyPort(connection),
        )
        return AnnotationAnalysisView.model_validate(_require_tool_success(tool_result))


# ruff: noqa: RUF001
