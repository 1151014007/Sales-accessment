import asyncio

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema

from app.core.config import get_settings
from app.core.db import Base
import app.models  # noqa: F401


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata,
                      include_schemas=True, version_table_schema="training",
                      include_name=lambda name, kind, parents: kind != "schema" or name == "training")
    with context.begin_transaction():
        context.run_migrations()


async def online():
    # 用户名为 training 时其隐式默认 schema 同名；反射会把它当作 None 而隐藏已有表。
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool, hide_parameters=True,
                                 connect_args={"server_settings": {"search_path": "public"}})
    async with engine.begin() as conn:
        await conn.execute(CreateSchema("training", if_not_exists=True))
        await conn.run_sync(migrate)
    await engine.dispose()


asyncio.run(online())
