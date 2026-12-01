"""Verify cockpit model selection through the API, learner routes and worker dispatch."""

import asyncio
import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.control import model_config
from pigfive.entrypoints.api.main import create_app
from pigfive.entrypoints.background import BackgroundHandler, BackgroundScheduler
from pigfive.entrypoints.worker import _dispatch_once
from pigfive.identity.learner_auth import LearnerIdentity, ensure_identity_learner, issue_session
from pigfive.integrations.models import runtime_settings
from pigfive.integrations.models.model_adapters import personalized_reading_adapter
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings


@pytest.mark.integration
@pytest.mark.asyncio
async def test_switch_model_for_new_learner_requests_and_worker_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not database_url or not (sa.make_url(database_url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")

    project = f"model_config_{uuid4().hex}"
    token = uuid4().hex
    api_key = "mock-deepseek-api-key"
    model = "deepseek-v4-pro"
    monkeypatch.setattr(runtime_settings, "MODEL_CONFIG_PROJECT", project)
    monkeypatch.setattr(model_config, "MODEL_CONFIG_PROJECT", project)
    monkeypatch.setattr(model_config, "_OPERATOR", project)
    for key, value in {
        "PIGFIVE_DATABASE_URL": database_url,
        "PIGFIVE_CONTROL_TOKEN": token,
        "PIGFIVE_ENV": "test",
        "PIGFIVE_LEARNER_IDENTITY_ADAPTER": "session",
        "PIGFIVE_MODEL_ADAPTER": "deterministic_fixture",
        "PIGFIVE_ENABLE_REMOTE_MODEL_CALLS": "true",
        "PIGFIVE_DEEPSEEK_API_KEY": api_key,
        "PIGFIVE_DEEPSEEK_BASE_URL": "https://model.example.test",
        "PIGFIVE_LONGCAT_API_KEY": "",
        "PIGFIVE_MODEL_OPERATION_OVERRIDES": '{"vocabulary_extraction":"environment-model"}',
        "PIGFIVE_PROVIDER_RATE_LIMIT_ENABLED": "false",
        "PIGFIVE_LANGFUSE_ENABLED": "false",
    }.items():
        monkeypatch.setenv(key, value)
    await dispose_engine()
    get_settings.cache_clear()

    started = datetime.now(UTC)
    learner = LearnerIdentity(
        project, "Model test", f"{project}@pigfive.invalid", token, "registered"
    )
    calls: list[str] = []

    async def fake_provider(_: object, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://model.example.test/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {api_key}"
        payload = json.loads(request.content)
        assert payload["model"] == model
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["response_format"] == {"type": "json_object"}
        calls.append(payload["model"])
        is_probe = len(payload["messages"]) == 1
        content = '{"ok": true}' if is_probe else '{"words": ["adapt"]}'
        return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def run_job() -> bool:
        adapter = personalized_reading_adapter()
        assert adapter is not None and adapter.name == "deepseek"
        assert get_settings().deepseek_chat_model == model
        assert get_settings().model_operation_overrides == {}
        return True

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_provider)
    config_path = "/control/v1/agent/model"
    learner_path = "/learner/v1/assets/vocabulary/extract"
    learner_input = {"text": "We can adapt to changes."}
    try:
        async with get_engine().begin() as connection:
            await ensure_identity_learner(connection, learner, started)
            session = await issue_session(connection, learner.learner_id, started)

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_app()),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
            cookies={get_settings().session_cookie_name: session},
        ) as client:
            catalog = await client.get("/control/v1/agent")
            assert catalog.status_code == 200
            assert catalog.json()["model_adapter"] == "deterministic_fixture"
            assert catalog.json()["language_model"]["provider"] == "environment"
            assert api_key not in catalog.text
            assert (await client.post(learner_path, json=learner_input)).status_code == 503
            missing_key = await client.put(
                config_path, json={"provider": "longcat", "expected_version": 0}
            )
            assert missing_key.status_code == 422
            assert missing_key.json()["detail"] == "api_key_required"

            selection = {"provider": "deepseek", "model": model, "expected_version": 0}
            responses = await asyncio.gather(
                client.put(config_path, json=selection), client.put(config_path, json=selection)
            )
            assert sorted(response.status_code for response in responses) == [200, 409]
            saved = next(response for response in responses if response.status_code == 200)
            assert saved.json()["active_model"] == model
            assert api_key not in saved.text

            probe = await client.post(f"{config_path}/test", json={"expected_version": 1})
            assert probe.status_code == 200
            assert probe.json()["ok"] and probe.json()["model"] == model
            extraction = await client.post(learner_path, json=learner_input)
            assert extraction.status_code == 200
            assert extraction.json() == {"words": ["adapt"]}
            assert calls == [model, model]

            assert await _dispatch_once(BackgroundScheduler((BackgroundHandler("test", run_job),)))
            assert get_settings().model_adapter == "deterministic_fixture"
            restored = await client.put(
                config_path, json={"provider": "environment", "expected_version": 1}
            )
            assert restored.status_code == 200
            assert (await client.post(learner_path, json=learner_input)).status_code == 503
    finally:
        try:
            async with get_engine().begin() as connection:
                config = tables.control_model_configs
                await connection.execute(config.delete().where(config.c.project_key == project))
                for table in (
                    tables.learner_model_usage_events,
                    tables.learner_sessions,
                    tables.learners,
                ):
                    await connection.execute(
                        table.delete().where(table.c.learner_id == learner.learner_id)
                    )
                audit = tables.control_audit_events
                await connection.execute(audit.delete().where(audit.c.actor == project))
        finally:
            await dispose_engine()
            get_settings.cache_clear()
