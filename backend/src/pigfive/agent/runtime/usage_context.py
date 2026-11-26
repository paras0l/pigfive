"""Framework-neutral correlation context for one model-billed operation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelUsageContext:
    workflow_run_id: str
    invocation_key: str | None = None


_model_usage_context: ContextVar[ModelUsageContext | None] = ContextVar(
    "binnagent_model_usage_context",
    default=None,
)


def current_model_usage_context() -> ModelUsageContext | None:
    return _model_usage_context.get()


@contextmanager
def model_usage_scope(
    workflow_run_id: str,
    *,
    invocation_key: str | None = None,
) -> Iterator[None]:
    context = ModelUsageContext(
        workflow_run_id=workflow_run_id,
        invocation_key=invocation_key,
    )
    token = _model_usage_context.set(context)
    try:
        yield
    finally:
        _model_usage_context.reset(token)


__all__ = ["ModelUsageContext", "current_model_usage_context", "model_usage_scope"]
