"""Agent configuration and operational records for the developer cockpit."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import uuid4

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import Executable

from pigfive.agent.skills.catalog import build_learning_skill_registry
from pigfive.agent.skills.prompts import DEFAULT_PROMPT_REGISTRY
from pigfive.agent.tools import runtime_registry
from pigfive.agent.tools.level_assessment_tools import measurement_registry
from pigfive.control.model_config import ModelConfigView, model_config_view
from pigfive.integrations.markmap_mcp import MARKMAP_POLICY_KEY
from pigfive.integrations.models.runtime_settings import read_model_config, resolve_model_settings
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.settings import get_settings

router = APIRouter(tags=["control-agent"])

_PROJECT_KEY = "pigfive"
_OPERATOR = "local_operator"
# Both registries execute through ToolExecutor with SqlAlchemyToolPolicyPort.
_TOOL_SPECS = {spec.name: spec for spec in (*runtime_registry.list(), *measurement_registry.list())}
SKILL_CATALOG = build_learning_skill_registry(runtime_registry).catalog()


class ToolPolicyView(BaseModel):
    enabled: bool
    policy_version: int


class ToolView(ToolPolicyView):
    name: str
    version: str
    kind: str
    risk_level: str
    required_permission_scopes: tuple[str, ...]


class PromptView(BaseModel):
    prompt_id: str
    prompt_version: str
    owner: str
    purpose: str
    variables: tuple[str, ...]
    source: Literal["code", "database"]


class SkillView(BaseModel):
    skill_id: str
    version: str
    name: str
    description: str
    applicable_stages: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    evidence_status: str


class LangfuseLinks(BaseModel):
    langfuse_dashboard_url: str | None = None
    langfuse_traces_url: str | None = None


class AgentView(LangfuseLinks):
    model_adapter: str
    language_model: ModelConfigView
    remote_model_calls: bool
    langfuse_enabled: bool
    assessment_execution_mode: str
    tools: list[ToolView]
    prompts: list[PromptView]
    skills: list[SkillView]


class ToolPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: Annotated[bool, Field(strict=True)]
    expected_version: Annotated[int, Field(strict=True, ge=0, lt=2_147_483_647)]


class InvocationView(BaseModel):
    id: str
    name: str
    status: str | None = None
    workflow_run_id: str | None = None
    created_at: datetime
    provider: str | None = None
    model: str | None = None
    total_tokens: int | None = None
    cost_usd: Decimal | None = None
    actor_type: str | None = None
    target_id: str | None = None


class InvocationPage(LangfuseLinks):
    items: list[InvocationView]
    offset: int
    limit: int
    total: int


@router.get("/v1/agent")
async def agent() -> AgentView:
    environment = get_settings()
    policies = tables.control_tool_policies.c
    prompts = tables.control_prompts.c
    async with get_engine().connect() as connection:
        model_config = await read_model_config(connection)
        tool_rows = (
            await connection.execute(
                sa.select(policies.tool_name, policies.enabled, policies.version).where(
                    policies.project_key == _PROJECT_KEY, policies.tool_name.in_(_TOOL_SPECS)
                )
            )
        ).mappings()
        tool_overrides = {row["tool_name"]: row for row in tool_rows}
        prompt_rows = (
            await connection.execute(
                sa.select(
                    prompts.prompt_id,
                    prompts.prompt_version,
                    prompts.owner,
                    prompts.purpose,
                    prompts.variables,
                ).where(prompts.project_key == _PROJECT_KEY, prompts.status == "active")
            )
        ).mappings()
        active_prompts = {row["prompt_id"]: row for row in prompt_rows}

    tool_views = []
    for spec in sorted(_TOOL_SPECS.values(), key=lambda item: item.name):
        override = tool_overrides.get(spec.name)
        tool_views.append(
            ToolView(
                name=spec.name,
                version=spec.version,
                kind=spec.kind,
                risk_level=spec.risk_level,
                enabled=override["enabled"] if override else True,
                policy_version=override["version"] if override else 0,
                required_permission_scopes=tuple(sorted(spec.required_permission_scopes)),
            )
        )
    prompt_views = []
    for definition in sorted(DEFAULT_PROMPT_REGISTRY.list(), key=lambda item: item.prompt_id):
        active = active_prompts.get(definition.prompt_id)
        if active is None:
            prompt_views.append(
                PromptView(
                    prompt_id=definition.prompt_id,
                    prompt_version=definition.prompt_version,
                    owner=definition.owner,
                    purpose=definition.purpose,
                    variables=definition.variables,
                    source="code",
                )
            )
        else:
            prompt_views.append(PromptView.model_validate({**active, "source": "database"}))

    settings = resolve_model_settings(environment, model_config)
    return AgentView(
        model_adapter=settings.model_adapter,
        language_model=model_config_view(environment, model_config, settings),
        remote_model_calls=bool(settings.enable_remote_model_calls),
        langfuse_enabled=settings.langfuse_configured,
        langfuse_dashboard_url=settings.langfuse_dashboard_url,
        langfuse_traces_url=settings.langfuse_traces_url,
        assessment_execution_mode=settings.level_assessment_execution_mode,
        tools=tool_views,
        prompts=prompt_views,
        skills=[SkillView.model_validate(skill.model_dump()) for skill in SKILL_CATALOG],
    )


@router.put("/v1/tools/{tool_name}/policy")
async def update_tool_policy(tool_name: str, update: ToolPolicyUpdate) -> ToolPolicyView:
    if tool_name not in _TOOL_SPECS and tool_name != MARKMAP_POLICY_KEY:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tool_not_registered")
    table = tables.control_tool_policies
    now = datetime.now(UTC)
    policy_version = update.expected_version + 1
    values = {
        "enabled": update.enabled,
        "version": policy_version,
        "updated_by_role": _OPERATOR,
        "updated_at": now,
    }
    statement: Executable
    if update.expected_version == 0:
        statement = (
            pg_insert(table)
            .values(project_key=_PROJECT_KEY, tool_name=tool_name, created_at=now, **values)
            .on_conflict_do_nothing(index_elements=[table.c.project_key, table.c.tool_name])
            .returning(table.c.version)
        )
    else:
        statement = (
            table.update()
            .where(
                table.c.project_key == _PROJECT_KEY,
                table.c.tool_name == tool_name,
                table.c.version == update.expected_version,
            )
            .values(**values)
            .returning(table.c.version)
        )

    async with get_engine().begin() as connection:
        if await connection.scalar(statement) is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "tool_policy_version_conflict")
        await connection.execute(
            tables.control_audit_events.insert().values(
                audit_event_id=f"control_audit_{uuid4().hex}",
                actor=_OPERATOR,
                action="enable_tool" if update.enabled else "disable_tool",
                target_id=tool_name,
                affected_count=1,
                created_at=now,
            )
        )
    return ToolPolicyView(enabled=update.enabled, policy_version=policy_version)


def _model_invocations() -> sa.Select[Any]:
    usage = tables.learner_model_usage_events.c
    return sa.select(
        usage.event_id.label("id"),
        usage.operation.label("name"),
        usage.counting_method.label("status"),
        usage.workflow_run_id,
        usage.occurred_at.label("created_at"),
        usage.provider,
        usage.model,
        usage.total_tokens,
        usage.cost_usd,
    )


def _tool_invocations() -> sa.Select[Any]:
    tools = tables.tool_usage_ledger.c
    return sa.select(
        tools.invocation_key.label("id"),
        tools.tool_name.label("name"),
        tools.workflow_run_id,
        tools.created_at,
    )


def _audit_entries() -> sa.CompoundSelect[Any]:
    runtime = tables.audit_events.c
    control = tables.control_audit_events.c
    return sa.union_all(
        sa.select(
            runtime.audit_event_id.label("id"),
            runtime.action.label("name"),
            runtime.reason_code.label("status"),
            runtime.workflow_run_id,
            runtime.created_at,
            runtime.actor_type,
            sa.type_coerce(sa.null(), sa.String()).label("target_id"),
        ),
        sa.select(
            control.audit_event_id,
            control.action,
            sa.literal("succeeded"),
            sa.type_coerce(sa.null(), sa.String()),
            control.created_at,
            control.actor,
            control.target_id,
        ),
    )


@router.get("/v1/invocations")
async def invocations(
    kind: Literal["model", "tool", "audit"] = "model",
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> InvocationPage:
    match kind:
        case "model":
            entry = _model_invocations().subquery()
        case "tool":
            entry = _tool_invocations().subquery()
        case "audit":
            entry = _audit_entries().subquery()

    async with get_engine().connect() as connection:
        total = await connection.scalar(sa.select(sa.func.count()).select_from(entry))
        rows = (
            await connection.execute(
                sa.select(entry)
                .order_by(entry.c.created_at.desc(), entry.c.id.desc())
                .offset(offset)
                .limit(limit)
            )
        ).mappings()
        items = [InvocationView.model_validate(row) for row in rows]
    settings = get_settings()
    return InvocationPage(
        items=items,
        offset=offset,
        limit=limit,
        total=total or 0,
        langfuse_dashboard_url=settings.langfuse_dashboard_url if kind == "model" else None,
        langfuse_traces_url=settings.langfuse_traces_url if kind == "model" else None,
    )
