"""Integration test harness: real Postgres (separate kiro_test database), real transactions, mock AI by default."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST_DB = os.environ.get("KIRO_TEST_DB", "kiro_test")
if not re.fullmatch(r"kiro_test(?:_[a-z0-9_]{1,50})?", TEST_DB):
    raise RuntimeError("Use a disposable database named kiro_test or kiro_test_<suffix>")
BASE = "postgresql+asyncpg://kiro:kiro@localhost:5433"
os.environ["DATABASE_URL"] = f"{BASE}/{TEST_DB}"
os.environ["KIRO_IGNORE_DOTENV"] = "1"
os.environ["AI_MODE"] = "mock"
os.environ["AI_PROVIDER"] = "gemini"
os.environ["AI_PROVIDER_ADMIN_EMAILS"] = ""
os.environ["CALL_MEDIA_PROVIDER"] = "webrtc"
os.environ["OPENAI_API_KEY"] = os.environ["GEMINI_API_KEY"] = os.environ["GOOGLE_API_KEY"] = ""
os.environ["APP_ENV"] = "development"
os.environ["DEMO_CONTROLS_ENABLED"] = "true"
os.environ["SESSION_SECRET"] = "temporary-integration-tests-only-0000000000"
os.environ["TTS_ENABLED"] = "false"
os.environ["READBACKS_ENABLED"] = "false"
os.environ["INSIGHTS_DEBOUNCE_S"] = "0"  # Amendment B: tests drain background work deterministically
os.environ["INSIGHTS_MIN_INTERVAL_S"] = "0"
os.environ.setdefault("LIVEKIT_API_KEY", "test_key")
os.environ.setdefault("LIVEKIT_API_SECRET", "test_secret_test_secret_test_secret_x")

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from kiro_api import tasks  # noqa: E402
from kiro_api.ai import adapters  # noqa: E402
from kiro_api.core import set_state  # noqa: E402
from kiro_api.db import session_scope  # noqa: E402


def _ensure_db() -> None:
    import asyncio

    async def go():
        conn = await asyncpg.connect("postgresql://kiro:kiro@localhost:5433/kiro")
        exists = await conn.fetchval("select 1 from pg_database where datname=$1", TEST_DB)
        if not exists:
            await conn.execute(f"create database {TEST_DB}")
        await conn.close()

    asyncio.run(go())
    env = {**os.environ, "KIRO_MIGRATE_URL": os.environ["DATABASE_URL"]}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True,
                   capture_output=True)


_ensure_db()


@pytest_asyncio.fixture
async def seeded():
    from kiro_api.seed import reset_all, seed

    adapters.set_override(None)
    await reset_all()
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "real"})
        await set_state(db, "faults", {})
    ids = await seed()
    yield ids
    await tasks.drain()
    adapters.set_override(None)


class Client:
    def __init__(self, http: httpx.AsyncClient, me: dict):
        self.http, self.me = http, me

    async def get(self, path, **kw):
        return await self.http.get(path, **kw)

    async def post(self, path, json=None, **kw):
        return await self.http.post(path, json=json if json is not None else {}, headers={"x-kiro-csrf": self.me["csrf_token"]}, **kw)

    async def patch(self, path, json=None, **kw):
        return await self.http.patch(path, json=json or {}, headers={"x-kiro-csrf": self.me["csrf_token"]}, **kw)


@pytest_asyncio.fixture
async def login(seeded):
    from kiro_api.main import app

    clients: list[httpx.AsyncClient] = []

    async def _login(who: str) -> Client:
        email = {"siti": "patient.siti@demo.kiro", "lin": "patient.lin@demo.kiro", "tan": "patient.tan@demo.kiro", "aisha": "nurse.aisha@demo.kiro",
                 "ben": "nurse.ben@demo.kiro", "chen": "doctor.chen@demo.kiro"}[who]
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        clients.append(http)
        r = await http.post("/v1/auth/login", json={"email": email, "password": "kiro-demo"})
        assert r.status_code == 200, r.text
        return Client(http, r.json())

    yield _login
    for c in clients:
        await c.aclose()


async def allow_captions(call_id: str, patient: Client, staff: Client) -> None:
    for participant in (patient, staff):
        result = await participant.post(f"/v1/calls/{call_id}/transcription-consent", {"consent": True})
        assert result.status_code == 200, result.text


async def mark_online(user_email: str) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import update

    from kiro_api.models import User

    async with session_scope() as db:
        await db.execute(update(User).where(User.email == user_email).values(last_seen_at=datetime.now(UTC)))


@pytest.fixture
def drain():
    return tasks.drain
