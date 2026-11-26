from __future__ import annotations

import pytest
from pigfive.entrypoints.background import BackgroundHandler, BackgroundScheduler, MaintenanceTask


def _handler(name: str, results: list[bool], calls: list[str]) -> BackgroundHandler:
    async def process() -> bool:
        calls.append(name)
        return results.pop(0) if results else False

    return BackgroundHandler(name=name, process_one=process)


@pytest.mark.asyncio
async def test_scheduler_rotates_after_success_instead_of_starving_later_handlers() -> None:
    calls: list[str] = []
    scheduler = BackgroundScheduler(
        [
            _handler("always_busy", [True, True], calls),
            _handler("also_busy", [True], calls),
        ]
    )

    assert await scheduler.process_next() is True
    assert await scheduler.process_next() is True

    assert calls == ["also_busy", "always_busy"]
    assert scheduler.snapshot().dispatch_counts == {"also_busy": 1, "always_busy": 1}


@pytest.mark.asyncio
async def test_scheduler_scans_past_empty_handler_and_runs_maintenance() -> None:
    calls: list[str] = []
    maintenance_calls: list[str] = []

    async def maintain() -> int:
        maintenance_calls.append("reclaim")
        return 2

    scheduler = BackgroundScheduler(
        [
            _handler("a_empty", [False], calls),
            _handler("b_ready", [True], calls),
        ],
        maintenance=[MaintenanceTask("reclaim", maintain)],
    )

    assert await scheduler.maintain() == 2
    assert await scheduler.process_next() is True
    assert calls == ["a_empty", "b_ready"]
    assert maintenance_calls == ["reclaim"]
    assert scheduler.snapshot().maintenance_counts == {"reclaim": 2}


def test_scheduler_rejects_duplicate_names() -> None:
    async def idle() -> bool:
        return False

    def factory() -> BackgroundScheduler:
        return BackgroundScheduler(
            [BackgroundHandler("same", idle), BackgroundHandler("same", idle)]
        )

    with pytest.raises(ValueError, match="duplicate_background_handler"):
        factory()
