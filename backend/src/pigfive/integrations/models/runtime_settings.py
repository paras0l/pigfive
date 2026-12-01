"""Resolve the shared cockpit model selection for new requests and jobs."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal, get_args

import sqlalchemy as sa
from pydantic import BaseModel, StringConstraints
from sqlalchemy.ext.asyncio import AsyncConnection

from pigfive.persistence.database import get_engine
from pigfive.persistence.governance_tables import control_model_configs
from pigfive.settings import Settings, get_settings

MODEL_CONFIG_PROJECT = "pigfive"
ModelSelection = Literal["environment", "deterministic_fixture", "ollama", "deepseek", "longcat"]
ModelName = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=160, pattern=r"^[\x21-\x7E]+$")
]
ModelConfigIssue = Literal["api_key_required", "remote_model_calls_disabled", "fixture_disabled"]
MODEL_PROVIDERS = get_args(ModelSelection)
MODEL_FIELDS = {
    "ollama": "ollama_chat_model",
    "deepseek": "deepseek_chat_model",
    "longcat": "longcat_chat_model",
}


class ModelConfig(BaseModel):
    provider: ModelSelection = "environment"
    model: ModelName | None = None
    version: int = 0


def provider_model(settings: Settings, provider: str) -> str | None:
    field = MODEL_FIELDS.get(provider)
    return str(getattr(settings, field)) if field else None


def provider_key_configured(settings: Settings, provider: ModelSelection) -> bool | None:
    if provider == "deepseek":
        return bool(settings.deepseek_api_key)
    if provider == "longcat":
        return bool(settings.longcat_api_key)
    return None


def model_config_issue(settings: Settings, provider: ModelSelection) -> ModelConfigIssue | None:
    if provider == "environment":
        return None
    if provider == "deterministic_fixture":
        return "fixture_disabled" if settings.env == "production" else None
    if settings.remote_model_calls_blocked:
        return "remote_model_calls_disabled"
    if provider_key_configured(settings, provider) is False:
        return "api_key_required"
    return None


def resolve_model_settings(settings: Settings, config: ModelConfig) -> Settings:
    if config.provider == "environment" or model_config_issue(settings, config.provider):
        return settings
    overrides: dict[str, object] = {
        "model_adapter": config.provider,
        "enable_remote_model_calls": config.provider != "deterministic_fixture",
        "model_operation_overrides": {},
    }
    field = MODEL_FIELDS.get(config.provider)
    if field and config.model is not None:
        overrides[field] = config.model
    return settings.model_copy(update=overrides)


async def read_model_config(connection: AsyncConnection) -> ModelConfig:
    table = control_model_configs
    row = (
        (
            await connection.execute(
                sa.select(table.c.provider, table.c.model, table.c.version).where(
                    table.c.project_key == MODEL_CONFIG_PROJECT
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    return ModelConfig.model_validate(row) if row else ModelConfig()


async def load_model_settings(connection: AsyncConnection) -> Settings:
    return resolve_model_settings(get_settings.environment(), await read_model_config(connection))


@asynccontextmanager
async def model_settings_scope() -> AsyncIterator[None]:
    async with get_engine().connect() as connection:
        settings = await load_model_settings(connection)
    # Adapters created later in this request/job share the same settings snapshot.
    with get_settings.scoped(settings):
        yield
