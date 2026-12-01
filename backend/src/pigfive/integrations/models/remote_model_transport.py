# ruff: noqa: RUF001
"""Shared remote model transport, structured payload policy, and safe diagnostics."""

import asyncio
import json
import logging
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Any, Literal

import httpx2
from pydantic import BaseModel, Field

from pigfive.agent import ModelAdapterResponse
from pigfive.agent.agents.structured_output import load_model_json, ollama_grammar_schema
from pigfive.agent.runtime.model_errors import (
    ModelProviderRequestError,
    provider_balance_error_from,
)
from pigfive.agent.runtime.observability import observe
from pigfive.agent.runtime.provider_admission import (
    NoopProviderAdmission,
    ProviderAdmissionPort,
    ProviderAdmissionRejected,
    ProviderAdmissionUnavailable,
)
from pigfive.agent.runtime.provider_usage import ProviderAttempt, measure_provider_attempt
from pigfive.agent.runtime.usage_context import (
    check_model_input,
    current_model_usage_context,
    model_usage_scope,
)
from pigfive.agent.skills.prompts import DEFAULT_PROMPT_REGISTRY, PromptRuntimePort, RenderedPrompt
from pigfive.agent.skills.runtime import current_learning_skill
from pigfive.agent.tools.contracts import ModelTool, ToolStatus
from pigfive.identity.learner_usage import (
    ensure_model_usage_available,
    provider_token_usage,
    record_model_usage,
)
from pigfive.integrations.models.provider_attempts import record_provider_attempt

ProviderName = Literal["ollama", "deepseek", "longcat"]
ThinkingMode = Literal["enabled", "disabled"]

logger = logging.getLogger(__name__)

_MAX_TOOL_CALLS_PER_TURN = 2


class _FunctionCall(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    arguments: str = Field(max_length=4096)


class _ToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    type: Literal["function"]
    function: _FunctionCall


@dataclass(frozen=True, slots=True)
class _Completion:
    content: str
    tool_calls: tuple[_ToolCall, ...] = ()


async def _execute_function(call: _FunctionCall, tools: Mapping[str, ModelTool]) -> object:
    tool = tools.get(call.name)
    if tool is None:
        return {"error": "tool_not_allowed"}
    try:
        arguments = json.loads(call.arguments)
    except (ValueError, RecursionError):
        return {"error": "tool_input_invalid"}
    if not isinstance(arguments, dict):
        return {"error": "tool_input_invalid"}
    result = await tool.invoke(arguments)
    if result.status is ToolStatus.SUCCEEDED:
        return result.data
    return {"error": result.reason_codes[0]}


class RemoteModelAdapterBase:
    """Provider-neutral transport used by all remote model application adapters."""

    is_remote = True

    def __init__(
        self,
        *,
        provider: ProviderName,
        base_url: str,
        model: str,
        api_key: str | None,
        estimated_cost_usd: Decimal,
        max_tokens: int,
        timeout_seconds: float,
        transport: httpx2.AsyncBaseTransport | None = None,
        prompt_resolver: PromptRuntimePort | None = None,
        provider_admission: ProviderAdmissionPort | None = None,
        ollama_context_tokens: int | None = None,
        model_operation_overrides: Mapping[str, str] | None = None,
    ) -> None:
        self.name: str = provider
        self.estimated_cost_usd = estimated_cost_usd
        self._provider = provider
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._max_tokens = max_tokens
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._prompt_resolver = prompt_resolver
        self._provider_admission = provider_admission or NoopProviderAdmission()
        self._ollama_context_tokens = ollama_context_tokens
        self._model_operation_overrides = model_operation_overrides or {}

    async def _resolve_prompt(self, prompt_id: str, variables: dict[str, Any]) -> RenderedPrompt:
        if self._prompt_resolver is not None:
            return await self._prompt_resolver.resolve(prompt_id, variables)
        return DEFAULT_PROMPT_REGISTRY.render(prompt_id, variables)

    async def _generate_payload(
        self,
        payload: dict[str, Any],
        *,
        trace_name: str | None = None,
        trace_metadata: dict[str, Any] | None = None,
        attempts: int = 2,
        reserve_module_tokens: bool = False,
        model_route: str | None = None,
        record_trace_content: bool = True,
        tools: tuple[ModelTool, ...] = (),
    ) -> ModelAdapterResponse:
        operation = str(
            (trace_metadata or {}).get("operation") or trace_name or "model_provider_request"
        )
        model = self._model_operation_overrides.get(operation, self._model)
        if model_route is not None:
            model = self._model_operation_overrides.get(model_route, model)
        payload = {**payload, "model": model}
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
            payload["tool_choice"] = "auto"
        completion, attempt = await self._request_completion(
            payload,
            model=model,
            operation=operation,
            trace_name=trace_name,
            trace_metadata=trace_metadata,
            attempts=attempts,
            reserve_module_tokens=reserve_module_tokens,
            record_trace_content=record_trace_content,
            allow_tool_calls=bool(tools),
        )
        cost = self.estimated_cost_usd
        if completion.tool_calls:
            registered = {tool.name: tool for tool in tools}
            messages = [
                *payload["messages"],
                {
                    "role": "assistant",
                    "content": completion.content or None,
                    "tool_calls": [call.model_dump() for call in completion.tool_calls],
                },
            ]
            for call in completion.tool_calls:
                result = await _execute_function(call.function, registered)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
            usage = current_model_usage_context()
            # Learner usage is deduplicated by invocation key. Bill the continuation separately.
            scope = (
                model_usage_scope(
                    usage.workflow_run_id,
                    invocation_key=sha256(
                        f"{usage.invocation_key}:tool_results".encode()
                    ).hexdigest(),
                )
                if usage is not None and usage.invocation_key is not None
                else nullcontext()
            )
            with scope:
                completion, attempt = await self._request_completion(
                    {**payload, "messages": messages, "tool_choice": "none"},
                    model=model,
                    operation=operation,
                    trace_name=trace_name,
                    trace_metadata={**(trace_metadata or {}), "tool_round": 2},
                    attempts=attempts,
                    reserve_module_tokens=reserve_module_tokens,
                    record_trace_content=record_trace_content,
                    allow_tool_calls=False,
                )
            cost += self.estimated_cost_usd
        try:
            parsed = load_model_json(completion.content)
        except (TypeError, ValueError) as exc:
            raise self._provider_error(
                "model_output_json_invalid", attempts=attempt, model=model
            ) from exc
        return ModelAdapterResponse(payload=parsed, actual_cost_usd=cost)

    async def _request_completion(
        self,
        payload: dict[str, Any],
        *,
        model: str,
        operation: str,
        trace_name: str | None,
        trace_metadata: dict[str, Any] | None,
        attempts: int,
        reserve_module_tokens: bool,
        record_trace_content: bool,
        allow_tool_calls: bool,
    ) -> tuple[_Completion, int]:
        active_skill = current_learning_skill()
        skill_metadata = (
            {
                "learning_skill_id": active_skill.skill_id,
                "learning_skill_version": active_skill.version,
                **(
                    {
                        "learning_skill_family_id": active_skill.family_id,
                        "learning_skill_variant_id": active_skill.variant_id,
                    }
                    if active_skill.family_id is not None and active_skill.variant_id is not None
                    else {}
                ),
            }
            if active_skill is not None
            else {}
        )
        requested_output_tokens = payload.get("max_tokens")
        if not isinstance(requested_output_tokens, int):
            options = payload.get("options")
            requested_output_tokens = options.get("num_predict") if isinstance(options, dict) else 0
        request_input = payload.get("messages", payload)
        if "tools" in payload:
            request_input = {"messages": request_input, "tools": payload["tools"]}
        await ensure_model_usage_available(
            request_payload=request_input,
            max_output_tokens=(
                requested_output_tokens if isinstance(requested_output_tokens, int) else 0
            ),
            reserve_module_tokens=reserve_module_tokens,
        )
        if self._provider != "ollama" and not self._api_key:
            raise RuntimeError(f"{self._provider}_api_key_not_configured")
        try:
            await asyncio.to_thread(
                self._provider_admission.admit,
                provider=self._provider,
                model=model,
            )
        except ProviderAdmissionRejected as exc:
            raise self._provider_error(exc.reason_code, attempts=0, model=model) from exc
        except ProviderAdmissionUnavailable as exc:
            raise self._provider_error(
                "provider_admission_unavailable", attempts=0, model=model
            ) from exc
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        for attempt in range(attempts):
            try:
                with observe(
                    trace_name or "model.provider.request",
                    as_type="generation",
                    input=payload.get("messages") if record_trace_content else None,
                    metadata={
                        "project_key": "pigfive",
                        "provider": self._provider,
                        "provider_attempt": attempt + 1,
                        "provider_attempt_limit": attempts,
                        **skill_metadata,
                        **(trace_metadata or {}),
                    },
                    model=model,
                    model_parameters={
                        "temperature": payload.get("temperature"),
                        "max_tokens": payload.get("max_tokens"),
                        "thinking": payload.get("thinking"),
                        "reasoning_effort": payload.get("reasoning_effort"),
                    },
                ) as observation:
                    async with httpx2.AsyncClient(
                        base_url=self._base_url,
                        timeout=self._timeout_seconds,
                        headers=headers,
                        transport=self._transport,
                    ) as client:
                        await check_model_input()
                        measurement = ProviderAttempt(
                            self._provider, model, operation, attempt_number=attempt + 1
                        )
                        try:
                            with measure_provider_attempt(measurement):
                                response = await client.post(self._path(), json=payload)
                                response.raise_for_status()
                                try:
                                    response_payload = response.json()
                                except ValueError as exc:
                                    raise self._provider_error(
                                        "model_response_json_invalid",
                                        attempts=attempt + 1,
                                        model=model,
                                    ) from exc
                                measurement.read_response(response_payload)
                                completion = self._completion(
                                    response_payload,
                                    attempts=attempt + 1,
                                    model=model,
                                    allow_tool_calls=allow_tool_calls,
                                )
                        finally:
                            await record_provider_attempt(measurement)
                    content = completion.content
                    if completion.tool_calls:
                        content += json.dumps([call.model_dump() for call in completion.tool_calls])
                    input_tokens, output_tokens, counting_method = provider_token_usage(
                        measurement.usage,
                        request_payload=request_input,
                        output=content,
                    )
                    await record_model_usage(
                        provider=self._provider,
                        model=measurement.usage.model or model,
                        operation=operation,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        cost_usd=self.estimated_cost_usd,
                        counting_method=counting_method,
                        requested_model=model,
                    )
                    if observation is not None:
                        observation.update(
                            output=content if record_trace_content else None,
                            metadata={
                                "project_key": "pigfive",
                                "provider": self._provider,
                                "provider_attempt": attempt + 1,
                                "provider_attempt_limit": attempts,
                                **skill_metadata,
                                **(trace_metadata or {}),
                                "input_tokens": input_tokens,
                                "output_tokens": output_tokens,
                                "token_counting_method": counting_method,
                            },
                        )
                return completion, attempt + 1
            except ModelProviderRequestError:
                raise
            except (httpx2.TransportError, httpx2.HTTPStatusError) as exc:
                balance_error = provider_balance_error_from(exc, provider=self._provider)
                if balance_error is not None:
                    raise balance_error from exc
                request_error = self._request_error(exc, attempts=attempt + 1, model=model)
                try:
                    await asyncio.to_thread(
                        self._provider_admission.record_failure,
                        provider=self._provider,
                        model=model,
                        reason_code=request_error.reason_code,
                    )
                except ProviderAdmissionUnavailable as admission_error:
                    raise self._provider_error(
                        "provider_admission_unavailable", attempts=attempt + 1, model=model
                    ) from admission_error
                if attempt + 1 < attempts and _retryable_provider_error(exc):
                    await asyncio.sleep(0.25)
                    continue
                raise request_error from exc
        raise ValueError("provider_attempts_must_be_positive")

    def _path(self) -> str:
        if self._provider == "ollama":
            return "/api/chat"
        if self._provider == "longcat":
            return "/v1/chat/completions"
        return "/chat/completions"

    def _completion(
        self, payload: object, *, attempts: int, model: str, allow_tool_calls: bool
    ) -> _Completion:
        if not isinstance(payload, dict):
            raise self._provider_error(
                "model_response_must_be_an_object", attempts=attempts, model=model
            )
        if self._provider == "ollama":
            message = payload.get("message")
            finish_reason = None
        else:
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices:
                raise self._provider_error(
                    "model_response_choices_missing", attempts=attempts, model=model
                )
            first = choices[0]
            message = first.get("message") if isinstance(first, dict) else None
            finish_reason = first.get("finish_reason") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        raw_calls = message.get("tool_calls") if isinstance(message, dict) else None
        if raw_calls or finish_reason == "tool_calls":
            if not allow_tool_calls:
                raise self._provider_error(
                    "model_tool_calls_unexpected", attempts=attempts, model=model
                )
            if (
                not isinstance(raw_calls, list)
                or not 1 <= len(raw_calls) <= _MAX_TOOL_CALLS_PER_TURN
            ):
                raise self._provider_error(
                    "model_tool_calls_invalid", attempts=attempts, model=model
                )
            try:
                calls = tuple(_ToolCall.model_validate(call) for call in raw_calls)
                if len({call.id for call in calls}) != len(calls):
                    raise ValueError("model_tool_call_ids_not_unique")
            except ValueError as exc:
                raise self._provider_error(
                    "model_tool_calls_invalid", attempts=attempts, model=model
                ) from exc
            return _Completion(content if isinstance(content, str) else "", calls)
        if not isinstance(content, str) or not content.strip():
            raise self._provider_error(
                "model_response_content_missing",
                attempts=attempts,
                model=model,
                finish_reason=(str(finish_reason)[:40] if finish_reason is not None else None),
            )
        return _Completion(content=content)

    def _structured_payload(
        self,
        *,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        temperature: float,
        max_tokens: int,
        thinking_mode: ThinkingMode,
        include_learning_skill: bool = True,
    ) -> dict[str, Any]:
        bounded_max_tokens = min(self._max_tokens, max_tokens)
        active_skill = current_learning_skill() if include_learning_skill else None
        if active_skill is not None:
            messages = [
                messages[0],
                {"role": "system", "content": active_skill.prompt_block()},
                *messages[1:],
            ]
        if self._provider == "ollama":
            return {
                "model": self._model,
                "messages": messages,
                "stream": False,
                "format": ollama_grammar_schema(schema),
                "think": thinking_mode == "enabled",
                "options": {
                    "temperature": temperature,
                    "num_predict": bounded_max_tokens,
                    **(
                        {"num_ctx": self._ollama_context_tokens}
                        if self._ollama_context_tokens is not None
                        else {}
                    ),
                },
            }
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
            "max_tokens": bounded_max_tokens,
            "thinking": {"type": thinking_mode},
        }
        if self._provider != "longcat":
            if not any("json" in message["content"].casefold() for message in messages):
                payload["messages"] = [
                    *messages,
                    {
                        "role": "user",
                        "content": "只输出符合上述 Schema 的 JSON 对象，不要 Markdown。",
                    },
                ]
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _request_error(
        self,
        error: httpx2.TransportError | httpx2.HTTPStatusError,
        *,
        attempts: int,
        model: str,
    ) -> ModelProviderRequestError:
        if isinstance(error, httpx2.TransportError):
            return self._provider_error("provider_transport_error", attempts=attempts, model=model)
        status = error.response.status_code
        if status == 429:
            reason_code = "provider_rate_limited"
        elif status >= 500:
            reason_code = "provider_server_error"
        else:
            reason_code = "provider_request_rejected"
        return self._provider_error(reason_code, attempts=attempts, http_status=status, model=model)

    def _provider_error(
        self,
        reason_code: str,
        *,
        attempts: int,
        http_status: int | None = None,
        finish_reason: str | None = None,
        model: str | None = None,
    ) -> ModelProviderRequestError:
        logger.warning(
            "model provider request rejected: provider=%s model=%s reason=%s "
            "http_status=%s attempts=%s finish_reason=%s",
            self._provider,
            model or self._model,
            reason_code,
            http_status,
            attempts,
            finish_reason,
        )
        return ModelProviderRequestError(
            provider=self._provider,
            reason_code=reason_code,
            http_status=http_status,
            attempts=attempts,
            finish_reason=finish_reason,
        )


def _retryable_provider_error(
    error: httpx2.TransportError | httpx2.HTTPStatusError,
) -> bool:
    if isinstance(error, httpx2.TransportError):
        return True
    return error.response.status_code == 429 or error.response.status_code >= 500


__all__ = ["ProviderName", "RemoteModelAdapterBase", "ThinkingMode"]
