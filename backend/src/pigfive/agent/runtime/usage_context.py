"""Framework-neutral correlation context for one model-billed operation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ModelUsageContext:
    workflow_run_id: str
    invocation_key: str | None = None
    workflow_budget_started_at: datetime | None = None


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
    workflow_budget_started_at: datetime | None = None,
) -> Iterator[None]:
    parent = current_model_usage_context()
    if workflow_budget_started_at is None and parent and parent.workflow_run_id == workflow_run_id:
        workflow_budget_started_at = parent.workflow_budget_started_at
    context = ModelUsageContext(
        workflow_run_id=workflow_run_id,
        invocation_key=invocation_key,
        workflow_budget_started_at=workflow_budget_started_at,
    )
    token = _model_usage_context.set(context)
    try:
        yield
    finally:
        _model_usage_context.reset(token)


_input_guard: ContextVar[tuple[asyncio.AbstractEventLoop, Callable[[], Awaitable[None]]] | None] = (
    ContextVar("model_input_guard", default=None)
)


@contextmanager
def model_input_guard(check: Callable[[], Awaitable[None]]) -> Iterator[None]:
    token = _input_guard.set((asyncio.get_running_loop(), check))
    try:
        yield
    finally:
        _input_guard.reset(token)


async def check_model_input() -> None:
    guard = _input_guard.get()
    if guard is not None:
        await guard[1]()


def check_model_input_in_worker_thread() -> None:
    # The synchronous reviewer runs in asyncio.to_thread. Use the owning DB event loop.
    guard = _input_guard.get()
    if guard is not None:
        loop, _ = guard
        asyncio.run_coroutine_threadsafe(check_model_input(), loop).result()


__all__ = ["ModelUsageContext", "current_model_usage_context", "model_usage_scope"]
