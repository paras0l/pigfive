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
from pigfive.integrations.obsidian.obsidian_organizer import _enqueue_organization
from pigfive.materials.personalized_operations import new_material_job
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.progress.learner_level_repository import LearnerLevelRepository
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
            "/v1/jobs/unsupported/test-job",
            "/v1/jobs/material/" + "a" * 129,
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

        material = (await client.get(f"/v1/jobs/material/{material_id}")).json()
        assert material["status"] == "requested"
        assert material["trigger"] == "learner_generated"
        assert material["events"] == []
        assert "Private test" not in str(material)

        delivery = (await client.get(f"/v1/jobs/outbox/{outbox_id}")).json()
        assert delivery["trigger"] == "control_test_event"
        assert delivery["reference_id"] == material_id
        assert delivery["next_attempt_at"] is not None
        assert "payload" not in str(delivery)
        assert (await client.get(f"/v1/jobs/outbox/{uuid4()}")).status_code == 404
        assert (await client.get("/v1/jobs/outbox/invalid-uuid")).status_code == 404

        async with get_engine().begin() as connection:
            await connection.execute(
                tables.vault_delivery_commands.insert().values(
                    message_id=outbox_id,
                    learner_id=learner_ids[1],
                    asset_id=material_id,
                    operation="CREATE",
                    target_channel="plugin",
                    generation=1,
                    status="PENDING",
                    command_payload={"private": "Private test payload"},
                    created_at=latest,
                    updated_at=latest,
                )
            )
            await connection.execute(
                tables.vault_delivery_attempts.insert().values(
                    attempt_id=uuid4(),
                    message_id=outbox_id,
                    generation=1,
                    attempt_number=1,
                    owner="test-plugin",
                    result="RETRY",
                    error_code="CONFLICT",
                    occurred_at=latest,
                )
            )
        delivery = (await client.get(f"/v1/jobs/outbox/{outbox_id}")).json()
        assert delivery["stage"] == "PENDING"
        assert delivery["attempt_count"] == 1
        assert delivery["events"][0]["result"] == "RETRY"
        assert delivery["error_code"] == "CONFLICT"
        assert "Private test payload" not in str(delivery)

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
async def test_job_details_show_recorded_worker_state_and_history(
    client: httpx2.AsyncClient,
) -> None:
    now = datetime.now(UTC)
    retry = now + timedelta(minutes=2)
    learner_id = uuid4().hex
    material_id = uuid4().hex
    assessment_id = uuid4().hex
    materials = tables.personalized_training_materials
    assessments = tables.learner_level_assessments
    organizer = tables.obsidian_organizer_runs
    tool_usage = tables.tool_usage_ledger

    try:
        async with get_engine().begin() as connection:
            material = new_material_job(
                material_id=material_id,
                learner_id=learner_id,
                title="private diagnostic text",
                paragraphs=[],
                focus_points=[],
                goal="fixture",
                origin="learner_generated",
                now=now,
            )
            await connection.execute(
                materials.insert().values(
                    material
                    | {
                        "generation_attempt_count": 2,
                        "generation_error_code": "ValueError:private diagnostic text",
                        "next_generation_attempt_at": retry,
                    }
                )
            )
            await connection.execute(
                tables.personalized_material_events.insert().values(
                    material_id=material_id,
                    event_type="generation_retry_scheduled",
                    stage="requested",
                    attempt=2,
                    message="private diagnostic text",
                    detail={
                        "failed_node": "article",
                        "reason_code": "provider_timeout",
                        "diagnostic": "private diagnostic text",
                    },
                    occurred_at=now,
                )
            )
            await LearnerLevelRepository().enqueue(
                connection,
                assessment_id=assessment_id,
                learner_id=learner_id,
                trigger_workflow_run_id="fixture_source_workflow",
                trigger_kind="fixture",
                trigger_key=assessment_id,
                now=now,
            )
            await connection.execute(
                assessments.update()
                .where(assessments.c.assessment_id == assessment_id)
                .values(
                    status="running",
                    current_node="measure",
                    attempt_count=1,
                    claimed_by="fixture-worker",
                    lease_expires_at=retry,
                    next_attempt_at=None,
                )
            )
            await connection.execute(
                tool_usage.insert().values(
                    invocation_key=assessment_id,
                    tool_name="assessment.fixture.v1",
                    workflow_run_id=assessment_id,
                    created_at=now,
                )
            )
            run_id = await _enqueue_organization(
                connection, learner_id=learner_id, trigger_type="fixture", trigger_key=learner_id
            )
            await connection.execute(
                organizer.update()
                .where(organizer.c.run_id == run_id)
                .values(
                    knowledge_status="matching",
                    knowledge_attempt_count=1,
                    knowledge_claimed_by="knowledge-worker",
                    knowledge_lease_expires_at=retry,
                )
            )

        response = await client.get(f"/v1/jobs/material/{material_id}")
        assert response.status_code == 200
        assert "private diagnostic text" not in response.text
        material_detail = response.json()
        assert material_detail["stage"] == "article"
        assert material_detail["error_code"] == "provider_timeout"
        assert datetime.fromisoformat(material_detail["next_attempt_at"]) == retry
        assert material_detail["events"][0]["attempt"] == 2
        assert material_detail["events"][0]["name"] == "generation_retry_scheduled"

        assessment = (await client.get(f"/v1/jobs/assessment/{assessment_id}")).json()
        assert assessment["status"] == "running"
        assert assessment["stage"] == "measure"
        assert assessment["claimed_by"] == "fixture-worker"
        assert datetime.fromisoformat(assessment["lease_expires_at"]) == retry
        assert assessment["attempt_count"] == 1
        assert assessment["max_attempts"] == 3
        assert assessment["events"][0]["name"] == "assessment.fixture.v1"

        obsidian = (await client.get(f"/v1/jobs/obsidian/{run_id}")).json()
        assert obsidian["status"] == "matching"
        assert obsidian["stage"] == "matching"
        assert obsidian["claimed_by"] == "knowledge-worker"
        assert obsidian["attempt_count"] == 1
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(
                tool_usage.delete().where(tool_usage.c.workflow_run_id == assessment_id)
            )
            for table in (assessments, materials, organizer):
                await connection.execute(table.delete().where(table.c.learner_id == learner_id))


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
