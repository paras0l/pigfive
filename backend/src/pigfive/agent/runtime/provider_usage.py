"""Numeric usage and timing reported by a model provider."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic_ns

import httpx2


def _nonnegative_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**63:
        return value
    return None


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    prompt_eval_duration_ns: int | None = None
    eval_duration_ns: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    model: str | None = None


def read_provider_usage(payload: object) -> ProviderUsage:
    if not isinstance(payload, dict):
        return ProviderUsage()
    model = payload.get("model")
    model = model[:160] if isinstance(model, str) and model else None
    usage = payload.get("usage")
    if isinstance(usage, dict):
        input_details = usage.get("prompt_tokens_details")
        output_details = usage.get("completion_tokens_details")
        return ProviderUsage(
            input_tokens=_nonnegative_int(usage.get("prompt_tokens", usage.get("input_tokens"))),
            output_tokens=_nonnegative_int(
                usage.get("completion_tokens", usage.get("output_tokens"))
            ),
            cached_input_tokens=_nonnegative_int(
                usage.get("prompt_cache_hit_tokens")
                if not isinstance(input_details, dict)
                else input_details.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
            ),
            reasoning_tokens=_nonnegative_int(
                output_details.get("reasoning_tokens") if isinstance(output_details, dict) else None
            ),
            model=model,
        )
    return ProviderUsage(
        input_tokens=_nonnegative_int(payload.get("prompt_eval_count")),
        output_tokens=_nonnegative_int(payload.get("eval_count")),
        prompt_eval_duration_ns=_nonnegative_int(payload.get("prompt_eval_duration")),
        eval_duration_ns=_nonnegative_int(payload.get("eval_duration")),
        cached_input_tokens=_nonnegative_int(payload.get("prompt_eval_cached_count")),
        model=model,
    )


@dataclass(slots=True)
class ProviderAttempt:
    provider: str
    requested_model: str
    operation: str
    attempt_number: int = 1
    usage: ProviderUsage = field(default_factory=ProviderUsage)
    wall_ms: int = 0
    outcome: str = "cancelled"

    def read_response(self, payload: object) -> None:
        self.usage = read_provider_usage(payload)


_review_attempts: ContextVar[list[ProviderAttempt] | None] = ContextVar(
    "review_provider_attempts", default=None
)


@contextmanager
def capture_review_attempts() -> Iterator[list[ProviderAttempt]]:
    attempts: list[ProviderAttempt] = []
    token = _review_attempts.set(attempts)
    try:
        yield attempts
    finally:
        _review_attempts.reset(token)


@contextmanager
def measure_provider_attempt(attempt: ProviderAttempt) -> Iterator[None]:
    started = monotonic_ns()
    try:
        yield
    except httpx2.HTTPStatusError:
        attempt.outcome = "http_error"
        raise
    except httpx2.TransportError:
        attempt.outcome = "transport_error"
        raise
    except Exception:
        attempt.outcome = "invalid_response"
        raise
    else:
        attempt.outcome = "response"
    finally:
        attempt.wall_ms = (monotonic_ns() - started) // 1_000_000
        review_attempts = _review_attempts.get()
        if review_attempts is not None:
            review_attempts.append(attempt)
