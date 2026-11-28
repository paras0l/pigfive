import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.agent.runtime.model_errors import LearnerBalanceInsufficientError
from pigfive.control import user_usage
from pigfive.control.app import create_control_app
from pigfive.identity.learner_usage import (
    INTENSIVE_MODULE_LEDGER,
    ensure_model_usage_available,
    learner_usage_scope,
    record_model_usage,
)
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings

TOKEN = "test-control-token-0123456789abcd"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx2.AsyncClient]:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")
    await dispose_engine()
    get_settings.cache_clear()
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", TOKEN)
    monkeypatch.setenv("PIGFIVE_LEARNER_USAGE_TOKEN_LIMIT", "1000")
    monkeypatch.setenv("PIGFIVE_GUEST_USAGE_TOKEN_LIMIT", "50")
    monkeypatch.setenv("PIGFIVE_MODEL_MAX_TOKENS_PER_WORKFLOW", "1000")
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_control_app(), raise_app_exceptions=False),
            base_url="http://test",
            headers=HEADERS,
        ) as api_client:
            yield api_client
    finally:
        await dispose_engine()
        get_settings.cache_clear()


@pytest_asyncio.fixture
async def learners(client: httpx2.AsyncClient) -> AsyncIterator[dict[str, str]]:
    now = datetime.now(UTC)
    learner_ids = {kind: uuid4().hex for kind in ("registered", "experience", "guest")}
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.learners.insert(),
            [
                {
                    "learner_id": learner_id,
                    "nickname": f"Usage test {kind}",
                    "email": f"{learner_id}@example.invalid",
                    "invite_code": learner_id,
                    "account_type": kind,
                    "created_at": now,
                    "updated_at": now,
                }
                for kind, learner_id in learner_ids.items()
            ],
        )
    try:
        yield learner_ids
    finally:
        async with get_engine().begin() as connection:
            for table in (tables.learner_model_usage_events, tables.learner_usage_resets):
                await connection.execute(
                    table.delete().where(table.c.learner_id.in_(learner_ids.values()))
                )
            audit = tables.control_audit_events
            await connection.execute(
                audit.delete().where(audit.c.target_id.in_(learner_ids.values()))
            )
            await connection.execute(
                tables.learners.delete().where(
                    tables.learners.c.learner_id.in_(learner_ids.values())
                )
            )


async def _record_usage(learner_id: str, tokens: int) -> None:
    with learner_usage_scope(learner_id):
        await record_model_usage(
            provider="fixture",
            model="fixture",
            operation="fixture",
            input_tokens=tokens - 1,
            output_tokens=1,
            cost_usd=Decimal("0.10"),
            counting_method="provider",
        )


@pytest.mark.asyncio
async def test_learner_usage_routes_require_control_auth_and_validate_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("PIGFIVE_CONTROL_TOKEN", TOKEN)
    path = "/v1/users/not-a-user/usage"
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_control_app()), base_url="http://test"
        ) as api_client:
            read = await api_client.get(path, headers={"Cookie": f"pigfive_session={TOKEN}"})
            assert read.status_code == 401
            assert read.headers["Cache-Control"] == "no-store"
            limit_body = {"token_limit": 1, "expected_limit_override": None}
            wrong_token = {"Authorization": f"Bearer {TOKEN}wrong"}
            assert (
                await api_client.put(f"{path}/limit", json=limit_body, headers=wrong_token)
            ).status_code == 401
            assert (
                await api_client.post(f"{path}/reset", json={"expected_reset_at": None})
            ).status_code == 401
            for bad_limit in (0, -1, 2_147_483_648, "10", 10.5, True):
                assert (
                    await api_client.put(
                        f"{path}/limit",
                        json={**limit_body, "token_limit": bad_limit},
                        headers=HEADERS,
                    )
                ).status_code == 422
            assert (
                await api_client.put(f"{path}/limit", json={"token_limit": None}, headers=HEADERS)
            ).status_code == 422
            for bad_reset_body in ({}, {"expected_reset_at": "2026-11-20T12:00:00"}):
                assert (
                    await api_client.post(f"{path}/reset", json=bad_reset_body, headers=HEADERS)
                ).status_code == 422
    finally:
        get_settings.cache_clear()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_usage_limits_are_per_learner_and_reset_keeps_historical_events(
    client: httpx2.AsyncClient, learners: dict[str, str]
) -> None:
    for kind, expected_limit, tokens in (
        ("registered", 1000, 42),
        ("experience", 1000, 9),
        ("guest", 50, 17),
    ):
        learner_id = learners[kind]
        await _record_usage(learner_id, tokens)
        response = await client.get(f"/v1/users/{learner_id}/usage")
        assert response.status_code == 200
        assert response.json() == {
            "learner_id": learner_id,
            "nickname": f"Usage test {kind}",
            "account_type": kind,
            "used_tokens": tokens,
            "remaining_tokens": expected_limit - tokens,
            "token_limit": expected_limit,
            "default_token_limit": expected_limit,
            "token_limit_override": None,
            "reset_at": None,
        }

    guest_id = learners["guest"]
    path = f"/v1/users/{guest_id}/usage"
    events = tables.learner_model_usage_events
    history_query = sa.select(events).where(events.c.learner_id == guest_id)
    async with get_engine().connect() as connection:
        prior_event = (await connection.execute(history_query)).one()

    changed = await client.put(
        f"{path}/limit", json={"token_limit": 15, "expected_limit_override": None}
    )
    assert changed.status_code == 200
    assert changed.json()["used_tokens"] == 17
    assert changed.json()["remaining_tokens"] == 0
    assert changed.json()["token_limit_override"] == 15
    with learner_usage_scope(guest_id), pytest.raises(LearnerBalanceInsufficientError):
        await ensure_model_usage_available(max_output_tokens=1)

    reset = await client.post(f"{path}/reset", json={"expected_reset_at": None})
    assert reset.status_code == 200
    assert reset.json()["used_tokens"] == 0
    assert reset.json()["remaining_tokens"] == 15
    assert reset.json()["reset_at"]
    with learner_usage_scope(guest_id):
        await ensure_model_usage_available(max_output_tokens=15)
    replayed = await client.post(f"{path}/reset", json={"expected_reset_at": None})
    assert replayed.status_code == 409
    async with get_engine().connect() as connection:
        assert (await connection.execute(history_query)).one() == prior_event

    await _record_usage(guest_id, 2)
    cleared = await client.put(
        f"{path}/limit", json={"token_limit": None, "expected_limit_override": 15}
    )
    assert cleared.status_code == 200
    assert cleared.json()["token_limit_override"] is None
    assert cleared.json()["token_limit"] == 50
    assert cleared.json()["used_tokens"] == 2
    assert cleared.json()["remaining_tokens"] == 48
    assert cleared.json()["reset_at"] == reset.json()["reset_at"]
    experience = await client.get(f"/v1/users/{learners['experience']}/usage")
    assert experience.json()["used_tokens"] == 9
    assert experience.json()["token_limit"] == 1000
    assert experience.json()["reset_at"] is None

    audit = tables.control_audit_events
    async with get_engine().connect() as connection:
        audit_rows = (
            await connection.execute(
                sa.select(audit.c.action, audit.c.actor, audit.c.affected_count)
                .where(audit.c.target_id == guest_id)
                .order_by(audit.c.created_at)
            )
        ).all()
    assert [tuple(row) for row in audit_rows] == [
        ("set_learner_token_limit", "local_operator", 1),
        ("reset_learner_usage", "local_operator", 1),
        ("clear_learner_token_limit", "local_operator", 1),
    ]


@pytest.mark.integration
@pytest.mark.asyncio
async def test_usage_writes_reject_stale_state_and_roll_back_with_audit(
    client: httpx2.AsyncClient, learners: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = f"/v1/users/{uuid4().hex}/usage"
    assert (await client.get(missing)).status_code == 404
    assert (
        await client.put(
            f"{missing}/limit", json={"token_limit": 81, "expected_limit_override": None}
        )
    ).status_code == 404
    assert (
        await client.post(f"{missing}/reset", json={"expected_reset_at": None})
    ).status_code == 404

    learner_id = learners["registered"]
    path = f"/v1/users/{learner_id}/usage"
    writes = await asyncio.gather(
        *(
            client.put(
                f"{path}/limit",
                json={"token_limit": limit, "expected_limit_override": None},
            )
            for limit in (81, 91)
        )
    )
    assert sorted(response.status_code for response in writes) == [200, 409]
    saved_limit = next(response.json()["token_limit"] for response in writes if response.is_success)

    resets = await asyncio.gather(
        *(client.post(f"{path}/reset", json={"expected_reset_at": None}) for _ in range(2))
    )
    assert sorted(response.status_code for response in resets) == [200, 409]
    saved_reset = next(response.json()["reset_at"] for response in resets if response.is_success)
    await _record_usage(learner_id, 2)

    audit_id = uuid4()
    audit = tables.control_audit_events
    async with get_engine().begin() as connection:
        await connection.execute(
            audit.insert().values(
                audit_event_id=audit_id.hex,
                actor="local_operator",
                action="fixture",
                target_id=learner_id,
                affected_count=0,
                created_at=datetime.now(UTC),
            )
        )
    monkeypatch.setattr(user_usage, "uuid4", lambda: audit_id)
    assert (
        await client.put(
            f"{path}/limit", json={"token_limit": None, "expected_limit_override": saved_limit}
        )
    ).status_code == 500
    assert (
        await client.post(f"{path}/reset", json={"expected_reset_at": saved_reset})
    ).status_code == 500
    after = (await client.get(path)).json()
    assert after["token_limit_override"] == saved_limit
    assert after["reset_at"] == saved_reset
    assert after["used_tokens"] == 2


@pytest.mark.integration
@pytest.mark.asyncio
async def test_usage_override_applies_to_provider_token_reservations(
    client: httpx2.AsyncClient, learners: dict[str, str]
) -> None:
    learner_id = learners["experience"]
    workflow_id, invocation_key = uuid4().hex, uuid4().hex
    workflow, ledger = tables.workflow_runs, tables.model_invocation_ledger
    path = f"/v1/users/{learner_id}/usage"
    now = datetime.now(UTC)
    try:
        async with get_engine().begin() as connection:
            await connection.execute(
                workflow.insert().values(
                    workflow_run_id=workflow_id,
                    learner_id=learner_id,
                    run_kind="vertical_slice",
                    workflow_version="test",
                    state="active",
                    checkpoint_id=workflow_id,
                    model_call_count=0,
                    cost_usd=0,
                    version=1,
                    calibration_fallback_approved=False,
                    difficulty_feedback_status="pending",
                    created_at=now,
                    updated_at=now,
                )
            )
            await connection.execute(
                ledger.insert().values(
                    invocation_key=invocation_key,
                    tool_name=INTENSIVE_MODULE_LEDGER,
                    workflow_run_id=workflow_id,
                    task_id=workflow_id,
                    request_hash=invocation_key,
                    status="pending",
                    created_at=now,
                    updated_at=now,
                )
            )
        limit_path = f"{path}/limit"
        assert (
            await client.put(limit_path, json={"token_limit": 5, "expected_limit_override": None})
        ).status_code == 200
        with learner_usage_scope(
            learner_id, workflow_run_id=workflow_id, invocation_key=invocation_key
        ):
            with pytest.raises(LearnerBalanceInsufficientError):
                await ensure_model_usage_available(max_output_tokens=6, reserve_module_tokens=True)
            assert (
                await client.put(limit_path, json={"token_limit": 10, "expected_limit_override": 5})
            ).status_code == 200
            await ensure_model_usage_available(max_output_tokens=6, reserve_module_tokens=True)
    finally:
        async with get_engine().begin() as connection:
            await connection.execute(
                ledger.delete().where(ledger.c.invocation_key == invocation_key)
            )
            await connection.execute(
                workflow.delete().where(workflow.c.workflow_run_id == workflow_id)
            )
