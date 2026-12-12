from __future__ import annotations

import asyncio
import logging
import sys
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from kiro_api import family_events, ws
from kiro_api.ai.insights import InsightsResult
from kiro_api.ai.routing import provider_key
from kiro_api.auth import auth_attempts
from kiro_api.config import Settings, get_settings, use_settings
from kiro_api.core import set_state
from kiro_api.db import session_scope, validate_database
from kiro_api.domain import insights
from kiro_api.main import app, create_app
from kiro_api.models import AuthSession, Conversation, Organization, Patient, User
from kiro_api.privacy import MAX_BODY, PrivateLogs
from kiro_api.retention import purge
from sqlalchemy import select, update
from sqlalchemy.engine import make_url


def production(**overrides):
    configuration = {
        "app_env": "production",
        "demo_controls_enabled": False,
        "web_origin": "https://clinic.example.org",
        "api_base_url": "https://api.example.org",
        "ws_public_url": "wss://api.example.org",
        "ai_mode": "live",
        "openai_api_key": "test-only",
        "ai_provider": "openai",
        "database_url": "postgresql://clinic:fixture-secret@db/clinic",
        "session_secret": "fictional-secret-for-testing-production-config-only",
    }
    return Settings(_env_file=None, **(configuration | overrides))


def client(target=app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=target), base_url="https://clinic.example.org")


@pytest.mark.parametrize("invalid", [
    {"web_origin": "http://localhost:3000"}, {"api_base_url": "https://api.example.org/path"},
    {"ws_public_url": "ws://api.example.org"}, {"extra_origins": "https://*.site.test"},
    {"session_secret": "dev-insecure-change-me"}, {"session_secret": "a" * 100},
    {"app_timezone": "Not/AZone"}, {"demo_controls_enabled": True}, {"audio_recording_enabled": True},
    {"ai_mode": "mock"}, {"openai_api_key": " "}, {"ai_provider": "gemini"},
    {"database_url": "postgresql://kiro:kiro@db/clinic"}, {"database_url": "postgresql://db/kiro_e2e"},
    {"database_url": "sqlite:///app.db"}, {"database_url": "not-a-url"},
])
def test_production_refuses_unsafe_configuration(invalid):
    with pytest.raises(RuntimeError):
        production(**invalid).validate_runtime()


def test_non_development_runtime_boundaries():
    production().validate_runtime()
    settings = Settings(_env_file=None, app_env="practice", demo_controls_enabled=False,
                        database_url="postgresql://localhost/kiro_practice_test")
    settings.validate_runtime()
    with pytest.raises(RuntimeError, match="credentials"):
        settings.model_copy(update={"openai_api_key": "fixture"}).validate_runtime()
    with pytest.raises(RuntimeError, match="separate"):
        settings.model_copy(update={"database_url": "postgresql+asyncpg://db/clinic"}).validate_runtime()
    with pytest.raises(RuntimeError, match="HTTPS"):
        settings.model_copy(update={"extra_origins": "http://other.example.org"}).validate_runtime()


async def test_deployed_services_reject_seeded_data(seeded):
    async with session_scope() as db:
        for environment in ("production", "practice"):
            settings = get_settings().model_copy(update={"app_env": environment})
            with use_settings(settings), pytest.raises(RuntimeError, match="database"):
                await validate_database(db)


async def test_production_hides_internal_routes_and_unverified_signup(seeded):
    with use_settings(production()):
        target = create_app()
        async with client(target) as browser:
            for path in ("/docs", "/redoc", "/openapi.json"):
                assert (await browser.get(path)).status_code == 404
            options = (await browser.get("/v1/auth/options")).json()
            assert options == {"practice": False, "caregiver_signup": False, "demo_accounts": []}
            payload = {"email": "new@example.org", "display_name": "New", "password": "test-password"}
            response = await browser.post("/v1/auth/caregiver/signup", json=payload)
            assert response.status_code == 404 and not response.cookies


async def test_auth_tickets_expire_and_disabled_users_lose_access(login):
    nurse = await login("aisha")
    assert datetime.fromisoformat(nurse.me["session_expires_at"]) > datetime.now(UTC)
    async with session_scope() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(nurse.me["id"])).values(disabled_at=datetime.now(UTC)))
    assert (await nurse.get("/v1/me")).status_code == 401
    assert (await nurse.post("/v1/events/ticket")).status_code == 401
    credentials = {"email": "nurse.aisha@demo.kiro", "password": "kiro-demo"}
    assert (await nurse.http.post("/v1/auth/login", json=credentials)).status_code == 401


async def test_unverified_caregiver_sessions_do_not_cross_to_production(seeded, monkeypatch):
    async with client() as browser:
        payload = {"email": "old@example.org", "display_name": "Old", "password": "test-password"}
        created = await browser.post("/v1/auth/caregiver/signup", json=payload)
        assert created.status_code == 201
        monkeypatch.setattr(get_settings(), "app_env", "production")
        auth_attempts.attempts.clear()
        assert (await browser.get("/v1/me")).status_code == 401
        assert (await browser.post("/v1/auth/login", json=payload)).status_code == 401


async def test_http_privacy_and_declared_or_streamed_request_limits():
    async def chunks():
        yield b" " * (MAX_BODY - 1)
        yield b"{}"

    async with client() as browser:
        for content in (b" " * (MAX_BODY + 1), chunks()):
            response = await browser.post("/v1/auth/login", content=content, headers={"content-type": "application/json"})
            assert response.status_code == 413
            assert response.json()["error"]["code"] == "payload_too_large"
        for result in [response, await browser.get("/v1/me"), await browser.get("/healthz")]:
            assert "no-store" in result.headers["cache-control"]
            assert result.headers["referrer-policy"] == "no-referrer"
            assert result.headers["x-content-type-options"] == "nosniff"


def test_production_logs_do_not_print_query_secrets_or_exception_values():
    try:
        raise RuntimeError("confidential details")
    except RuntimeError:
        record = logging.LogRecord("kiro", logging.ERROR, "", 1, "failed %s", ("/ws?token=secret",), sys.exc_info())
    assert PrivateLogs(development=False).filter(record)
    message = logging.Formatter().format(record)
    assert "RuntimeError" in message and "[redacted]" in message
    assert "confidential" not in message and "secret" not in message


def test_production_never_uses_simulated_calendar():
    assert production().effective_scheduling == "disabled"
    assert production(scheduling_provider="local").effective_scheduling == "local"
    practice = Settings(_env_file=None, app_env="practice", demo_controls_enabled=False)
    assert practice.effective_scheduling == "mock"
    assert practice.model_copy(update={"scheduling_provider": "local"}).effective_scheduling == "disabled"


def test_postgres_tls_mode_is_shared_by_orm_and_listeners():
    url = "postgres://test:encoded%40pass@db.internal:5432/clinic?sslmode=verify-full"
    normalized = make_url(Settings(database_url=url).database_url)
    assert normalized.drivername == "postgresql+asyncpg"
    assert normalized.password == "encoded@pass"
    assert dict(normalized.query) == {"ssl": "verify-full"}
    with pytest.raises(ValueError, match="single database TLS mode"):
        Settings(database_url=url + "&ssl=disable")


async def test_ready_requires_matching_recent_worker_heartbeat(seeded):
    stamp = datetime.now(UTC)
    good = {"at": stamp.isoformat(), "environment": "development", "ai_mode": "mock",
            "default_provider": "gemini", "scheduling": "mock"}
    async with app.router.lifespan_context(app), client() as browser:
        assert (await browser.get("/healthz")).status_code == 200
        assert (await browser.get("/readyz")).status_code == 503
        for mismatch in ({"at": (stamp - timedelta(minutes=1)).isoformat()}, {"at": "bad"},
                         {"environment": "practice"}, {"ai_mode": "live"}, {"default_provider": "openai"},
                         {"scheduling": "local"}, {}):
            async with session_scope() as db:
                await set_state(db, "worker_heartbeat", good | mismatch)
            response = await browser.get("/readyz")
            assert response.status_code == (503 if mismatch else 200)
            assert response.json() == {"ok": not mismatch}


async def test_listener_recovery_replays_clinic_and_refreshes_family(seeded):
    signal = asyncio.Event()
    account = uuid.uuid4()
    socket = AsyncMock()
    connection = ws.Conn(socket, SimpleNamespace(id=account, role="patient"), uuid.uuid4(), set())
    async with app.router.lifespan_context(app), client() as browser:
        ws.hub.conns.add(connection)
        family_events.hub.listeners[account].add(signal)
        try:
            async with session_scope() as db:
                await set_state(db, "worker_heartbeat", {
                    "at": datetime.now(UTC).isoformat(), "environment": "development",
                    "ai_mode": "mock", "default_provider": "gemini", "scheduling": "mock",
                })
            assert (await browser.get("/readyz")).status_code == 200
            ws.hub.listener.connection.terminate()
            family_events.hub.listener.connection.terminate()
            assert (await browser.get("/readyz")).status_code == 503
            async with asyncio.timeout(6):
                await signal.wait()
                while not socket.close.await_count:
                    await asyncio.sleep(0.02)
            socket.close.assert_awaited_once_with(code=4008)
            assert (await browser.get("/readyz")).status_code == 200
            signal.clear()
            await ws.hub.listener.connection.execute(
                "SELECT pg_notify($1, $2)", family_events.FAMILY_CHANNEL, str(account)
            )
            await asyncio.wait_for(signal.wait(), timeout=2)
        finally:
            ws.hub.conns.discard(connection)
            family_events.hub.listeners.pop(account, None)
    assert not ws.hub.listener.healthy
    assert not family_events.hub.listener.healthy


async def test_retention_removes_expired_sessions_only(login):
    patient, staff = await login("lin"), await login("aisha")
    user_id = uuid.UUID(patient.me["id"])
    async with session_scope() as db:
        await db.execute(update(AuthSession).where(AuthSession.user_id == user_id).values(expires_at=datetime.now(UTC)))
    await purge(dry_run=True)
    async with session_scope() as db:
        assert await db.scalar(select(AuthSession.id).where(AuthSession.user_id == user_id))
    await purge()
    async with session_scope() as db:
        assert not await db.scalar(select(AuthSession.id).where(AuthSession.user_id == user_id))
    assert (await staff.get("/v1/me")).status_code == 200


@pytest.mark.parametrize("mismatch", ["conversation", "patient"])
async def test_org_mismatch_hidden_from_list_detail_and_replay(login, mismatch):
    patient, staff = await login("lin"), await login("aisha")
    identity = (await patient.get("/v1/conversations")).json()[0]["id"]
    async with session_scope() as db:
        clinic = Organization(name="Other")
        db.add(clinic)
        await db.flush()
        conversation = await db.get(Conversation, uuid.UUID(identity))
        target = conversation if mismatch == "conversation" else await db.get(Patient, conversation.patient_id)
        target.org_id = clinic.id
    for actor in (patient, staff):
        assert identity not in [item["id"] for item in (await actor.get("/v1/conversations")).json()]
        assert (await actor.get(f"/v1/conversations/{identity}")).status_code == 404


async def test_background_notes_resolve_current_clinic_not_inherited_provider(seeded, monkeypatch):
    conversation_id = uuid.UUID(seeded["lin_conversation"])
    async with session_scope() as db:
        conversation = await db.get(Conversation, conversation_id)
        await set_state(db, provider_key(conversation.org_id), {"provider": "openai"})
    received = []

    async def generate(context, settings=None):
        received.append(settings.ai_provider)
        return InsightsResult("test", generator="offline")

    monkeypatch.setattr(insights, "generate_insights", generate)
    monkeypatch.setattr(get_settings(), "ai_mode", "live")
    await insights.regenerate(conversation_id, force=True)
    assert received == ["openai"]
