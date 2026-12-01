import asyncio
import os
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.agent.memory.study_retrieval import evidence_rows
from pigfive.entrypoints.api import apps
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner
from pigfive.integrations.obsidian import learning_asset_routes
from pigfive.materials.personalized_operations import material_context_rows
from pigfive.materials.personalized_queue import enqueue_due_personalized_material
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


@pytest_asyncio.fixture
async def vocabulary_client(monkeypatch):
    unique = uuid4().hex
    learner = LearnerIdentity(
        f"vocabulary_{unique}", "Vocabulary", f"{unique}@pigfive.invalid", unique[:8], "registered"
    )

    async def identity(_: object) -> LearnerIdentity:
        return learner

    monkeypatch.setattr(apps, "resolve_request_identity", identity)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=apps.create_learner_app()), base_url="http://test"
    ) as client:
        yield client, learner


@pytest_asyncio.fixture
async def vocabulary_database(monkeypatch):
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("PIGFIVE_TEST_DATABASE_URL is unset")
    assert (sa.make_url(url).database or "").endswith("_test")
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_MODEL_ADAPTER", "deterministic_fixture")
    monkeypatch.setenv("PIGFIVE_ENABLE_REMOTE_MODEL_CALLS", "false")
    await dispose_engine()
    get_settings.cache_clear()
    try:
        yield
    finally:
        await dispose_engine()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_extraction_handles_pasted_notes_and_checks_model_words(
    vocabulary_client, monkeypatch
):
    client, _ = vocabulary_client
    monkeypatch.setattr(apps, "model_settings_scope", nullcontext)
    extract = AsyncMock(return_value=["ADAPT", "nonexistent", "resilient", "being", "well-being"])
    monkeypatch.setattr(
        learning_asset_routes,
        "vocabulary_extraction_adapter",
        lambda: SimpleNamespace(extract=extract),
    )
    path = "/v1/assets/vocabulary/extract"
    word_list = await client.post(path, json={"text": "Resilient\nadapt\uff0cRESILIENT"})
    assert word_list.json() == {"words": ["Resilient", "adapt"]}
    extract.assert_not_awaited()

    note = "今天背了 resilient (有韧性的)、adapt (适应) 和 well-being。"
    result = await client.post(path, json={"text": note})
    assert result.status_code == 200
    assert result.json() == {"words": ["resilient", "adapt", "well-being"]}
    extract.assert_awaited_once_with(note)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_confirmed_words_feed_reading_and_due_review_without_vault(
    vocabulary_database, vocabulary_client
):
    client, learner = vocabulary_client
    owner = learner.learner_id
    async with get_engine().begin() as connection:
        await ensure_identity_learner(connection, learner, datetime.now(UTC))

    path = "/v1/assets/vocabulary/import"
    invalid = await client.post(path, json={"words": ["adapt", "中文释义"]})
    assert invalid.status_code == 422
    assert (await client.get("/v1/assets")).json() == []
    first, second = await asyncio.gather(
        client.post(path, json={"words": ["resilient", "adapt"]}),
        client.post(path, json={"words": ["Resilient", "resilient"]}),
    )
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert sum(response.json()["skipped_count"] for response in (first, second)) == 2
    items = (await client.get("/v1/assets")).json()
    assert {item["title"].casefold() for item in items} == {"resilient", "adapt"}
    assert len(items) == 2
    assert all(item["evidence_status"] == "pending_validation" for item in items)
    assert all(item["evidence_count"] == 0 and item["next_review_at"] for item in items)
    assert not (await client.get("/v1/assets/obsidian-plugin-status")).json()["paired"]

    generated = await client.post(
        "/v1/training-materials/personalized", json={"kinds": ["vocabulary"]}
    )
    assert generated.status_code == 202, generated.text
    assert generated.json()["source_context_count"] == 2

    assets = tables.learning_asset_index
    async with get_engine().begin() as connection:
        assert not await evidence_rows(connection, f"other_{owner}")
        # Select our learner first even on a shared integration-test database.
        await connection.execute(
            assets.update()
            .where(assets.c.learner_id == owner)
            .values(next_review_at=datetime.now(UTC) - timedelta(days=3650))
        )
    assert await enqueue_due_personalized_material()

    materials = tables.personalized_training_materials
    async with get_engine().connect() as connection:
        jobs = (
            (await connection.execute(sa.select(materials).where(materials.c.learner_id == owner)))
            .mappings()
            .all()
        )
        assert {row["request_origin"] for row in jobs} == {"automatic_due", "learner_generated"}
        for job in jobs:
            contexts = await material_context_rows(connection, dict(job), record_injection=False)
            assert {ctx["title"].casefold() for ctx in contexts} == {"resilient", "adapt"}
            assert {ctx["evidence_kind"] for ctx in contexts} == {"vocabulary_import"}
