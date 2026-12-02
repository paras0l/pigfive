import re
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from pigfive.control.agent import router as agent_router
from pigfive.control.mcp import router as mcp_router
from pigfive.control.model_config import router as model_config_router
from pigfive.control.operations import router as operations_router
from pigfive.control.statistics import router as statistics_router
from pigfive.control.user_usage import router as user_usage_router
from pigfive.learner_assessment.control_routes import router as assessment_pilot_router
from pigfive.settings import get_settings

_CONTROL_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")


async def require_control_token(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> None:
    configured = get_settings().control_token
    token = configured.get_secret_value() if configured else ""
    if not _CONTROL_TOKEN_PATTERN.fullmatch(token):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "control_not_configured")
    if credentials is None or not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "control_authentication_required",
            headers={"WWW-Authenticate": "Bearer"},
        )


def create_control_app() -> FastAPI:
    app = FastAPI(
        title="PigEnglish Control API",
        dependencies=[Depends(require_control_token)],
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def prevent_caching(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(operations_router)
    app.include_router(statistics_router)
    app.include_router(user_usage_router)
    app.include_router(agent_router)
    app.include_router(model_config_router)
    app.include_router(mcp_router)
    app.include_router(assessment_pilot_router)
    return app
