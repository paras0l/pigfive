"""Read, change, and test the active model through the authenticated control API."""

from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import Executable

from pigfive.agent.runtime.model_errors import (
    ModelProviderRequestError,
    ProviderBalanceInsufficientError,
)
from pigfive.integrations.models.model_adapters import check_model_connection
from pigfive.integrations.models.runtime_settings import (
    MODEL_CONFIG_PROJECT,
    MODEL_FIELDS,
    MODEL_PROVIDERS,
    ModelConfig,
    ModelConfigIssue,
    ModelName,
    ModelSelection,
    model_config_issue,
    provider_key_configured,
    provider_model,
    read_model_config,
    resolve_model_settings,
)
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import Settings, get_settings

router = APIRouter(prefix="/v1/agent/model", tags=["control-model"])
_OPERATOR = "local_operator"


class ModelProviderView(BaseModel):
    provider: ModelSelection
    default_model: str | None
    api_key_configured: bool | None
    issue: ModelConfigIssue | None


class ModelConfigView(ModelConfig):
    active_model: str | None
    issue: ModelConfigIssue | None
    providers: list[ModelProviderView]


class ModelConfigVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(strict=True, ge=0, lt=2_147_483_647)]


class ModelConfigUpdate(ModelConfigVersion):
    provider: ModelSelection
    model: ModelName | None = None


class ModelConnectionTest(BaseModel):
    ok: bool
    reason: str | None
    provider: str
    model: str | None
    elapsed_ms: int


def model_config_view(settings: Settings, config: ModelConfig, active: Settings) -> ModelConfigView:
    return ModelConfigView(
        provider=config.provider,
        model=config.model,
        version=config.version,
        active_model=provider_model(active, active.model_adapter),
        issue=model_config_issue(settings, config.provider),
        providers=[
            ModelProviderView(
                provider=provider,
                default_model=provider_model(settings, provider),
                api_key_configured=provider_key_configured(settings, provider),
                issue=model_config_issue(settings, provider),
            )
            for provider in MODEL_PROVIDERS
        ],
    )


@router.put("")
async def update_model_config(update: ModelConfigUpdate) -> ModelConfigView:
    settings = get_settings.environment()
    issue = model_config_issue(settings, update.provider)
    if issue:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, issue)
    if update.model is not None and update.provider not in MODEL_FIELDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "model_name_not_applicable")

    config = ModelConfig(
        provider=update.provider, model=update.model, version=update.expected_version + 1
    )
    table = tables.control_model_configs
    values = config.model_dump()
    statement: Executable
    if update.expected_version == 0:
        statement = (
            pg_insert(table)
            .values(project_key=MODEL_CONFIG_PROJECT, **values)
            .on_conflict_do_nothing(index_elements=[table.c.project_key])
            .returning(table.c.version)
        )
    else:
        statement = (
            table.update()
            .where(
                table.c.project_key == MODEL_CONFIG_PROJECT,
                table.c.version == update.expected_version,
            )
            .values(**values)
            .returning(table.c.version)
        )
    async with get_engine().begin() as connection:
        if await connection.scalar(statement) is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "model_config_version_conflict")
        await connection.execute(
            tables.control_audit_events.insert().values(
                audit_event_id=f"control_audit_{uuid4().hex}",
                actor=_OPERATOR,
                action="update_model_config",
                target_id=config.provider,
                affected_count=1,
                created_at=datetime.now(UTC),
            )
        )
    return model_config_view(settings, config, resolve_model_settings(settings, config))


def _provider_error_reason(error: ModelProviderRequestError) -> str:
    if error.http_status in (401, 403):
        return "provider_authentication_failed"
    if error.http_status == 404:
        return "provider_model_unavailable"
    return error.reason_code


async def _test_model(settings: Settings) -> str | None:
    if settings.model_adapter == "deterministic_fixture" or not settings.enable_remote_model_calls:
        return "model_connection_unavailable"
    if settings.model_adapter == "deepseek" and not settings.deepseek_api_key:
        return "api_key_required"
    if settings.model_adapter == "longcat" and not settings.longcat_api_key:
        return "api_key_required"
    try:
        return None if await check_model_connection(settings) else "model_response_unexpected"
    except ModelProviderRequestError as error:
        return _provider_error_reason(error)
    except ProviderBalanceInsufficientError:
        return "provider_balance_insufficient"
    except TimeoutError:
        return "provider_timeout"


@router.post("/test")
async def test_model_connection(request: ModelConfigVersion) -> ModelConnectionTest:
    base = get_settings.environment()
    async with get_engine().connect() as connection:
        config = await read_model_config(connection)
    if config.version != request.expected_version:
        raise HTTPException(status.HTTP_409_CONFLICT, "model_config_version_conflict")

    started = perf_counter()
    settings = resolve_model_settings(base, config)
    reason = model_config_issue(base, config.provider) or await _test_model(settings)
    result = ModelConnectionTest(
        ok=reason is None,
        reason=reason,
        provider=settings.model_adapter,
        model=provider_model(settings, settings.model_adapter),
        elapsed_ms=round((perf_counter() - started) * 1000),
    )
    async with get_engine().begin() as connection:
        await connection.execute(
            tables.control_audit_events.insert().values(
                audit_event_id=f"control_audit_{uuid4().hex}",
                actor=_OPERATOR,
                action="test_model_succeeded" if result.ok else "test_model_failed",
                target_id=settings.model_adapter,
                affected_count=int(result.ok),
                created_at=datetime.now(UTC),
            )
        )
    return result
