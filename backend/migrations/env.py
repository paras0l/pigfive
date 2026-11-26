import asyncio

import sqlalchemy as sa
from alembic import context
from pigfive.persistence.tables import metadata
from pigfive.settings import get_settings
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

_LANGGRAPH_TABLES = frozenset(
    {"checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes"}
)


def include_name(name: str | None, type_: str, _: object) -> bool:
    return type_ != "table" or name not in _LANGGRAPH_TABLES


def migrate(connection: sa.Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata, include_name=include_name)
    with context.begin_transaction():
        context.run_migrations()


async def migrate_online() -> None:
    engine = create_async_engine(
        get_settings().database_url.get_secret_value(), poolclass=pool.NullPool
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(migrate_online())
