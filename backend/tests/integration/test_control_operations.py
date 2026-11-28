import os
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from pigfive.agent.workflows.personalized_generation import _handle_langgraph_generation_failure
from pigfive.control import operations, statistics
from pigfive.identity.learner_auth import hash_session_token, issue_session
from pigfive.materials.personalized_operations import new_material_job
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings
from sqlalchemy.exc import IntegrityError


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(operations.router)
    app.include_router(statistics.router)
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
            "/v1/users?account_type=unknown",
            "/v1/users?session_status=unknown",
            "/v1/users?q=%00",
            "/v1/users?q=" + "a" * 256,
            "/v1/jobs?limit=0",
            "/v1/jobs?kind=unsupported",
        ):
            assert (await api_client.get(url)).status_code == 422


@pytest.mark.integration
@pytest.mark.asyncio
async def test_filtered_user_directory(client: httpx2.AsyncClient) -> None:
    tag = uuid4().hex
    now = datetime.now(UTC)
    learners = tables.learners
    ids = [f"{tag}-{i}" for i in range(5)]
    mailbox = f"team+{tag}@example.invalid"
    placeholder = f"placeholder+{tag}@pigfive.invalid"
    names = [f"青山_{tag}%", f"青山A{tag}X", "蓝海", "林间", "晴空"]
    types = ["registered", "registered", "guest", "experience", "guest"]

    async def matches(**filters: str | int) -> tuple[list[str], int]:
        page = await client.get("/v1/users", params=filters)
        assert page.status_code == 200, page.text
        data = page.json()
        return [row["learner_id"] for row in data["items"]], data["total"]

    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                learners.insert(),
                [
                    {
                        "learner_id": learner_id,
                        "nickname": name,
                        "account_type": kind,
                        "email": mailbox if kind == "registered" else placeholder,
                        "invite_code": uuid4().hex,
                        "created_at": now,
                        "updated_at": now,
                    }
                    for learner_id, name, kind in zip(ids, names, types, strict=True)
                ],
            )
            await issue_session(connection, ids[0], now)
            await issue_session(connection, ids[0], now)
            await issue_session(connection, ids[1], now, expires_at=now - timedelta(hours=1))
            await issue_session(connection, ids[2], now)
            # An experience account also needs a valid redemption for its session to count.
            await issue_session(connection, ids[3], now)
            revoked = await issue_session(connection, ids[4], now)
            await connection.execute(
                tables.learner_sessions.update()
                .where(tables.learner_sessions.c.token_hash == hash_session_token(revoked))
                .values(revoked_at=now)
            )

        assert await matches(q=f" 山_{tag}% ") == ([ids[0]], 1)
        assert await matches(q=f"{tag.upper()}-2") == ([ids[2]], 1)
        assert await matches(q=f"TEAM+{tag}@EXAMPLE") == (ids[:2], 2)
        assert await matches(q=placeholder) == ([], 0)
        assert await matches(q=tag, account_type="registered", session_status="active") == (
            [ids[0]],
            1,
        )
        assert await matches(q=tag, session_status="inactive") == ([ids[1], ids[3], ids[4]], 3)
        assert await matches(q=tag, session_status="active", limit=1, offset=1) == ([ids[2]], 2)
        assert await matches(q=tag, session_status="active", limit=1, offset=2) == ([], 2)
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(learners.delete().where(learners.c.learner_id.in_(ids)))


@pytest.mark.integration
@pytest.mark.asyncio
async def test_statistics_distinguishes_materials_from_failure_occurrences(
    client: httpx2.AsyncClient,
) -> None:
    async def read() -> dict[str, Any]:
        response = await client.get("/v1/statistics")
        assert response.status_code == 200, response.text
        assert "private diagnostic text" not in response.text
        return dict(response.json()["materials"])

    def occurrences(report: dict[str, Any]) -> Counter[tuple[str, str, str]]:
        return Counter(
            {
                (stage["stage"], cause["reason"], kind): cause[kind]
                for stage in report["failures"]
                for cause in stage["causes"]
                for kind in ("terminal", "retry", "repair")
            }
        )

    baseline = await read()
    now = datetime.now(UTC)
    learner = uuid4().hex
    jobs = tables.personalized_training_materials
    events = tables.personalized_material_events
    # Include published materials already in use and a rejected legacy job with no events.
    states = ("ready", "in_progress", "completed", "generating", "rejected", "awaiting_review")
    records = {
        state: new_material_job(
            material_id=uuid4().hex,
            learner_id=learner,
            title="private diagnostic text",
            paragraphs=[],
            focus_points=[],
            goal="fixture",
            origin="learner_generated",
            now=now,
        )
        | {"status": state}
        for state in states
    }
    failed = records["generating"]
    failed.update(claimed_by="test-worker", generation_attempt_count=3)
    records["rejected"]["generation_error_code"] = "human_semantic_review_rejected"
    try:
        async with get_engine().begin() as connection:
            for record in records.values():
                await connection.execute(jobs.insert().values(record))
            for event, detail in (
                (
                    "generation_retry_scheduled",
                    {
                        "failed_node": "article",
                        "error_code": "ValueError:personalized_paragraph_duplicate:1",
                    },
                ),
                ("reading_candidate_retried", {"reason_code": "personalized_paragraph_duplicate"}),
                ("checkpoint_resume_started", {"failed_node": "article"}),
            ):
                await connection.execute(
                    events.insert().values(
                        material_id=failed["material_id"],
                        event_type=event,
                        stage="generating",
                        message="private diagnostic text",
                        detail=detail,
                        occurred_at=now,
                    )
                )
        await _handle_langgraph_generation_failure(
            failed,
            ValueError("personalized_paragraph_duplicate:private diagnostic text"),
            failed_node="article",
        )
        current = await read()
        assert current["succeeded"] == baseline["succeeded"] + 3
        assert current["failed"] == baseline["failed"] + 2
        assert current["pending"] == baseline["pending"] + 1
        assert current["success_rate"] == current["succeeded"] / (
            current["succeeded"] + current["failed"]
        )
        assert occurrences(current) - occurrences(baseline) == {
            ("article", "personalized_paragraph_duplicate", "terminal"): 1,
            ("article", "personalized_paragraph_duplicate", "retry"): 1,
            ("article", "personalized_paragraph_duplicate", "repair"): 1,
            ("review", "human_semantic_review_rejected", "terminal"): 1,
        }
        async with get_engine().begin() as connection:
            await connection.execute(
                jobs.update()
                .where(jobs.c.material_id == failed["material_id"])
                .values(status="ready")
            )
        recovered = await read()
        assert recovered["succeeded"] == current["succeeded"] + 1
        assert recovered["failed"] == current["failed"] - 1
        assert occurrences(recovered) == occurrences(current)
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(jobs.delete().where(jobs.c.learner_id == learner))


def test_statistics_distinguishes_no_answers_from_all_answers_failing() -> None:
    assert statistics.Outcomes().success_rate is None
    assert statistics.Outcomes(failed=2).success_rate == 0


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
