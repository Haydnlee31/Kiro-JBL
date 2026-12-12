import asyncio
import os

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from kiro_api.config import async_database_url, get_settings
from kiro_api.models import Base

target_metadata = Base.metadata


def url() -> str:
    return async_database_url(os.environ.get("KIRO_MIGRATE_URL") or get_settings().database_url)


def do_run(conn):
    context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_online():
    u = url()
    connect_args = {}
    if "pooler.supabase.com" in u:
        u = u.replace(":5432/", ":6543/")
        connect_args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}
    eng = create_async_engine(u, connect_args=connect_args, hide_parameters=True)
    async with eng.connect() as conn:
        await conn.run_sync(do_run)
    await eng.dispose()


if context.is_offline_mode():
    context.configure(url=url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
