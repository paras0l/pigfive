import asyncio
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from os import environ
from typing import Any, cast
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Request
from langgraph.types import StateSnapshot
from pigfive.agent.memory.agent_memory import obsidian_memory
from pigfive.agent.workflows import open_postgres_checkpointer, personalized_graph
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.identity.learner_usage import (
    ensure_model_usage_available,
    record_model_usage,
    workflow_token_usage,
)
from pigfive.materials.personalized_operations import material_memory_invocation_key
from pigfive.materials.personalized_queue import process_personalized_material
from pigfive.materials.published_material_checkpoint import (
    process_next_published_material_checkpoint,
)
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.engine import make_url

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_GENERATE_URL = "/v1/training-materials/personalized"
_WORKER_EXIT_AFTER_PUBLISH = """
import asyncio
import os
import sys

from pigfive.agent.workflows import personalized_graph
from pigfive.materials.personalized_queue import process_personalized_material

publish = personalized_graph._publish_reviewed_material

async def stop_after_publish(**kwargs):
    await publish(**kwargs)
    os._exit(73)

personalized_graph._publish_reviewed_material = stop_after_publish
asyncio.run(process_personalized_material(sys.argv[1]))
"""


@pytest_asyncio.fixture
async def learner_client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx2.AsyncClient]:
    database_url = environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("PIGFIVE_TEST_DATABASE_URL is unset")
    assert (make_url(database_url).database or "").endswith("_test")
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", database_url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_MODEL_ADAPTER", "deterministic_fixture")
    monkeypatch.setenv("PIGFIVE_ENABLE_REMOTE_MODEL_CALLS", "false")
    monkeypatch.setenv("PIGFIVE_LANGFUSE_ENABLED", "false")
    await dispose_engine()
    get_settings.cache_clear()
    identities = {}
    async with get_engine().begin() as connection:
        for alias in ("primary", "other"):
            uid = uuid4().hex
            identity = LearnerIdentity(
                f"learner_recovery_{uid}",
                "Recovery",
                f"{uid}@pigfive.invalid",
                uid[:8],
                "registered",
            )
            await ensure_identity_learner(connection, identity, datetime.now(UTC))
            identities[alias] = identity

    async def resolve_identity(request: Request) -> LearnerIdentity:
        return identities[request.headers.get("x-test-learner", "primary")]

    monkeypatch.setattr(apps, "resolve_request_identity", resolve_identity)
    try:
        transport = httpx2.ASGITransport(app=apps.create_learner_app())
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        await dispose_engine()
        get_settings.cache_clear()


async def test_personalized_generation_replays_one_queued_request(
    learner_client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    recall = AsyncMock(wraps=obsidian_memory.recall)
    monkeypatch.setattr(obsidian_memory, "recall", recall)
    headers = {"Idempotency-Key": "prepare-reading:duplicate"}
    body = {"goal": "Read context clues", "kinds": ["reading_skill", "vocabulary"]}
    responses = await asyncio.gather(
        learner_client.post(_GENERATE_URL, json=body, headers=headers),
        learner_client.post(
            _GENERATE_URL,
            json={
                "goal": "  Read\tcontext  clues ",
                "kinds": ["vocabulary", "reading_skill", "reading_skill"],
            },
            headers=headers,
        ),
    )
    for response in responses:
        assert response.status_code == 202, response.text
    material_id = responses[0].json()["material_id"]
    assert responses[1].json()["material_id"] == material_id
    recall.assert_awaited_once()
    assert await _event_count(material_id, "generation_requested") == 1
    invocation_key = material_memory_invocation_key(material_id, automatic_due=False)
    async with get_engine().connect() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(tables.memory_retrieval_runs)
                .where(tables.memory_retrieval_runs.c.invocation_key == invocation_key)
            )
            == 1
        )

    for changed in ({**body, "goal": "Read dialogue"}, {**body, "kinds": ["grammar"]}):
        conflict = await learner_client.post(_GENERATE_URL, json=changed, headers=headers)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["reason"] == "idempotency_key_reused_with_different_material_request"
    for fresh_headers in (
        {"Idempotency-Key": "prepare-reading:new-intent"},
        {**headers, "x-test-learner": "other"},
        {},
    ):
        fresh = await learner_client.post(_GENERATE_URL, json=body, headers=fresh_headers)
        assert fresh.status_code == 202, fresh.text
        assert fresh.json()["material_id"] != material_id
    assert await _event_count(material_id, "generation_requested") == 1


async def test_manual_retries_get_a_fresh_workflow_budget_but_automatic_resumes_keep_it(
    learner_client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await learner_client.post(_GENERATE_URL, json={"goal": "Read context clues"})
    assert response.status_code == 202, response.text
    material_id = response.json()["material_id"]
    generate_article = personalized_graph._cached_personalized_reading
    article_requests = 0

    async def generate_with_budget(**kwargs: Any) -> Any:
        nonlocal article_requests
        await ensure_model_usage_available()
        article_requests += 1
        if article_requests == 1:
            await record_model_usage(
                provider="test",
                model="fixture",
                operation="personalized_reading_generation",
                input_tokens=110,
                output_tokens=0,
                cost_usd=Decimal(0),
                counting_method="provider",
            )
            raise TimeoutError("fixture timeout after tokens were spent")
        return await generate_article(**kwargs)

    monkeypatch.setattr(personalized_graph, "_cached_personalized_reading", generate_with_budget)
    settings = get_settings().model_copy(update={"model_max_tokens_per_workflow": 100})
    with get_settings.scoped(settings):
        assert await process_personalized_material(material_id) == "requested"
        materials = tables.personalized_training_materials
        async with get_engine().begin() as connection:
            await connection.execute(
                materials.update()
                .where(materials.c.material_id == material_id)
                .values(next_generation_attempt_at=datetime.now(UTC))
            )
        assert await process_personalized_material(material_id) == "generation_failed"
        assert await _event_count(material_id, "generation_retry_scheduled") == 1
        failed = await _material(material_id)
        assert failed["generation_error_code"] == "WORKFLOW_TOKEN_BUDGET_EXHAUSTED"
        assert failed["next_generation_attempt_at"] is None

        retry = await learner_client.post(f"/v1/training-materials/{material_id}/retry")
        assert retry.status_code == 202, retry.text
        assert await process_personalized_material(material_id) == "ready"

    assert article_requests == 2
    assert await workflow_token_usage(material_id) == 110
    assert await _event_count(material_id, "manual_retry_requested") == 1


@pytest.mark.parametrize("valid_receipt", [True, False])
async def test_worker_reconciles_only_the_committed_publication(
    learner_client: httpx2.AsyncClient, valid_receipt: bool
) -> None:
    headers = {"Idempotency-Key": "prepare-reading:publish-interruption"}
    queued = await learner_client.post(_GENERATE_URL, json={}, headers=headers)
    assert queued.status_code == 202, queued.text
    material_id = queued.json()["material_id"]
    approvals = tables.personalized_material_events
    materials = tables.personalized_training_materials

    worker = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _WORKER_EXIT_AFTER_PUBLISH,
        material_id,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(worker.communicate(), timeout=30)
    finally:
        if worker.returncode is None:
            worker.kill()
            await worker.wait()
    assert worker.returncode == 73, stderr.decode()

    published = await _material(material_id)
    assert published["status"] == "ready"
    assert published["publish_checkpoint_due_at"] is not None
    assert published["claimed_by"] is None
    assert (await _checkpoint(published)).next == ("publish",)
    assert await _event_count(material_id, "semantic_review_approved") == 1
    before_recovery = await _generation_ledger(material_id)
    assert len(before_recovery) == 2

    started = await learner_client.post(
        f"/v1/runs/personalized/{material_id}",
        headers={"Idempotency-Key": "start-recovered-reading"},
    )
    assert started.status_code == 201, started.text
    replay = await learner_client.post(_GENERATE_URL, json={}, headers=headers)
    assert replay.status_code == 202, replay.text
    assert (replay.json()["material_id"], replay.json()["status"]) == (material_id, "in_progress")
    async with get_engine().begin() as connection:
        if not valid_receipt:
            await connection.execute(
                approvals.update()
                .where(
                    approvals.c.material_id == material_id,
                    approvals.c.event_type == "semantic_review_approved",
                )
                .values(
                    detail={
                        "publish_key": "unrelated",
                        "graph_thread_id": published["graph_thread_id"],
                    }
                )
            )
        await connection.execute(
            materials.update()
            .where(materials.c.material_id == material_id)
            .values(publish_checkpoint_due_at=datetime.now(UTC))
        )

    recovered = await asyncio.gather(
        process_next_published_material_checkpoint(), process_next_published_material_checkpoint()
    )
    assert sorted(recovered) == [False, True]
    material = await _material(material_id)
    assert material["status"] == "in_progress"
    assert material["question_bank"] == published["question_bank"]
    assert material["publish_checkpoint_due_at"] is None
    assert await _event_count(material_id, "semantic_review_approved") == 1
    assert await _generation_ledger(material_id) == before_recovery
    snapshot = await _checkpoint(material)
    diagnostics = await _event_count(material_id, "publish_checkpoint_reconciliation_failed")
    if valid_receipt:
        assert snapshot.next == ()
        assert snapshot.values["workflow_status"] == "completed"
        assert snapshot.values["published_content_id"] == material_id
        assert diagnostics == 0
    else:
        assert snapshot.next == ("publish",)
        assert diagnostics == 1


async def _material(material_id: str) -> dict[str, Any]:
    materials = tables.personalized_training_materials
    async with get_engine().connect() as connection:
        row = await connection.execute(
            sa.select(materials).where(materials.c.material_id == material_id)
        )
        return dict(row.mappings().one())


async def _checkpoint(material: dict[str, Any]) -> StateSnapshot:
    async with open_postgres_checkpointer(get_settings().database_url.get_secret_value()) as saver:
        graph = personalized_graph._build_personalized_material_graph(
            row=material, contexts=(), adaptation_profile={}, checkpointer=saver
        )
        raw = await saver.aget_tuple({"configurable": {"thread_id": material["graph_thread_id"]}})
        assert raw is not None
        return cast(StateSnapshot, await graph.aget_state(raw.config))


async def _event_count(material_id: str, event_type: str) -> int:
    events = tables.personalized_material_events
    async with get_engine().connect() as connection:
        count = await connection.scalar(
            sa.select(sa.func.count())
            .select_from(events)
            .where(events.c.material_id == material_id, events.c.event_type == event_type)
        )
        assert count is not None
        return count


async def _generation_ledger(material_id: str) -> list[sa.Row[Any]]:
    ledger = tables.model_invocation_ledger.c
    async with get_engine().connect() as connection:
        rows = await connection.execute(
            sa.select(ledger.invocation_key, ledger.status, ledger.updated_at)
            .where(ledger.workflow_run_id == material_id)
            .order_by(ledger.invocation_key)
        )
        return list(rows)
