from types import SimpleNamespace

import httpx2
import pytest
from pigfive.control import app as control_app
from pigfive.entrypoints.api.main import create_app
from pydantic import SecretStr

TOKEN = "test-control-token-0123456789abcd"


@pytest.mark.asyncio
async def test_control_routes_require_a_distinct_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        control_app, "get_settings", lambda: SimpleNamespace(control_token=SecretStr(TOKEN))
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        learner = await client.get("/learner/v1/meta")
        assert learner.status_code == 200
        assert (await client.get("/control/openapi.json")).status_code == 404

        denied = await client.get(
            "/control/v1/users", headers={"Cookie": f"pigfive_session={TOKEN}"}
        )
        assert denied.status_code == 401
        assert denied.headers["Cache-Control"] == "no-store"
        assert denied.headers["WWW-Authenticate"] == "Bearer"
        assert (await client.get("/control/v1/statistics")).status_code == 401
        assert (await client.get("/control/v1/jobs/material/test-job")).status_code == 401

        wrong_token = {"Authorization": f"Bearer {TOKEN}wrong"}
        denied = await client.post(
            "/control/v1/users/learner_example/revoke-sessions", headers=wrong_token
        )
        assert denied.status_code == 401
        denied = await client.put(
            "/control/v1/tools/example/policy", json={"enabled": True, "expected_version": 0}
        )
        assert denied.status_code == 401
        assert (
            await client.put(
                "/control/v1/agent/model", json={"provider": "ollama", "expected_version": 0}
            )
        ).status_code == 401
        assert (
            await client.post("/control/v1/agent/model/test", json={"expected_version": 0})
        ).status_code == 401

        authenticated = await client.get(
            "/control/v1/users?limit=0", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert authenticated.status_code == 422
        assert authenticated.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, SecretStr("short-key")])
async def test_control_routes_are_disabled_without_a_valid_key(
    monkeypatch: pytest.MonkeyPatch, token: SecretStr | None
) -> None:
    monkeypatch.setattr(control_app, "get_settings", lambda: SimpleNamespace(control_token=token))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        response = await client.get("/control/v1/overview")
        assert response.status_code == 503
        assert response.json()["detail"] == "control_not_configured"
        assert (await client.get("/learner/v1/meta")).status_code == 200
