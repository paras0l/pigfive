"""Progressive delivery for one submitted intensive reading attempt."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from uuid import uuid4

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.agent.contracts.teaching import CorrectionTone
from pigfive.agent.language.annotation_output_evidence import translation_comparison_text
from pigfive.agent.policies.budget import BudgetDecision, ModelBudget, evaluate_model_budget
from pigfive.agent.runtime.model import (
    AnnotationAnalysisGateway,
    AnnotationAnalysisRequest,
    AnnotationAnalysisResult,
    GatewayOutcome,
    IntensiveReadingModule,
)
from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    ModelBalanceError,
    ProviderBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)
from pigfive.agent.runtime.model_tool_runtime import SqlAlchemyModelToolRuntime
from pigfive.agent.tools import ToolContext, ToolResult, ToolStatus
from pigfive.agent.tools.tool_audit import SqlAlchemyToolAuditPort
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.identity.learner_usage import (
    INTENSIVE_MODULE_LEDGER,
    active_intensive_module_since,
    learner_usage_scope,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.annotation_analysis_usage import (
    ANNOTATION_TOOL,
    annotation_budget,
    lock_annotation_budget,
    record_annotation_invocation,
)
from pigfive.reading.annotation_analysis_view import annotation_analysis_view
from pigfive.reading.intensive_answer_events import IntensiveAnswerAttempt, intensive_failure_reason
from pigfive.reading.intensive_assets import archive_intensive_reading
from pigfive.reading.intensive_details import offer_intensive_details
from pigfive.reading.route_runtime import tool_executor
from pigfive.reading.route_support import _recall_agent_memory
from pigfive.reading.schemas import AnnotationAnalysisView, TranslationReviewView
from pigfive.reading.sentence_notes import SentenceNotesView, build_sentence_notes
from pigfive.settings import Settings

Module = Literal["components", "translation"]
MODULES: tuple[Module, ...] = ("translation", "components")
MODULE_EVENT = "binnagent.intensive.module"
STRUCTURE_ISSUES = frozenset({"structure", "scope", "logic"})
_MATCHING_TRANSLATION_SUMMARIES: dict[CorrectionTone, str] = {
    "gentle": "你的译文和参考译文一致。这句的意思已经表达清楚了。",
    "encouraging": "这句的意思表达得很清楚。你的译文和参考译文一致。",
    "guided": (
        "你的译文和参考译文一致。你是从原句里的哪些词看出这层意思的？"  # noqa: RUF001
    ),
    "direct": "译意准确。你的译文与参考译文一致。",
}
COMPONENT_MAP_INVALID = "component_map_invalid"
COMPONENT_REPAIR_CODES = "repair_component_map"
COMPONENT_MAP_REVISION_KEY = "_component_map_revision"
COMPONENT_MAP_REVISION = 2
MODULE_FAILURE_REASON = "_failure_reason"
SETTLED_FALLBACKS = frozenset(
    {
        GatewayOutcome.BUDGET_FALLBACK,
        GatewayOutcome.REMOTE_DISABLED_FALLBACK,
    }
)
logger = structlog.get_logger(__name__)


def _event(event_type: str, **fields: object) -> str:
    return f"data: {json.dumps({'type': event_type, **fields}, ensure_ascii=False)}\n\n"


def _error(
    reason: str,
    code: PublicErrorCode = PublicErrorCode.TEMPORARY_UNAVAILABLE,
    http_status: int = 503,
    **details: object,
) -> str:
    return _event(
        "RUN_ERROR",
        message="本句精读反馈未全部完成。",
        code=code.value,
        metadata={
            "httpStatus": http_status,
            "publicError": {"code": code.value, "reason": reason, **details},
        },
    )


def _balance_error(exc: ModelBalanceError) -> str:
    reason = intensive_failure_reason(exc)
    if isinstance(exc, LearnerBalanceInsufficientError):
        return _error(
            reason,
            PublicErrorCode.LEARNER_MODEL_BALANCE_INSUFFICIENT,
            402,
            can_switch_model=False,
            token_limit=exc.token_limit,
            used_tokens=exc.used_tokens,
        )
    if isinstance(exc, WorkflowTokenBudgetExceededError):
        return _error(
            reason,
            PublicErrorCode.BUDGET_LIMIT_REACHED,
            429,
            token_limit=exc.token_limit,
            used_tokens=exc.used_tokens,
            requested_tokens=exc.requested_tokens,
        )
    if isinstance(exc, ProviderBalanceInsufficientError):
        return _error(
            reason,
            PublicErrorCode.MODEL_PROVIDER_BALANCE_INSUFFICIENT,
            provider=exc.provider,
            can_switch_model=True,
        )
    return _error("intensive_module_unavailable")


@dataclass(frozen=True, slots=True)
class ModuleOutcome:
    module: IntensiveReadingModule
    analysis: AnnotationAnalysisView | None
    reason: str = ""
    public_error: str | None = None


@dataclass(frozen=True, slots=True)
class _ModuleRecovery:
    started_at: datetime
    requested: tuple[Module, ...]
    reused: dict[Module, AnnotationAnalysisView]


@dataclass(frozen=True, slots=True)
class IntensiveDelivery:
    answer_attempt: IntensiveAnswerAttempt
    context: ToolContext
    request_digest: str
    span_digest: str
    request: AnnotationAnalysisRequest
    gateway: AnnotationAnalysisGateway
    settings: Settings
    estimate_usd: Decimal
    tool_payload: dict[str, object]
    source_title: str | None

    @property
    def run_id(self) -> str:
        return f"annotation_analysis_{self.context.invocation_key}"

    def _stage_digest(self, module: IntensiveReadingModule, *, recovering: bool = False) -> str:
        key = f"{self.context.invocation_key}:{module}"
        if module == "translation":
            key += ":independent-reference-v1"
        elif recovering and module == "components":
            key += f":component-map-v{COMPONENT_MAP_REVISION}"
        return sha256(key.encode()).hexdigest()

    async def stream(self) -> AsyncIterator[str]:
        run = {"threadId": self.request.task_id, "runId": self.run_id}
        yield _event("RUN_STARTED", **run)
        pending: set[asyncio.Task[ModuleOutcome]] = set()
        recovery: _ModuleRecovery | None = None
        try:
            cached, recovery = await self._cached_or_recover()
            if cached is not None:
                yield _event(
                    "STATE_SNAPSHOT",
                    snapshot={
                        "result": cached.model_copy(update={"replayed": True}).model_dump(
                            mode="json"
                        )
                    },
                )
                yield _event("RUN_FINISHED", **run)
                return

            outcomes: dict[IntensiveReadingModule, ModuleOutcome] = {}
            requested = recovery.requested if recovery else MODULES
            if recovery is not None:
                for name, saved_analysis in recovery.reused.items():
                    reused = ModuleOutcome(name, saved_analysis)
                    outcomes[name] = reused
                    yield self._module_event(reused)
            modules: deque[IntensiveReadingModule] = deque(
                "reference" if module == "translation" else module for module in requested
            )
            reference_translation = None
            parallelism = self.settings.annotation_analysis_module_parallelism or (
                1 if self.settings.model_adapter == "ollama" else 2
            )
            while pending or modules:
                while modules and len(pending) < parallelism:
                    pending.add(
                        asyncio.create_task(
                            self._deliver_module(
                                modules.popleft(),
                                recovering=recovery is not None,
                                reference=reference_translation,
                            )
                        )
                    )
                finished, pending = await asyncio.wait(
                    pending, timeout=15, return_when=asyncio.FIRST_COMPLETED
                )
                if not finished:
                    yield ": keep-alive\n\n"
                for task in finished:
                    outcome = task.result()
                    if outcome.module == "reference":
                        reference = outcome.analysis
                        if reference is None:
                            outcome = replace(outcome, module="translation")
                        else:
                            reference_translation = reference.translation
                            if reference_translation:
                                yield self._module_event(outcome)
                            if (
                                reference.source == "model"
                                and reference_translation
                                and (
                                    translation_comparison_text(reference_translation)
                                    == translation_comparison_text(self.request.learner_translation)
                                )
                            ):
                                review = TranslationReviewView(
                                    summary=_MATCHING_TRANSLATION_SUMMARIES[
                                        self.request.correction_tone
                                    ],
                                    strengths=[],
                                    issues=[],
                                )
                                outcome = ModuleOutcome(
                                    "translation",
                                    reference.model_copy(update={"translation_review": review}),
                                )
                            elif reference.reason_code == "annotation_analysis_fallback":
                                outcome = replace(outcome, module="translation")
                            else:
                                modules.appendleft("translation")
                                continue
                    outcomes[outcome.module] = outcome
                    yield self._module_event(outcome)

            components = outcomes["components"].analysis
            translation = outcomes["translation"].analysis
            if components is None or translation is None:
                failed = [
                    outcomes[module] for module in MODULES if outcomes[module].analysis is None
                ]
                primary = next((item for item in failed if item.public_error), failed[0])
                await self.answer_attempt.record_failure(
                    primary.reason or "intensive_modules_incomplete"
                )
                yield primary.public_error or _error("intensive_modules_incomplete")
                return

            result = await self._finalize(
                components,
                translation,
                recovery=recovery,
                translation_failure=outcomes["translation"].reason or None,
            )
            if result is None:
                await self.answer_attempt.record_failure("expected_version_mismatch")
                yield _error("expected_version_mismatch", PublicErrorCode.SESSION_CONFLICT, 409)
                return
            yield _event(
                "CUSTOM",
                name=MODULE_EVENT,
                value={
                    "run_id": self.run_id,
                    "module": "teaching",
                    "status": "ready" if result.agent_plan else "omitted",
                    "result": result.model_dump(mode="json", include={"agent_plan"}),
                },
            )
            yield _event("STATE_SNAPSHOT", snapshot={"result": result.model_dump(mode="json")})
            yield _event("RUN_FINISHED", **run)
        except Exception as exc:
            logger.warning("intensive_delivery_failed", error_type=type(exc).__name__)
            await self.answer_attempt.record_failure(intensive_failure_reason(exc))
            yield _error("intensive_delivery_failed")
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.shield(asyncio.gather(*pending, return_exceptions=True))
            if recovery is not None:
                await asyncio.shield(self._restore_recovery(recovery))

    async def _cached_or_recover(
        self,
    ) -> tuple[AnnotationAnalysisView | None, _ModuleRecovery | None]:
        ledger = tables.model_invocation_ledger
        root_key = ledger.c.invocation_key == self.context.invocation_key
        async with get_engine().begin() as connection:
            await lock_annotation_budget(connection, self.request.workflow_run_id)
            row = (
                await connection.execute(
                    sa.select(
                        ledger.c.status, ledger.c.response_payload, ledger.c.updated_at
                    ).where(
                        root_key,
                        ledger.c.task_id == self.request.task_id,
                        ledger.c.workflow_run_id == self.request.workflow_run_id,
                    )
                )
            ).one_or_none()
            if row is None or row.response_payload is None:
                return None, None

            saved = AnnotationAnalysisView.model_validate(row.response_payload)
            await self._offer_details(connection, saved)
            requested: list[Module] = []
            if (
                COMPONENT_MAP_REVISION_KEY not in row.response_payload
                and saved.source == "model"
                and saved.component_map_status == "omitted"
                and saved.component_map_reason_codes
            ):
                requested.append("components")
            if (
                row.response_payload.get("translation_retry_available") is not False
                and saved.source == "model"
                and saved.translation_review
                and saved.translation_review.issues
                and saved.translation
                and self.request.learner_translation
                and translation_comparison_text(saved.translation)
                == translation_comparison_text(self.request.learner_translation)
            ):
                requested.append("translation")
                # Never replay a known contradiction, even if another client owns the repair.
                saved = saved.model_copy(
                    update={
                        "translation": None,
                        "translation_review": None,
                        "translation_retry_available": True,
                        "sentence_notes": (
                            saved.sentence_notes.model_copy(update={"reference_translation": None})
                            if saved.sentence_notes
                            else None
                        ),
                    }
                )
            if not requested:
                await archive_intensive_reading(
                    connection,
                    learner_id=self.context.learner_id,
                    source_title=self.source_title,
                    request=self.request,
                    result=saved,
                )
                return saved, None

            recovery_deadline = active_intensive_module_since(self.settings) - timedelta(
                seconds=self.settings.annotation_analysis_timeout_seconds + 10
            )
            if row.status == "pending" and row.updated_at >= recovery_deadline:
                return saved.model_copy(
                    update={"component_retry_available": "components" in requested}
                ), None
            if self.settings.enable_remote_model_calls:
                budget = await annotation_budget(
                    connection, self.request.workflow_run_id, self.settings, self.estimate_usd
                )
                if evaluate_model_budget(budget, self.estimate_usd) is not BudgetDecision.ALLOW:
                    return saved, None

            reused: dict[Module, AnnotationAnalysisView] = {}
            if "components" not in requested:
                reused["components"] = saved
            if "translation" not in requested:
                # The old stage retains syntax issues which may be absent from the merged snapshot.
                legacy_translation = sha256(
                    f"{self.context.invocation_key}:translation".encode()
                ).hexdigest()
                translation_payload = await connection.scalar(
                    sa.select(ledger.c.response_payload)
                    .where(
                        ledger.c.task_id == self.request.task_id,
                        ledger.c.workflow_run_id == self.request.workflow_run_id,
                        ledger.c.tool_name == INTENSIVE_MODULE_LEDGER,
                        ledger.c.request_hash.in_(
                            [self._stage_digest("translation"), legacy_translation]
                        ),
                        ledger.c.status == "completed",
                        ledger.c.response_payload.is_not(None),
                    )
                    .order_by(ledger.c.created_at.desc())
                    .limit(1)
                )
                reused["translation"] = (
                    AnnotationAnalysisView.model_validate(translation_payload)
                    if translation_payload
                    else saved
                )
            now = datetime.now(UTC)
            await connection.execute(
                ledger.update().where(root_key).values(status="pending", updated_at=now)
            )
            return None, _ModuleRecovery(now, tuple(requested), reused)

    async def _restore_recovery(self, recovery: _ModuleRecovery) -> None:
        """Keep the old readable result after a transient or disconnected upgrade."""
        ledger = tables.model_invocation_ledger
        async with get_engine().begin() as connection:
            await lock_annotation_budget(connection, self.request.workflow_run_id)
            await connection.execute(
                ledger.update()
                .where(
                    ledger.c.invocation_key == self.context.invocation_key,
                    ledger.c.status == "pending",
                    ledger.c.updated_at == recovery.started_at,
                )
                .values(status="completed", updated_at=datetime.now(UTC))
            )

    def _module_event(self, outcome: ModuleOutcome) -> str:
        value: dict[str, object] = {"run_id": self.run_id, "module": outcome.module}
        analysis = outcome.analysis
        if analysis is None:
            value.update(
                status="failed",
                reason_code="intensive_model_balance" if outcome.public_error else outcome.reason,
            )
        elif outcome.module == "reference":
            value.update(status="ready", result={"translation": analysis.translation})
        elif outcome.module == "components":
            value.update(
                status="ready" if analysis.component_map_status == "complete" else "omitted",
                result=analysis.model_dump(
                    mode="json",
                    include={
                        "sentence_components",
                        "grammar_structure",
                        "component_map_status",
                        "component_map_reason_codes",
                    },
                ),
            )
        else:
            partial_review = _translation_review(
                analysis.translation_review, include_structure=False
            )
            value.update(
                status="ready" if analysis.translation or partial_review else "omitted",
                result={
                    "translation": analysis.translation,
                    "translation_review": partial_review.model_dump(mode="json")
                    if partial_review
                    else None,
                },
            )
        return _event("CUSTOM", name=MODULE_EVENT, value=value)

    async def _deliver_module(
        self, module: IntensiveReadingModule, *, recovering: bool, reference: str | None
    ) -> ModuleOutcome:
        outcome = await self._run_module(module, recovering=recovering, reference=reference)
        if (
            module == "components"
            and outcome.analysis is None
            and outcome.reason == COMPONENT_MAP_INVALID
        ):
            return await self._run_module(module, recovering=recovering)
        return outcome

    async def _run_module(
        self, module: IntensiveReadingModule, *, recovering: bool, reference: str | None = None
    ) -> ModuleOutcome:
        attempt = _ModuleAttempt(self, module, recovering=recovering)

        async def generate(context: ToolContext) -> ToolResult[AnnotationAnalysisView]:
            memory = (
                await _recall_agent_memory(
                    context,
                    agent_name=ANNOTATION_TOOL,
                    query=f"{self.request.selected_text}\n{self.request.learner_question}",
                )
                if module == "components" and not self.request.defer_intensive_details
                else ()
            )
            assert attempt.budget is not None
            with learner_usage_scope(context.learner_id):
                result = await self.gateway.generate(
                    replace(
                        self.request,
                        intensive_module=module,
                        intensive_reference_translation=reference,
                        fallback_translation=reference
                        if module == "translation"
                        else self.request.fallback_translation,
                        intensive_component_repair_codes=attempt.repair_codes,
                        learner_memory=tuple((item.title, item.content) for item in memory),
                    ),
                    attempt.budget,
                )
            settled = (
                not result.used_fallback
                or result.outcome in SETTLED_FALLBACKS
                or bool(attempt.repair_codes and result.rejection_code == COMPONENT_MAP_INVALID)
                or attempt.repair_notes is not None
            )
            view = (
                annotation_analysis_view(
                    result,
                    analysis_id=self.run_id,
                    sentence_text=self.request.selected_text if module == "components" else None,
                )
                if settled
                else None
            )
            if view is not None and attempt.repair_notes is not None:
                view.sentence_notes = attempt.repair_notes
            attempt.provider_result = result
            return ToolResult(
                status=ToolStatus.SUCCEEDED if settled else ToolStatus.RETRYABLE_ERROR,
                data=view,
                reason_codes=[result.rejection_code or result.reason_code],
                used_fallback=result.used_fallback,
                estimated_cost_usd=result.estimated_cost_usd,
                actual_cost_usd=result.actual_cost_usd,
                retryable=not settled,
            )

        try:
            result = await tool_executor.execute(
                ANNOTATION_TOOL,
                attempt.context,
                generate,
                payload=self.tool_payload,
                policy_port=attempt,
                usage_port=attempt,
                audit_port=attempt,
            )
            if attempt.claimed:
                # A cached module represents validated output and a successful required audit.
                saving = asyncio.create_task(attempt.finish(attempt.provider_result, result.data))
                try:
                    await asyncio.shield(saving)
                except asyncio.CancelledError:
                    await saving
                    raise
            ready = attempt.cached or result.data
            reason = ""
            if ready is None:
                reason = attempt.admission_reason or next(
                    iter(result.reason_codes), "intensive_module_unavailable"
                )
            elif ready.analysis_status == "abstained":
                reason = (
                    attempt.cached_failure_reason
                    or (attempt.provider_result.rejection_code if attempt.provider_result else None)
                    or ready.reason_code
                )
            return ModuleOutcome(module, ready, reason)
        except ModelBalanceError as exc:
            return ModuleOutcome(module, None, intensive_failure_reason(exc), _balance_error(exc))
        except Exception as exc:
            logger.warning("intensive_module_failed", module=module, error_type=type(exc).__name__)
            return ModuleOutcome(module, None, "intensive_module_unavailable")
        finally:
            if attempt.claimed:
                await attempt.finish(attempt.provider_result, None)

    async def _finalize(
        self,
        components: AnnotationAnalysisView,
        translation: AnnotationAnalysisView,
        *,
        recovery: _ModuleRecovery | None,
        translation_failure: str | None,
    ) -> AnnotationAnalysisView | None:
        payload = components.model_dump(mode="json", exclude={"agent_plan"})
        model_feedback = translation if translation.source == "model" else components
        review = _translation_review(
            translation.translation_review,
            include_structure=components.component_map_status == "complete",
        )
        payload.update(
            analysis_status=model_feedback.analysis_status,
            source=model_feedback.source,
            provider_ref=model_feedback.provider_ref,
            boundary_note=model_feedback.boundary_note,
            reason_code=model_feedback.reason_code,
            translation=translation.translation,
            translation_review=review,
            translation_retry_available=False,
        )
        result = AnnotationAnalysisView.model_validate(payload)
        if result.sentence_notes is not None:
            result.sentence_notes.reference_translation = result.translation
        async with get_engine().begin() as connection:
            await lock_annotation_budget(connection, self.request.workflow_run_id)
            tasks = tables.learning_tasks
            version = await connection.scalar(
                sa.select(tasks.c.version)
                .where(tasks.c.task_id == self.request.task_id)
                .with_for_update()
            )
            if version != self.context.expected_task_version:
                return None
            await self._offer_details(connection, result)
            ledger = tables.model_invocation_ledger
            reservation = ledger.update().where(
                ledger.c.invocation_key == self.context.invocation_key,
                ledger.c.status == "pending",
            )
            if recovery is not None:
                reservation = reservation.where(ledger.c.updated_at == recovery.started_at)
            update = await connection.execute(
                reservation.values(
                    status="completed",
                    response_payload={
                        **result.model_dump(mode="json"),
                        COMPONENT_MAP_REVISION_KEY: COMPONENT_MAP_REVISION,
                    },
                    output_hash=sha256(result.model_dump_json().encode()).hexdigest(),
                    updated_at=datetime.now(UTC),
                )
            )
            if update.rowcount:
                if translation.analysis_status == "abstained":
                    translation_failure = translation_failure or translation.reason_code
                await self.answer_attempt.record(
                    connection, answer=result, failure_reason=translation_failure
                )
                await archive_intensive_reading(
                    connection,
                    learner_id=self.context.learner_id,
                    source_title=self.source_title,
                    request=self.request,
                    result=result,
                )
                return result
            cached = await connection.scalar(
                sa.select(ledger.c.response_payload).where(
                    ledger.c.invocation_key == self.context.invocation_key,
                    ledger.c.status == "completed",
                )
            )
            if cached is None:
                raise RuntimeError("intensive_result_reservation_missing")
            return AnnotationAnalysisView.model_validate(cached)

    async def _offer_details(
        self, connection: AsyncConnection, result: AnnotationAnalysisView
    ) -> None:
        version = self.context.expected_task_version
        assert version is not None
        await offer_intensive_details(
            connection,
            result,
            task_id=self.request.task_id,
            task_version=version,
            span_digest=self.span_digest,
            parent_invocation_key=self.context.invocation_key,
            deferred=self.request.defer_intensive_details,
        )


def _translation_review(
    review: TranslationReviewView | None, *, include_structure: bool
) -> TranslationReviewView | None:
    if review is None or include_structure:
        return review
    return review.model_copy(
        update={"issues": [issue for issue in review.issues if issue.kind not in STRUCTURE_ISSUES]}
    )


class _ModuleAttempt:
    """Keep a module claim and charge in short transactions around provider I/O."""

    def __init__(
        self, delivery: IntensiveDelivery, module: IntensiveReadingModule, *, recovering: bool
    ) -> None:
        self.delivery = delivery
        self.module = module
        self.stage_digest = delivery._stage_digest(module, recovering=recovering)
        self.context = delivery.context.model_copy(
            update={
                "invocation_key": sha256(f"{self.stage_digest}:{uuid4().hex}".encode()).hexdigest(),
                "deadline_at": datetime.now(UTC)
                + timedelta(seconds=delivery.settings.annotation_analysis_timeout_seconds + 10),
            }
        )
        self.budget: ModelBudget | None = None
        self.cached: AnnotationAnalysisView | None = None
        self.cached_failure_reason: str | None = None
        self.provider_result: AnnotationAnalysisResult | None = None
        self.repair_codes: tuple[str, ...] = ()
        self.repair_notes: SentenceNotesView | None = None
        self.admission_reason = ""
        self.claimed = False

    async def is_enabled(self, *, tool_name: str) -> bool:
        async with get_engine().connect() as connection:
            return await SqlAlchemyToolPolicyPort(connection).is_enabled(tool_name=tool_name)

    async def admit_call(
        self, *, context: ToolContext, tool_name: str, max_calls_per_run: int
    ) -> bool:
        delivery = self.delivery
        async with get_engine().begin() as connection:
            await lock_annotation_budget(connection, context.workflow_run_id)
            ledger = tables.model_invocation_ledger
            stage_rows = (
                await connection.execute(
                    sa.select(ledger.c.status, ledger.c.response_payload, ledger.c.updated_at)
                    .where(
                        ledger.c.task_id == delivery.request.task_id,
                        ledger.c.tool_name == INTENSIVE_MODULE_LEDGER,
                        ledger.c.request_hash == self.stage_digest,
                    )
                    .order_by(ledger.c.created_at.desc())
                )
            ).all()
            for row in stage_rows:
                if row.status == "completed" and row.response_payload is not None:
                    repair = row.response_payload.get(COMPONENT_REPAIR_CODES)
                    if repair is None:
                        self.cached = AnnotationAnalysisView.model_validate(row.response_payload)
                        self.cached_failure_reason = row.response_payload.get(MODULE_FAILURE_REASON)
                        return False
                    if not self.repair_codes:
                        self.repair_codes = tuple(repair)
                        notes = row.response_payload.get("sentence_notes")
                        if notes is not None:
                            self.repair_notes = SentenceNotesView.model_validate(notes)
                if row.status == "pending" and row.updated_at >= active_intensive_module_since(
                    delivery.settings
                ):
                    self.admission_reason = "intensive_module_in_progress"
                    return False
            if not await SqlAlchemyModelToolRuntime(connection).admit_call(
                context=delivery.context,
                tool_name=tool_name,
                max_calls_per_run=max_calls_per_run,
            ):
                return False
            self.budget = await annotation_budget(
                connection,
                context.workflow_run_id,
                delivery.settings,
                delivery.estimate_usd,
            )
            if (
                delivery.settings.enable_remote_model_calls
                and evaluate_model_budget(self.budget, delivery.estimate_usd)
                is BudgetDecision.USE_DETERMINISTIC_FALLBACK
            ):
                committed = await annotation_budget(
                    connection,
                    context.workflow_run_id,
                    delivery.settings,
                    delivery.estimate_usd,
                    include_pending=False,
                )
                if evaluate_model_budget(committed, delivery.estimate_usd) is BudgetDecision.ALLOW:
                    self.admission_reason = "intensive_module_budget_reserved"
                    return False
            now = datetime.now(UTC)
            for key, name, request_hash in (
                (delivery.context.invocation_key, tool_name, delivery.request_digest),
                (context.invocation_key, INTENSIVE_MODULE_LEDGER, self.stage_digest),
            ):
                await connection.execute(
                    pg_insert(ledger)
                    .values(
                        invocation_key=key,
                        tool_name=name,
                        workflow_run_id=context.workflow_run_id,
                        task_id=context.task_id,
                        request_hash=request_hash,
                        status="pending",
                        created_at=now,
                        updated_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=[ledger.c.invocation_key])
                )
            self.claimed = True
        return True

    async def finish(
        self, result: AnnotationAnalysisResult | None, view: AnnotationAnalysisView | None
    ) -> None:
        payload = view.model_dump(mode="json") if view else None
        if payload is not None and result is not None and result.rejection_code:
            payload[MODULE_FAILURE_REASON] = result.rejection_code
        if view is None and result is not None and result.rejection_code == COMPONENT_MAP_INVALID:
            payload = {COMPONENT_REPAIR_CODES: list(result.component_map_reason_codes)}
            notes = build_sentence_notes(self.delivery.request.selected_text, result)
            if notes is not None:
                payload["sentence_notes"] = notes.model_dump(mode="json")
        async with get_engine().begin() as connection:
            await lock_annotation_budget(connection, self.context.workflow_run_id)
            ledger = tables.model_invocation_ledger
            update = await connection.execute(
                ledger.update()
                .where(
                    ledger.c.invocation_key == self.context.invocation_key,
                    ledger.c.status == "pending",
                )
                .values(
                    status="completed",
                    response_payload=payload if payload is not None else sa.null(),
                    output_hash=result.output_hash if result else None,
                    updated_at=datetime.now(UTC),
                )
            )
            if update.rowcount and result is not None:
                await record_annotation_invocation(
                    connection,
                    result,
                    invocation_key=self.context.invocation_key,
                    workflow_run_id=self.context.workflow_run_id,
                    task_id=self.delivery.request.task_id,
                    request_digest=self.stage_digest,
                    purpose=f"intensive_reading_{self.module}",
                )
        self.claimed = False

    async def record_tool_result(
        self,
        *,
        context: ToolContext,
        tool_name: str,
        status: str,
        reason_codes: tuple[str, ...],
        version_before: int | None,
        version_after: int | None,
    ) -> str:
        async with get_engine().begin() as connection:
            return await SqlAlchemyToolAuditPort(connection).record_tool_result(
                context=context,
                tool_name=tool_name,
                status=status,
                reason_codes=reason_codes,
                version_before=version_before,
                version_after=version_after,
            )
