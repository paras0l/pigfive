"""Shared background-use-case scheduling without FastAPI or storage dependencies."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

ProcessOne = Callable[[], Awaitable[bool]]
Maintain = Callable[[], Awaitable[int | None]]


@dataclass(frozen=True, slots=True)
class BackgroundHandler:
    """One bounded application use case that claims at most one durable job."""

    name: str
    process_one: ProcessOne
    priority: int = 100

    def __post_init__(self) -> None:
        if not self.name or self.priority < 0:
            raise ValueError("invalid_background_handler")


@dataclass(frozen=True, slots=True)
class MaintenanceTask:
    """A short idempotent operation run before job dispatch."""

    name: str
    run: Maintain

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("invalid_maintenance_task")


@dataclass(frozen=True, slots=True)
class SchedulerSnapshot:
    last_handler: str | None
    dispatch_counts: dict[str, int]
    maintenance_counts: dict[str, int]


class BackgroundScheduler:
    """Fair in-process dispatcher over storage-backed, independently idempotent jobs.

    Priority determines the initial scan order. After a successful claim the next
    scan starts after that handler, preventing a permanently busy queue from
    starving the other existing application workflows.
    """

    def __init__(
        self,
        handlers: Sequence[BackgroundHandler],
        *,
        maintenance: Sequence[MaintenanceTask] = (),
    ) -> None:
        if not handlers:
            raise ValueError("background_handlers_required")
        names = [item.name for item in handlers]
        maintenance_names = [item.name for item in maintenance]
        if len(names) != len(set(names)) or len(maintenance_names) != len(set(maintenance_names)):
            raise ValueError("duplicate_background_handler")
        self._handlers = tuple(sorted(handlers, key=lambda item: (item.priority, item.name)))
        self._maintenance = tuple(maintenance)
        self._cursor = 0
        self._last_handler: str | None = None
        self._dispatch_counts = {item.name: 0 for item in self._handlers}
        self._maintenance_counts = {item.name: 0 for item in self._maintenance}

    @property
    def handler_names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._handlers)

    async def maintain(self) -> int:
        affected = 0
        for task in self._maintenance:
            count = int(await task.run() or 0)
            affected += count
            self._maintenance_counts[task.name] += count
        return affected

    async def process_next(self) -> bool:
        handler_count = len(self._handlers)
        for offset in range(handler_count):
            index = (self._cursor + offset) % handler_count
            handler = self._handlers[index]
            if await handler.process_one():
                self._cursor = (index + 1) % handler_count
                self._last_handler = handler.name
                self._dispatch_counts[handler.name] += 1
                return True
        self._cursor = (self._cursor + 1) % handler_count
        return False

    def snapshot(self) -> SchedulerSnapshot:
        return SchedulerSnapshot(
            last_handler=self._last_handler,
            dispatch_counts=dict(self._dispatch_counts),
            maintenance_counts=dict(self._maintenance_counts),
        )
