from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter

import sqlalchemy as sa
import structlog
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.dialects.postgresql import insert as pg_insert

from pigfive.agent import AnnotationAnalysisGateway
from pigfive.agent import AnnotationAnalysisRequest as GatewayAnnotationAnalysisRequest
from pigfive.agent.contracts.teaching import DEFAULT_CORRECTION_TONE
from pigfive.agent.runtime.model_tool_runtime import SqlAlchemyModelToolRuntime
from pigfive.agent.tools import ToolContext, ToolResult, ToolStatus
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.agent.workflows.context_lab import ContextLabWorkflow
from pigfive.identity.learner_auth import LearnerIdentity
from pigfive.identity.learner_preference_routes import load_learner_preferences
from pigfive.integrations.markmap_mcp import (
    MARKMAP_MCP_TOOL,
    MARKMAP_POLICY_KEY,
    MarkmapUnavailable,
    render_markmap,
)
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
from pigfive.reading.annotation_analysis_usage import (
    ANNOTATION_TOOL,
    annotation_budget,
    lock_annotation_budget,
    record_annotation_invocation,
)
from pigfive.reading.annotation_analysis_view import annotation_analysis_view
from pigfive.reading.commands import AddAnnotation, RemoveAnnotation
from pigfive.reading.errors import DomainError
from pigfive.reading.follow_up_tools import follow_up_tools
from pigfive.reading.grammar_challenge import GrammarTaskKind
from pigfive.reading.grammar_challenges import (
    reveal_grammar_challenge_answer,
    reveal_grammar_challenge_hint,
    verify_grammar_correction,
)
from pigfive.reading.intensive_answer_events import IntensiveAnswerAttempt, intensive_failure_reason
from pigfive.reading.intensive_assets import archive_intensive_reading
from pigfive.reading.intensive_delivery import IntensiveDelivery
from pigfive.reading.intensive_details import open_intensive_detail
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
    Identifier,
    LearnerTaskView,
    MaterialFeedbackRequest,
    MaterialFeedbackView,
    RemoveAnnotationRequest,
    SpanInput,
)
from pigfive.reading.sentence_notes import (
    SentenceMindMapView,
    SentenceNotesView,
    restore_sentence_notes,
    sentence_notes_markdown,
)
from pigfive.reading.vocabulary_dictionary import record_vocabulary_learning
from pigfive.reading.word_analysis import analyze_word
from pigfive.settings import get_settings

logger = structlog.get_logger(__name__)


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


@learner_router.post("/tasks/{task_id}/annotations/{analysis_id}/mind-map")
async def create_sentence_mind_map(
    task_id: str, analysis_id: Identifier, span: SpanInput | None = None
) -> SentenceMindMapView:
    ledger = tables.model_invocation_ledger.c
    async with get_engine().connect() as connection:
        saved = (
            await connection.execute(
                sa.select(ledger.response_payload, ledger.workflow_run_id, ledger.invocation_key)
                .where(
                    ledger.task_id == task_id,
                    ledger.tool_name == ANNOTATION_TOOL,
                    ledger.status == "completed",
                    ledger.response_payload["analysis_id"].astext == analysis_id,
                )
                .order_by(ledger.created_at.desc())
                .limit(1)
            )
        ).one_or_none()
        if saved is None:
            raise HTTPException(status_code=404, detail="sentence_notes_not_found")
        stored = saved.response_payload.get("sentence_notes")
        notes = SentenceNotesView.model_validate(stored) if stored is not None else None
        if notes is None and span is not None:
            usage = tables.intensive_detail_usage.c
            bound = await connection.scalar(
                sa.select(usage.analysis_id)
                .where(
                    usage.analysis_id == analysis_id,
                    usage.task_id == task_id,
                    usage.parent_invocation_key == saved.invocation_key,
                    usage.span_digest == _request_hash(span),
                )
                .limit(1)
            )
            if bound is not None:
                analysis = AnnotationAnalysisView.model_validate(saved.response_payload)
                notes = restore_sentence_notes(span.text_quote, analysis)
        if notes is None:
            raise HTTPException(status_code=404, detail="sentence_notes_not_found")
        enabled, version = await SqlAlchemyToolPolicyPort(connection).state(
            tool_name=MARKMAP_POLICY_KEY
        )

    if not enabled:
        return SentenceMindMapView(notes=notes, tool=MARKMAP_MCP_TOOL, status="disabled")
    started = perf_counter()
    reason = None
    html = None
    try:
        html = await render_markmap(
            sentence_notes_markdown(notes), entrypoint=get_settings().markmap_mcp_entrypoint
        )
    except MarkmapUnavailable as exc:
        reason = str(exc)
        logger.warning("sentence_mind_map_unavailable", reason=reason)
    elapsed_ms = round((perf_counter() - started) * 1000)
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.audit_events.insert().values(
                audit_event_id=_id("mcp_call"),
                workflow_run_id=saved.workflow_run_id,
                invocation_key=saved.invocation_key,
                actor_type="learner",
                action=MARKMAP_POLICY_KEY,
                reason_code=reason or "succeeded",
                target_version=version,
                created_at=datetime.now(UTC),
            )
        )
    return SentenceMindMapView(
        notes=notes,
        tool=MARKMAP_MCP_TOOL,
        status="failed" if reason else "ready",
        html=html,
        reason=reason,
        elapsed_ms=elapsed_ms,
    )


@learner_router.post(
    "/tasks/{task_id}/annotations/analyze",
    response_model=AnnotationAnalysisView,
)
async def analyze_annotation(
    task_id: str,
    body: AnnotationAnalysisRequest,
    request: Request,
) -> AnnotationAnalysisView | StreamingResponse:
    if body.intensive_detail is not None:
        if body.analysis_mode != "intensive_reading" or body.follow_up or body.delivery:
            raise DomainError(PublicErrorCode.SAVE_NOT_CONFIRMED, "intensive_detail_mode_invalid")
        # Commit the open before a model request can time out or run out of quota.
        async with get_engine().begin() as connection:
            tasks = tables.learning_tasks.c
            version = await connection.scalar(
                sa.select(tasks.version).where(tasks.task_id == task_id)
            )
            if version != body.expected_version:
                raise DomainError(
                    PublicErrorCode.SESSION_CONFLICT, "expected_version_mismatch", version
                )
            eager = await open_intensive_detail(
                connection,
                body.intensive_detail,
                task_id=task_id,
                task_version=body.expected_version,
                span_digest=_request_hash(body.span),
            )
        if eager is not None:
            return eager
        return await _analyze_annotation(task_id, body, request, attempt=None)
    if body.analysis_mode != "intensive_reading":
        return await _analyze_annotation(task_id, body, request, attempt=None)
    attempt = IntensiveAnswerAttempt(task_id, "follow_up" if body.follow_up else "initial")
    try:
        return await _analyze_annotation(task_id, body, request, attempt=attempt)
    except Exception as exc:
        await attempt.record_failure(intensive_failure_reason(exc))
        raise


async def _analyze_annotation(
    task_id: str,
    body: AnnotationAnalysisRequest,
    request: Request,
    *,
    attempt: IntensiveAnswerAttempt | None,
) -> AnnotationAnalysisView | StreamingResponse:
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
        detail = body.intensive_detail
        if body.analysis_mode == "intensive_reading" and detail is None:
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
        span_digest = _request_hash(body.span)
        learner_question = "核对原句的句法和用法。" if detail is not None else body.learner_question
        plan = ContextLabWorkflow().plan_annotation_analysis(
            learner_question=learner_question,
            selected_text=span.text_quote,
            paragraph_context=paragraph_context,
        )
        word_selection = (
            body.analysis_mode == "standard" and plan.selection_scope == "word_or_phrase"
        )
        word = (
            analyze_word(span.text_quote, paragraph_context, selection_start=span.start)
            if word_selection and not plan.annotation_guidance_requested
            else None
        )
        dictionary_entry = word.entry if word else None
        sense = word.sense if word else None
        if dictionary_entry and sense:
            plan = replace(
                plan,
                fallback_diagnosis=f"可用词典中 {dictionary_entry.headword} 的义项和搭配核对原句。",
                fallback_breakdown=(dictionary_entry.note,),
            )
        settings = get_settings()
        module_delivery = (
            body.delivery == "modules"
            and attempt is not None
            and body.follow_up is None
            and any(
                media.strip().split(";")[0] == "text/event-stream"
                for media in request.headers.get("accept", "").split(",")
            )
        )
        defer_details = module_delivery and settings.annotation_analysis_defer_intensive_details
        adapter = annotation_analysis_adapter(settings)
        gateway = AnnotationAnalysisGateway(
            adapter,
            timeout_seconds=settings.annotation_analysis_timeout_seconds,
            allow_remote=bool(settings.enable_remote_model_calls),
        )
        if dictionary_entry is not None and sense is not None:
            analysis_cache_variant = dictionary_entry.provider_ref
        elif settings.model_adapter == "deepseek":
            analysis_cache_variant = f"deepseek:{settings.deepseek_chat_model}"
        elif settings.model_adapter == "longcat":
            analysis_cache_variant = f"longcat:{settings.longcat_chat_model}"
        elif settings.model_adapter == "ollama":
            analysis_cache_variant = f"ollama:{settings.ollama_chat_model}"
        else:
            analysis_cache_variant = settings.model_adapter
        if word is not None:
            lookup_ref = dictionary_entry.provider_ref if dictionary_entry else "miss"
            analysis_cache_variant += f":{lookup_ref}:remote={settings.enable_remote_model_calls}"
        if word_selection and sense is None:
            analysis_cache_variant += ":word-context-evidence-v1"
        operations: tuple[str, ...]
        if detail is not None:
            operations = (f"intensive_reading_{detail.kind}",)
        elif body.follow_up is not None:
            operations = ("intensive_reading_follow_up",)
        elif body.delivery == "modules":
            operations = (
                "intensive_reading_components",
                "intensive_reading_reference",
                "intensive_reading_translation",
            )
        else:
            operations = ("intensive_reading_grammar_analysis",)
        overrides = tuple(
            (operation, settings.model_operation_overrides[operation])
            for operation in operations
            if operation in settings.model_operation_overrides
        )
        if overrides:
            analysis_cache_variant += f":model_overrides={overrides!r}"
        if defer_details:
            analysis_cache_variant += ":deferred_details_v1"
        sentence_notes_requested = (
            body.analysis_mode == "intensive_reading" and detail is None and body.follow_up is None
        )
        translation_feedback_requested = sentence_notes_requested or (
            body.follow_up is not None and body.follow_up.target_kind == "translation_issue"
        )
        correction_tone = DEFAULT_CORRECTION_TONE
        if translation_feedback_requested:
            preferences = await load_learner_preferences(connection, identity.learner_id)
            correction_tone = preferences.preferences.correction_tone
            analysis_cache_variant += f":translation_feedback_v1:{correction_tone}"
        source_title = None
        if sentence_notes_requested:
            analysis_cache_variant += ":sentence_outline_v1"
            source = (
                personalized_row
                if personalized_row is not None
                else content_catalog.learner_item(content_version_id)
            )
            source_title = source.get("title")
        # The same offered detail uses one reservation even if clients vary unrelated fields.
        request_identity = (
            f"intensive_detail_v1:{detail.analysis_id}:{detail.kind}:{span_digest}"
            if detail is not None else _request_hash(body)
        )
        request_digest = sha256(
            (
                f"{request_identity}:netem-5530-v1:intensive-agent-v1:"
                f"contextual-familiar-sense-v1:{analysis_cache_variant}"
            ).encode()
        ).hexdigest()

        gateway_input = GatewayAnnotationAnalysisRequest(
            workflow_run_id=task.workflow_run_id,
            task_id=task.task_id,
            content_version_id=content_version_id,
            selected_text=span.text_quote,
            paragraph_context=paragraph_context,
            selection_scope=(
                "sentence_or_paragraph"
                if body.analysis_mode == "intensive_reading"
                else plan.selection_scope
            ),
            learner_question=learner_question,
            analysis_mode=body.analysis_mode,
            correction_tone=correction_tone,
            defer_intensive_details=defer_details,
            intensive_detail=detail.kind if detail is not None else None,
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
            follow_up_question=(body.follow_up.question if body.follow_up is not None else None),
            fallback_focus=plan.fallback_focus,
            fallback_diagnosis=plan.fallback_diagnosis,
            fallback_breakdown=plan.fallback_breakdown,
            fallback_next_check=plan.fallback_next_check,
            fallback_translation=plan.fallback_translation,
            fallback_vocabulary_note=(
                f"本地词典未收录该词。{plan.fallback_vocabulary_note}"
                if word and dictionary_entry is None
                else plan.fallback_vocabulary_note
            ),
            fallback_grammar_structure=plan.fallback_grammar_structure,
            word_selection_start=span.start if word_selection else None,
            dictionary_context_pending=dictionary_entry is not None and sense is None,
            dictionary_vocabulary_note=word.vocabulary_note if word else None,
            dictionary_provider_ref=(
                (
                    f"{dictionary_entry.provider_ref}:contextual-familiar-sense-v1"
                    if sense and sense.source == "reviewed_sense"
                    else dictionary_entry.provider_ref
                )
                if dictionary_entry is not None
                else None
            ),
            dictionary_familiar_word_senses=(
                ((word.word, sense.meaning),)
                if word and sense and sense.source == "reviewed_sense"
                else ()
            ),
        )

        if module_delivery:
            assert attempt is not None
            delivery_digest = sha256(f"{request_digest}:module-delivery-v1".encode()).hexdigest()
            delivery_context = _model_tool_context(
                task=task,
                learner_id=identity.learner_id,
                expected_task_version=body.expected_version,
                tool_name=ANNOTATION_TOOL,
                request_digest=delivery_digest,
                timeout_seconds=settings.annotation_analysis_timeout_seconds + 10,
                annotation_guidance_requested=plan.annotation_guidance_requested,
                intensive_reading_requested=True,
            )
            delivery = IntensiveDelivery(
                answer_attempt=attempt,
                context=delivery_context,
                request_digest=delivery_digest,
                span_digest=span_digest,
                request=gateway_input,
                gateway=gateway,
                settings=settings,
                estimate_usd=adapter.estimated_cost_usd,
                tool_payload=body.model_dump(mode="json"),
                source_title=source_title,
            )
            return StreamingResponse(
                delivery.stream(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-store, no-transform",
                    "X-Accel-Buffering": "no",
                    "Vary": "Accept",
                },
            )

        await lock_annotation_budget(connection, task.workflow_run_id)
        budget = await annotation_budget(
            connection, task.workflow_run_id, settings, adapter.estimated_cost_usd
        )

        async def invoke_annotation_model(tool_runtime: ToolContext) -> ToolResult[object]:
            memories = (
                ()
                if dictionary_entry is not None or body.follow_up is not None or detail is not None
                else await _recall_agent_memory(
                    tool_runtime,
                    agent_name="reading.analyze_selection.v1",
                    query=f"{span.text_quote}\n{body.learner_question}",
                )
            )
            gateway_result = await gateway.generate(
                replace(
                    gateway_input,
                    learner_memory=tuple((memory.title, memory.content) for memory in memories),
                    model_tools=(
                        await follow_up_tools(connection, tool_runtime, span.text_quote)
                        if body.follow_up is not None
                        and settings.model_adapter == "deepseek"
                        and settings.enable_remote_model_calls
                        else ()
                    ),
                ),
                budget,
            )
            return ToolResult(
                status=ToolStatus.SUCCEEDED,
                data=gateway_result,
                used_fallback=gateway_result.used_fallback,
                estimated_cost_usd=gateway_result.estimated_cost_usd,
                actual_cost_usd=gateway_result.actual_cost_usd,
            )

        tool_name = ANNOTATION_TOOL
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
            word_analysis_requested=word is not None,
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
            response = AnnotationAnalysisView.model_validate(cached_response)
            if sentence_notes_requested:
                await archive_intensive_reading(
                    connection,
                    learner_id=identity.learner_id,
                    source_title=source_title,
                    request=gateway_input,
                    result=response,
                )
            return response

        async def analyze_selection_application(tool_runtime: ToolContext) -> ToolResult[object]:
            gateway_tool_result = await invoke_annotation_model(tool_runtime)
            result = _require_tool_success(gateway_tool_result)
            await record_annotation_invocation(
                connection,
                result,
                invocation_key=tool_runtime.invocation_key,
                workflow_run_id=task.workflow_run_id,
                task_id=task.task_id,
                request_digest=request_digest,
                purpose=(
                    "intensive_optional_detail"
                    if detail is not None
                    else "annotation_confusion_analysis"
                ),
            )
            learning_count = (
                await record_vocabulary_learning(
                    connection,
                    learner_id=identity.learner_id,
                    entry=dictionary_entry,
                    increment=True,
                )
                if dictionary_entry is not None
                else None
            )
            response = annotation_analysis_view(
                result,
                analysis_id=_id("annotation_analysis"),
                learning_count=learning_count,
                dictionary_ref=gateway_input.dictionary_provider_ref,
                sentence_text=span.text_quote if sentence_notes_requested else None,
            )
            if detail is not None and result.used_fallback:
                ledger = tables.model_invocation_ledger
                await connection.execute(ledger.delete().where(
                    ledger.c.invocation_key == tool_runtime.invocation_key,
                    ledger.c.status == "pending",
                ))
            else:
                await model_tool_runtime.complete(
                    context=tool_runtime,
                    response_payload=response.model_dump(mode="json"),
                    output_hash=result.output_hash,
                )
            if attempt is not None:
                await attempt.record(
                    connection, answer=response, failure_reason=result.rejection_code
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
        response = AnnotationAnalysisView.model_validate(_require_tool_success(tool_result))
        if sentence_notes_requested:
            await archive_intensive_reading(
                connection,
                learner_id=identity.learner_id,
                source_title=source_title,
                request=gateway_input,
                result=response,
            )
        return response


# ruff: noqa: RUF001
