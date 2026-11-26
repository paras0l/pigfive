from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from pigfive.agent.runtime.observability import shutdown_observability
from pigfive.control.app import create_control_app
from pigfive.entrypoints.api.apps import create_learner_app
from pigfive.entrypoints.runtime import configure_observability
from pigfive.integrations.models.provider_admission import shutdown_provider_admission
from pigfive.persistence.database import dispose_engine, get_engine


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_observability()
    try:
        yield
    finally:
        shutdown_observability()
        shutdown_provider_admission()
        await dispose_engine()


def create_app() -> FastAPI:
    root = FastAPI(title="pigfive API", version="0.1.0", docs_url=None, lifespan=lifespan)

    @root.get("/health/live")
    async def live() -> dict[str, str]:
        return {"service": "pigfive-api", "status": "ok"}

    @root.get("/health/ready")
    async def ready() -> JSONResponse:
        try:
            async with get_engine().connect() as connection:
                await connection.execute(text("SELECT 1 FROM learners LIMIT 1"))
        except Exception:
            return JSONResponse(
                {"status": "not_ready"},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return JSONResponse({"service": "pigfive-api", "status": "ready"})

    root.mount("/learner", create_learner_app())
    root.mount("/control", create_control_app())
    return root


app = create_app()


def run() -> None:
    uvicorn.run("pigfive.entrypoints.api.main:app", host="127.0.0.1", port=8105)
