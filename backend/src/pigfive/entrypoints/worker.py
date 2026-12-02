import asyncio
import logging
import os
import signal
import socket
from contextlib import suppress

from pigfive.agent.runtime.observability import shutdown_observability
from pigfive.entrypoints.background import BackgroundHandler, BackgroundScheduler, MaintenanceTask
from pigfive.entrypoints.runtime import configure_observability
from pigfive.integrations.models.provider_admission import shutdown_provider_admission
from pigfive.integrations.models.runtime_settings import model_settings_scope
from pigfive.integrations.obsidian.asset_exporter import (
    process_next_asset_export,
    requeue_interrupted_asset_exports,
)
from pigfive.integrations.obsidian.knowledge_organization_service import (
    process_next_knowledge_organization,
)
from pigfive.integrations.obsidian.study_publication import process_next_study_publication
from pigfive.integrations.obsidian.study_topics import process_next_study_topic
from pigfive.learner_assessment.storage import (
    process_next_knowledge_event,
    publish_due_knowledge_reviews,
)
from pigfive.materials.personalized_queue import (
    enqueue_due_personalized_material,
    process_next_personalized_material,
    requeue_interrupted_personalized_materials,
)
from pigfive.materials.published_material_checkpoint import (
    process_next_published_material_checkpoint,
)
from pigfive.persistence.database import dispose_engine
from pigfive.progress.learner_level_service import (
    prepare_level_assessment_runtime,
    process_next_level_assessment,
    reclaim_interrupted_level_assessments,
    resolve_level_assessment_runtime,
)
from pigfive.settings import get_settings

logger = logging.getLogger(__name__)
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"


async def _dispatch_once(scheduler: BackgroundScheduler) -> bool:
    async with model_settings_scope():
        await scheduler.maintain()
        return await scheduler.process_next()


async def _dispatch(scheduler: BackgroundScheduler, stop: asyncio.Event, poll: float) -> None:
    while not stop.is_set():
        if not await _dispatch_once(scheduler):
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=poll)


async def run_worker(*, stop_event: asyncio.Event | None = None, once: bool = False) -> None:
    configure_observability()
    settings = get_settings()
    runtime = resolve_level_assessment_runtime(settings)
    stop = stop_event or asyncio.Event()
    runtime_kinds = tuple(dict.fromkeys((runtime.runtime_kind, "explicit_state_machine")))

    async def process_assessment() -> bool:
        return await process_next_level_assessment(worker_id=WORKER_ID, runtime_kinds=runtime_kinds)

    learner_scheduler = BackgroundScheduler(
        (
            BackgroundHandler("level_assessment", process_assessment, 10),
            BackgroundHandler("knowledge_assessment", process_next_knowledge_event, 20),
            BackgroundHandler("obsidian_knowledge", process_next_knowledge_organization, 30),
            BackgroundHandler("asset_delivery", process_next_asset_export, 40),
        ),
        maintenance=(
            MaintenanceTask("assessment_recovery", reclaim_interrupted_level_assessments),
            MaintenanceTask("knowledge_review_due", publish_due_knowledge_reviews),
        ),
    )
    material_scheduler = BackgroundScheduler(
        (BackgroundHandler("personalized_material", process_next_personalized_material),),
        maintenance=(
            MaintenanceTask("material_recovery", requeue_interrupted_personalized_materials),
            MaintenanceTask("due_material", enqueue_due_personalized_material),
        ),
    )
    try:
        await prepare_level_assessment_runtime(runtime)
        await requeue_interrupted_asset_exports()
        logger.info("pigfive worker ready")
        schedulers = (
            learner_scheduler,
            BackgroundScheduler(
                (
                    BackgroundHandler(
                        "material_publish_checkpoint", process_next_published_material_checkpoint
                    ),
                )
            ),
            material_scheduler,
            BackgroundScheduler(
                (BackgroundHandler("note_publication", process_next_study_publication),)
            ),
            BackgroundScheduler((BackgroundHandler("note_topic", process_next_study_topic),)),
        )
        if once:
            for scheduler in schedulers:
                if await _dispatch_once(scheduler):
                    return
            return
        async with asyncio.TaskGroup() as tasks:
            for scheduler in schedulers:
                tasks.create_task(_dispatch(scheduler, stop, settings.content_worker_poll_seconds))
    finally:
        shutdown_observability()
        shutdown_provider_admission()
        await dispose_engine()


async def _serve() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await run_worker(stop_event=stop)


def run() -> None:
    logging.basicConfig(level=get_settings().log_level, format="%(levelname)s %(message)s")
    asyncio.run(_serve())
