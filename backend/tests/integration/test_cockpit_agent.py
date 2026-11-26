"""Control-plane policy persistence and read projections through the Agent API."""

import asyncio
import importlib
import os
from datetime import UTC, datetime
from uuid import uuid4

import httpx2
import pytest
import sqlalchemy as sa
from pigfive.agent.tools import runtime_registry
from pigfive.agent.tools.tool_policy import SqlAlchemyToolPolicyPort
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_tool_policy_version_and_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL") or os.environ.get("PIGFIVE_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")

    from pigfive.entrypoints.api.main import create_app

    key = f"pigfive_test_{uuid4().hex}"
    name = f"reading.test_{uuid4().hex}.v1"
    secret = uuid4().hex
    agent = importlib.import_module("pigfive.control.agent")
    policy = importlib.import_module("pigfive.agent.tools.tool_policy")
    spec = runtime_registry.get("reading.analyze_selection.v1").model_copy(update={"name": name})
    monkeypatch.setattr(agent, "_TOOL_SPECS", {name: spec})
    monkeypatch.setattr(agent, "_PROJECT_KEY", key)
    monkeypatch.setattr(policy, "_PROJECT_KEY", key)
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", secret)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    await dispose_engine()
    get_settings.cache_clear()

    policy_table = tables.control_tool_policies
    audit = tables.control_audit_events
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_app()),
            base_url="http://test",
            headers={"Authorization": f"Bearer {secret}"},
        ) as client:
            catalog = await client.get("/control/v1/agent")
            assert catalog.status_code == 200
            catalog_tool = catalog.json()["tools"][0]
            assert catalog_tool["enabled"] is True
            assert catalog_tool["policy_version"] == 0
            assert "template_text" not in catalog.json()["prompts"][0]

            path = f"/control/v1/tools/{name}/policy"
            responses = await asyncio.gather(
                client.put(path, json={"enabled": False, "expected_version": 0}),
                client.put(path, json={"enabled": False, "expected_version": 0}),
            )
            assert sorted(response.status_code for response in responses) == [200, 409]
            accepted = next(response for response in responses if response.status_code == 200)
            assert accepted.json() == {"enabled": False, "policy_version": 1}
            async with get_engine().connect() as connection:
                assert (
                    await SqlAlchemyToolPolicyPort(connection).is_enabled(tool_name=name) is False
                )
                recorded = (
                    await connection.execute(
                        sa.select(audit.c.action, audit.c.affected_count).where(
                            audit.c.target_id == name
                        )
                    )
                ).all()
                assert [tuple(row) for row in recorded] == [("disable_tool", 1)]
                await connection.rollback()
                await connection.execute(
                    policy_table.insert().values(
                        project_key="binnagentx",
                        tool_name=name,
                        enabled=False,
                        version=91,
                        updated_by_role="test",
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                await connection.commit()

            restored = await client.put(path, json={"enabled": True, "expected_version": 1})
            assert restored.status_code == 200
            assert restored.json() == {"enabled": True, "policy_version": 2}
            async with get_engine().connect() as connection:
                assert await SqlAlchemyToolPolicyPort(connection).is_enabled(tool_name=name) is True
                sibling_version = await connection.scalar(
                    sa.select(policy_table.c.version).where(
                        policy_table.c.project_key == "binnagentx", policy_table.c.tool_name == name
                    )
                )
                assert sibling_version == 91

            audited = await client.get("/control/v1/invocations?kind=audit&limit=100")
            assert audited.status_code == 200
            entries = [item for item in audited.json()["items"] if item["target_id"] == name]
            assert [item["name"] for item in entries] == ["enable_tool", "disable_tool"]
            assert all(item["actor_type"] == "local_operator" for item in entries)
    finally:
        try:
            async with get_engine().begin() as connection:
                await connection.execute(
                    policy_table.delete().where(policy_table.c.tool_name == name)
                )
                await connection.execute(audit.delete().where(audit.c.target_id == name))
        finally:
            await dispose_engine()
            get_settings.cache_clear()
