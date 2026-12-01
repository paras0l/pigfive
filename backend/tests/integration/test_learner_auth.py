import asyncio
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
import sqlalchemy as sa
from pigfive.identity import auth_routes
from pigfive.identity.learner_auth import EmailDeliveryError, new_id, utc_now
from pigfive.persistence import tables
from pigfive.persistence.database import dispose_engine, get_engine
from pigfive.settings import get_settings

pytestmark = pytest.mark.integration
AUTH = "/v1/auth"


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx2.AsyncClient]:
    url = os.environ.get("PIGFIVE_TEST_DATABASE_URL")
    if not url or not (sa.make_url(url).database or "").endswith("_test"):
        pytest.skip("requires PIGFIVE_TEST_DATABASE_URL pointing to a migrated *_test database")
    monkeypatch.setenv("PIGFIVE_DATABASE_URL", url)
    monkeypatch.setenv("PIGFIVE_ENV", "test")
    monkeypatch.setenv("PIGFIVE_LEARNER_IDENTITY_ADAPTER", "session")
    monkeypatch.setenv("PIGFIVE_EMAIL_DELIVERY_MODE", "smtp")
    monkeypatch.setenv("PIGFIVE_EMAIL_VERIFICATION_RESEND_SECONDS", "60")
    monkeypatch.setenv("PIGFIVE_KNOWLEDGE_VAULT_ADAPTER", "disabled")
    await dispose_engine()
    get_settings.cache_clear()
    from pigfive.entrypoints.api.apps import create_learner_app

    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=create_learner_app()), base_url="http://test"
        ) as auth_client:
            yield auth_client
    finally:
        await dispose_engine()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_email_delivery_failure_and_concurrent_resend(
    client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = {"email": f"delivery-{uuid4().hex}@example.test"}
    codes = iter(["123456", "234567", "345678", "456789"])
    monkeypatch.setattr(auth_routes, "generate_verification_code", lambda: next(codes))
    accepted: list[str] = []
    reject = True

    async def smtp_deliver(*, email: str, code: str) -> None:
        assert email == address["email"]
        if reject:
            raise EmailDeliveryError("test delivery failure")
        await asyncio.sleep(0)
        accepted.append(code)

    monkeypatch.setattr(auth_routes, "deliver_verification_code", smtp_deliver)
    failed = await client.post(f"{AUTH}/email-verifications", json=address)
    assert failed.status_code == 503
    assert failed.json()["detail"] == "verification_email_unavailable"

    reject = False
    responses = await asyncio.gather(
        client.post(f"{AUTH}/email-verifications", json=address),
        client.post(f"{AUTH}/email-verifications", json=address),
    )
    assert sorted(response.status_code for response in responses) == [202, 429]
    sent = next(response for response in responses if response.status_code == 202)
    limited = next(response for response in responses if response.status_code == 429)
    assert sent.json()["delivery_mode"] == "smtp"
    assert 0 < int(limited.headers["Retry-After"]) <= 60
    assert len(accepted) == 1

    challenges = tables.email_verification_challenges
    async with get_engine().begin() as connection:
        await connection.execute(
            challenges.update()
            .where(challenges.c.email == address["email"])
            .values(sent_at=utc_now() - timedelta(minutes=2))
        )
    assert (await client.post(f"{AUTH}/email-verifications", json=address)).status_code == 202
    assert len(accepted) == 2
    confirmed = await client.post(
        f"{AUTH}/email-verifications/confirm", json={**address, "code": accepted[-1]}
    )
    assert confirmed.status_code == 200
    stale = await client.post(
        f"{AUTH}/email-verifications/confirm", json={**address, "code": accepted[0]}
    )
    assert stale.status_code == 400


@pytest.mark.asyncio
async def test_password_set_only_after_email_binding_and_reuses_learner(
    client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = f"binding-{uuid4().hex}@example.test"
    password = "A test login passphrase"
    credentials = {"email": email, "password": password}
    suffix = uuid4().hex[:10].upper()
    invite = f"PIG-{suffix}"
    async with get_engine().begin() as connection:
        now = utc_now()
        await connection.execute(
            tables.learners.insert().values(
                learner_id=new_id("learner"),
                email=f"inviter-{uuid4().hex}@example.test",
                nickname="Inviter",
                invite_code=invite,
                account_type="registered",
                created_at=now,
                updated_at=now,
            )
        )

    delivered: dict[str, str] = {}

    async def capture_email(*, email: str, code: str) -> None:
        delivered[email] = code

    monkeypatch.setattr(auth_routes, "deliver_verification_code", capture_email)
    malformed = await client.put(f"{AUTH}/password", json={"password": password})
    assert malformed.status_code == 422
    assert password not in malformed.text
    assert (await client.put(f"{AUTH}/password", json=credentials)).status_code == 401

    guest = await client.post(f"{AUTH}/guest-login")
    assert guest.status_code == 201
    learner_id = guest.json()["learner_id"]
    assert (await client.put(f"{AUTH}/password", json=credentials)).status_code == 401
    assert (
        await client.post(f"{AUTH}/email-verifications", json={"email": email})
    ).status_code == 202
    confirmed = await client.post(
        f"{AUTH}/email-verifications/confirm", json={"email": email, "code": delivered[email]}
    )
    assert confirmed.status_code == 200
    proof = {"email": email, "verification_token": confirmed.json()["verification_token"]}
    unbound = await client.put(f"{AUTH}/password", json={**proof, "password": password})
    assert unbound.status_code == 404
    upgraded = await client.post(
        f"{AUTH}/upgrade-guest", json={**proof, "invite_code": f"BINN-{suffix}"}
    )
    assert upgraded.status_code == 200
    assert upgraded.json()["learner_id"] == learner_id
    assert upgraded.json()["invite_code"].startswith("PIG-")

    assert (await client.put(f"{AUTH}/password", json=credentials)).status_code == 204
    assert (await client.put(f"{AUTH}/password", json=credentials)).status_code == 409
    async with get_engine().connect() as connection:
        stored = await connection.scalar(
            sa.select(tables.learner_email_passwords.c.password_hash).where(
                tables.learner_email_passwords.c.email == email
            )
        )
    assert stored.startswith("scrypt-v1$")
    assert password not in stored

    assert (await client.post(f"{AUTH}/logout")).status_code == 204
    logged_in = await client.post(f"{AUTH}/password-login", json=credentials)
    assert logged_in.status_code == 200
    assert logged_in.json()["learner_id"] == learner_id
    assert "HttpOnly" in logged_in.headers["Set-Cookie"]

    second = await client.post(
        f"{AUTH}/register", json={**proof, "nickname": "Second account", "invite_code": invite}
    )
    assert second.status_code == 201
    assert second.json()["invite_code"].startswith("PIG-")
    second_id = second.json()["learner_id"]
    await client.post(f"{AUTH}/logout")
    selection = await client.post(f"{AUTH}/password-login", json=credentials)
    assert selection.status_code == 200
    assert "Set-Cookie" not in selection.headers
    assert {account["learner_id"] for account in selection.json()["accounts"]} == {
        learner_id,
        second_id,
    }
    token = selection.json()["login_token"]
    unauthorized = await client.put(
        f"{AUTH}/password", json={**credentials, "verification_token": token}
    )
    assert unauthorized.status_code == 401
    selected = await client.post(
        f"{AUTH}/password-login/complete",
        json={"email": email, "login_token": token, "learner_id": learner_id},
    )
    assert selected.json()["learner_id"] == learner_id
    await client.post(f"{AUTH}/logout")

    for _ in range(5):
        wrong = await client.post(
            f"{AUTH}/password-login", json={"email": email, "password": "Wrong test passphrase"}
        )
        assert wrong.status_code == 401
    assert (await client.post(f"{AUTH}/password-login", json=credentials)).status_code == 401
    reset = {**proof, "password": "A different test passphrase"}
    assert (await client.put(f"{AUTH}/password", json=reset)).status_code == 204
    stale = await client.post(
        f"{AUTH}/password-login/complete",
        json={"email": email, "login_token": token, "learner_id": learner_id},
    )
    assert stale.status_code == 401
    assert (await client.post(f"{AUTH}/password-login", json=credentials)).status_code == 401
    renewed = await client.post(
        f"{AUTH}/password-login", json={"email": email, "password": reset["password"]}
    )
    assert renewed.status_code == 200
