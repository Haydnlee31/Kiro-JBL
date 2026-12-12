from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings
from .models import AppState, Appointment, Organization, Patient, PracticeWorkspace, User

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        url = get_settings().database_url
        connect_args: dict = {}
        # Supabase's Session pooler (:5432) caps at 15 clients; use Transaction pooler (:6543) for SQLAlchemy.
        if "pooler.supabase.com" in url:
            url = url.replace(":5432/", ":6543/")
            connect_args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}
        _engine = create_async_engine(
            url,
            pool_size=2,
            max_overflow=3,
            pool_pre_ping=True,
            hide_parameters=True,
            pool_recycle=300,
            connect_args=connect_args,
        )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def reset_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """One transaction. Commits on success, rolls back on error."""
    async with sessionmaker()() as s:
        async with s.begin():
            yield s


async def get_db() -> AsyncIterator[AsyncSession]:
    async with sessionmaker()() as s:
        yield s


async def validate_database(db: AsyncSession) -> None:
    environment = get_settings().app_env
    if environment == "development":
        return
    trial = User.email.ilike("%@practice.invalid")
    if environment == "practice":
        unowned = ~select(PracticeWorkspace.org_id).where(PracticeWorkspace.org_id == Organization.id).exists()
        if (await db.scalar(select(Organization.id).where(unowned).limit(1)) or
                await db.scalar(select(User.id).where(~trial).limit(1)) or
                await db.scalar(select(Patient.id).where(Patient.synthetic.is_(False)).limit(1))):
            raise RuntimeError("Practice cannot use a clinic or development database.")
    elif (await db.scalar(select(PracticeWorkspace.org_id).limit(1)) or
          await db.scalar(select(Appointment.id).where(Appointment.synthetic.is_(True)).limit(1)) or
          await db.scalar(select(User.id).where(or_(trial, User.email.ilike("%@demo.kiro"))).limit(1)) or
          await db.scalar(select(Patient.id).where(Patient.synthetic.is_(True)).limit(1))):
        raise RuntimeError("Production cannot use a practice or development database.")
    for key in ("clock", "faults", "seeded_demo"):
        row = await db.get(AppState, key)
        if row and row.value and (key != "clock" or row.value.get("mode") != "real"):
            raise RuntimeError("Development data or simulation controls remain in this database.")
