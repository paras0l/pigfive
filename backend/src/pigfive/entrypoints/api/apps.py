import re

import sqlalchemy as sa
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from pigfive.agent.runtime.model_errors import (
    LearnerBalanceInsufficientError,
    ProviderBalanceInsufficientError,
    WorkflowTokenBudgetExceededError,
)
from pigfive.agent.tools.learning_skill_routes import learning_skill_router
from pigfive.identity.auth_routes import auth_router
from pigfive.identity.learner_auth import resolve_request_identity
from pigfive.identity.learner_preference_routes import learner_preference_router
from pigfive.identity.learner_usage import (
    reset_learner_usage_context,
    set_learner_usage_context,
)
from pigfive.identity.learner_usage_routes import learner_usage_router
from pigfive.integrations.models.runtime_settings import model_settings_scope
from pigfive.integrations.obsidian.learning_asset_routes import (
    learning_asset_router,
    obsidian_sync_router,
)
from pigfive.learner_assessment.learner_routes import router as learner_assessment_router
from pigfive.materials.training_material_routes import training_material_router
from pigfive.persistence import tables
from pigfive.persistence.database import get_engine
from pigfive.progress.learner_history_routes import learner_history_router
from pigfive.progress.learner_profile_routes import learner_profile_router
from pigfive.public_errors import PublicErrorCode
from pigfive.reading.errors import DomainError
from pigfive.reading.repository import TaskNotFoundError
from pigfive.reading.routes import learner_router
from pigfive.reading.run_repository import RunNotFoundError
from pigfive.reading.run_routes import learner_run_router
from pigfive.settings import get_settings


def create_learner_app() -> FastAPI:
    learner = FastAPI(
        title="pigfive Learner API",
        version="0.1.0",
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    @learner.get("/v1/meta", tags=["meta"])
    async def learner_meta() -> dict[str, object]:
        return {
            "product": "pigfive",
            "learning_focus": "english_reading",
            "terminal": "desktop_web_only",
            "progress_evidence_policy": "delayed_independent_required_for_stable_claims",
        }

    @learner.middleware("http")
    async def authenticate_learner(request: Request, call_next):  # type: ignore[no-untyped-def]
        learner_path = _mounted_learner_path(request.url.path)
        if _is_public_learner_path(learner_path):
            return await call_next(request)
        identity = await resolve_request_identity(request)
        if identity is None:
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "authentication_required"},
            )
        if not await _identity_owns_resource(learner_path, identity.learner_id):
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={"detail": "resource_not_found"},
            )
        request.state.learner_identity = identity
        usage_context = set_learner_usage_context(identity.learner_id)
        try:
            async with model_settings_scope():
                return await call_next(request)
        finally:
            reset_learner_usage_context(usage_context)

    learner.include_router(auth_router)
    learner.include_router(learner_router)
    learner.include_router(learner_run_router)
    learner.include_router(learning_asset_router)
    learner.include_router(obsidian_sync_router)
    learner.include_router(training_material_router)
    learner.include_router(learner_profile_router)
    learner.include_router(learner_assessment_router)
    learner.include_router(learner_history_router)
    learner.include_router(learner_preference_router)
    learner.include_router(learner_usage_router)
    learner.include_router(learning_skill_router)
    _register_error_handlers(learner)
    return learner


def _is_public_learner_path(path: str) -> bool:
    return path in {"/v1/meta", "/docs", "/openapi.json"} or path.startswith(
        ("/v1/auth/", "/v1/obsidian-sync/", "/docs/")
    )


def _mounted_learner_path(path: str) -> str:
    return path.removeprefix("/learner")


async def _identity_owns_resource(path: str, learner_id: str) -> bool:
    # Static commands under /v1/runs own their target through the command
    # handler. Treating "personalized" as a workflow_run_id rejects every
    # generated-reading start before the route can verify material ownership.
    run_match = (
        None if path.startswith("/v1/runs/personalized/") else re.match(r"^/v1/runs/([^/]+)", path)
    )
    task_match = re.match(r"^/v1/tasks/([^/]+)", path)
    if run_match is None and task_match is None:
        return True
    async with get_engine().connect() as connection:
        if run_match is not None:
            owner = await connection.scalar(
                sa.select(tables.workflow_runs.c.learner_id).where(
                    tables.workflow_runs.c.workflow_run_id == run_match.group(1)
                )
            )
        else:
            assert task_match is not None
            owner = await connection.scalar(
                sa.select(tables.workflow_runs.c.learner_id)
                .select_from(
                    tables.learning_tasks.join(
                        tables.workflow_runs,
                        tables.workflow_runs.c.workflow_run_id
                        == tables.learning_tasks.c.workflow_run_id,
                    )
                )
                .where(tables.learning_tasks.c.task_id == task_match.group(1))
            )
    return owner == learner_id or (
        owner is None and get_settings().learner_identity_adapter == "synthetic"
    )


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProviderBalanceInsufficientError)
    async def provider_balance_insufficient(
        _: Request, exc: ProviderBalanceInsufficientError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "code": PublicErrorCode.MODEL_PROVIDER_BALANCE_INSUFFICIENT.value,
                "reason": "provider_balance_insufficient",
                "provider": exc.provider,
                "can_switch_model": True,
            },
        )

    @app.exception_handler(LearnerBalanceInsufficientError)
    async def learner_balance_insufficient(
        _: Request, exc: LearnerBalanceInsufficientError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            content={
                "code": PublicErrorCode.LEARNER_MODEL_BALANCE_INSUFFICIENT.value,
                "reason": "learner_usage_limit_exhausted",
                "can_switch_model": False,
                "token_limit": exc.token_limit,
                "used_tokens": exc.used_tokens,
            },
        )

    @app.exception_handler(WorkflowTokenBudgetExceededError)
    async def workflow_token_budget_exhausted(
        _: Request, exc: WorkflowTokenBudgetExceededError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={
                "code": PublicErrorCode.BUDGET_LIMIT_REACHED.value,
                "reason": "workflow_token_budget_exhausted",
                "token_limit": exc.token_limit,
                "used_tokens": exc.used_tokens,
                "requested_tokens": exc.requested_tokens,
            },
        )

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        status_code = (
            status.HTTP_409_CONFLICT
            if exc.code
            in {
                PublicErrorCode.SESSION_CONFLICT,
                PublicErrorCode.OBSIDIAN_CONNECTION_REQUIRED,
                PublicErrorCode.OBSIDIAN_CONTEXT_REQUIRED,
            }
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        return JSONResponse(
            status_code=status_code,
            content={
                "code": exc.code.value,
                "reason": exc.reason,
                "current_version": exc.current_version,
            },
        )

    @app.exception_handler(TaskNotFoundError)
    async def task_not_found(_: Request, exc: TaskNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"code": "TASK_NOT_FOUND", "task_id": exc.task_id},
        )

    @app.exception_handler(RunNotFoundError)
    async def run_not_found(_: Request, exc: RunNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "code": "RUN_NOT_FOUND",
                "workflow_run_id": exc.workflow_run_id,
            },
        )
