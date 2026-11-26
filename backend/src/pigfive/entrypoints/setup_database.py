import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

from pigfive.agent.runtime.langgraph_runtime import open_postgres_checkpointer
from pigfive.settings import get_settings


async def setup_checkpoints() -> None:
    database_url = get_settings().database_url.get_secret_value()
    async with open_postgres_checkpointer(database_url, setup=True):
        pass


def run() -> None:
    config_path = Path(__file__).resolve().parents[1] / "database" / "alembic.ini"
    if not config_path.is_file():
        config_path = Path(__file__).resolve().parents[3] / "alembic.ini"
    command.upgrade(Config(str(config_path)), "head")
    asyncio.run(setup_checkpoints())


if __name__ == "__main__":
    run()
