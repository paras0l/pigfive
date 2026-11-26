import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from pigfive.control import operations
from pigfive.identity.learner_auth import hash_session_token, issue_session
from pigfive.materials.personalized_operations import new_material_job
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.exc import IntegrityError


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(operations.router)
    return app


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx2.AsyncClient]:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")
    await dispose_engine()
    get_settings.cache_clear()
    with monkeypatch.context() as config:
        config.setenv("PIGFIVE_DATABASE_URL", url)
        config.setenv("PIGFIVE_ENV", "test")
        try:
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=_app()), base_url="http://test"
            ) as api_client:
                yield api_client
        finally:
            await dispose_engine()
            get_settings.cache_clear()


@pytest.mark.asyncio
async def test_rejects_unbounded_pages_and_invalid_job_kind() -> None:
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=_app()), base_url="http://test"
    ) as api_client:
        for url in (
            "/v1/users?offset=-1",
            "/v1/users?limit=101",
            "/v1/jobs?limit=0",
            "/v1/jobs?kind=unsupported",
        ):
            assert (await api_client.get(url)).status_code == 422


@pytest.mark.integration
@pytest.mark.asyncio
async def test_overview_and_mixed_job_projection(client: httpx2.AsyncClient) -> None:
    baseline = (await client.get("/v1/overview")).json()
    now = datetime.now(UTC)
    latest = now + timedelta(days=1)
    prefix = uuid4().hex
    material_id = f"{prefix}-material"
    outbox_id = uuid4()
    learner_ids = [f"{prefix}-guest", f"{prefix}-registered"]
    learners = tables.learners
    usage = tables.learner_model_usage_events

    try:
        async with get_engine().begin() as connection:
            for learner_id, account_type in zip(learner_ids, ("guest", "registered"), strict=True):
                await connection.execute(
                    learners.insert().values(
                        learner_id=learner_id,
                        nickname="Test learner",
                        email="private-contact@example.invalid",
                        invite_code=uuid4().hex,
                        account_type=account_type,
                        created_at=latest,
                        updated_at=latest,
                    )
                )
            await issue_session(connection, learner_ids[1], now)
            await issue_session(
                connection, learner_ids[1], now, expires_at=now - timedelta(hours=1)
            )
            await connection.execute(
                usage.insert().values(
                    event_id=f"{prefix}-usage",
                    learner_id=learner_ids[1],
                    provider="fixture",
                    requested_model="fixture",
                    model="fixture",
                    operation="fixture",
                    input_tokens=12,
                    output_tokens=13,
                    total_tokens=25,
                    cost_usd=Decimal("0"),
                    usd_to_cny_rate=Decimal("7"),
                    cost_cny=Decimal("0"),
                    counting_method="provider",
                    occurred_at=now,
                )
            )
            await connection.execute(
                tables.personalized_training_materials.insert().values(
                    **new_material_job(
                        material_id=material_id,
                        learner_id=learner_ids[1],
                        title="Private test material",
                        paragraphs=["Private test content"],
                        focus_points=[],
                        goal="Private test objective",
                        origin="learner_generated",
                        now=latest,
                    )
                )
            )
            await connection.execute(
                tables.outbox_messages.insert().values(
                    message_id=outbox_id,
                    topic="control_test_event",
                    aggregate_id=material_id,
                    payload={"private": "Private test payload"},
                    status="pending",
                    attempt_count=0,
                    occurred_at=latest,
                    available_at=latest,
                )
            )

        users = (await client.get("/v1/users?limit=2")).json()
        assert [(row["learner_id"], row["active_sessions"]) for row in users["items"]] == list(
            zip(learner_ids, (0, 1), strict=True)
        )
        assert set(users["items"][0]) == {
            "learner_id",
            "nickname",
            "account_type",
            "created_at",
            "active_sessions",
        }
        exhausted = (await client.get(f"/v1/users?offset={users['total']}")).json()
        assert exhausted["items"] == []
        assert exhausted["total"] == users["total"]

        jobs = (await client.get("/v1/jobs?limit=2")).json()
        assert [(row["kind"], row["job_id"], row["status"]) for row in jobs["items"]] == [
            ("material", material_id, "requested"),
            ("outbox", str(outbox_id), "pending"),
        ]
        assert set(jobs["items"][0]) == {
            "job_id",
            "kind",
            "status",
            "attempt_count",
            "created_at",
            "completed_at",
        }
        outbox = (await client.get("/v1/jobs?kind=outbox&limit=1")).json()
        assert outbox["items"][0]["job_id"] == str(outbox_id)

        overview = (await client.get("/v1/overview")).json()
        assert overview["status"] == "ready"
        for key, increase in (
            ("total", 2),
            ("guest", 1),
            ("registered", 1),
            ("active_sessions", 1),
        ):
            assert overview["users"][key] == baseline["users"][key] + increase
        assert overview["model_usage_24h"]["events"] == baseline["model_usage_24h"]["events"] + 1
        assert overview["model_usage_24h"]["tokens"] == baseline["model_usage_24h"]["tokens"] + 25
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(
                tables.outbox_messages.delete().where(
                    tables.outbox_messages.c.message_id == outbox_id
                )
            )
            await connection.execute(
                tables.personalized_training_materials.delete().where(
                    tables.personalized_training_materials.c.material_id == material_id
                )
            )
            await connection.execute(usage.delete().where(usage.c.event_id == f"{prefix}-usage"))
            await connection.execute(
                learners.delete().where(learners.c.learner_id.in_(learner_ids))
            )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_revocation_and_audit_commit_together(
    client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    learner_id = uuid4().hex
    existing_audit_id = uuid4()
    learners = tables.learners
    sessions = tables.learner_sessions
    audit = tables.control_audit_events
    request_path = f"/v1/users/{learner_id}/revoke-sessions"

    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                learners.insert().values(
                    learner_id=learner_id,
                    nickname="Test learner",
                    email="private-contact@example.invalid",
                    invite_code=uuid4().hex,
                    created_at=now,
                    updated_at=now,
                )
            )
            token = await issue_session(connection, learner_id, now)
            await connection.execute(
                audit.insert().values(
                    audit_event_id=existing_audit_id.hex,
                    actor="local_operator",
                    action="fixture",
                    target_id=learner_id,
                    affected_count=0,
                    created_at=now,
                )
            )

        with monkeypatch.context() as patch:
            patch.setattr(operations, "uuid4", lambda: existing_audit_id)
            with pytest.raises(IntegrityError):
                await client.post(request_path)

        session_revoked_at = sa.select(sessions.c.revoked_at).where(
            sessions.c.token_hash == hash_session_token(token)
        )
        async with get_engine().connect() as connection:
            assert (await connection.execute(session_revoked_at)).scalar_one() is None

        response = await client.post(request_path)
        assert response.status_code == 200
        assert response.json() == {"learner_id": learner_id, "revoked_sessions": 1}
        assert (await client.post(request_path)).json()["revoked_sessions"] == 0
        assert (await client.post(f"/v1/users/{uuid4().hex}/revoke-sessions")).status_code == 404

        async with get_engine().connect() as connection:
            assert (await connection.execute(session_revoked_at)).scalar_one() is not None
            actions = (
                await connection.execute(
                    sa.select(audit.c.actor, audit.c.affected_count).where(
                        audit.c.target_id == learner_id, audit.c.action == "revoke_learner_sessions"
                    )
                )
            ).all()
        assert sorted(actions) == [("local_operator", 0), ("local_operator", 1)]
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(audit.delete().where(audit.c.target_id == learner_id))
            await connection.execute(learners.delete().where(learners.c.learner_id == learner_id))
