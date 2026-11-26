from typing import Annotated

from fastapi import APIRouter, Header

from pigfive.agent.tools import ToolExecutor, runtime_registry
from pigfive.reading.content_catalog import LocalContentCatalog
from pigfive.reading.repository import VerticalSliceRepository

learner_router = APIRouter(prefix="/v1", tags=["vertical-slice"])

control_router = APIRouter(prefix="/v1", tags=["vertical-slice-control"])

repository = VerticalSliceRepository()

content_catalog = LocalContentCatalog()

tool_executor = ToolExecutor(runtime_registry)

IdempotencyKey = Annotated[
    str,
    Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
]
