from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from kiro_api.auth import auth_attempts
from kiro_api.config import get_settings
from kiro_api.db import session_scope
from kiro_api.main import app
from kiro_api.models import AuthSession, PracticeWorkspace
from sqlalchemy import select, update


def browser():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def practice(seeded, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "practice")
    auth_attempts.attempts.clear()
    async with browser() as client:
        yield client
    auth_attempts.attempts.clear()


async def start(client, role="patient", language="en"):
    response = await client.post("/v1/auth/practice", json={"role": role, "language": language})
    assert response.status_code == 201, response.text
    account = response.json()
    client.headers["x-kiro-csrf"] = account["csrf_token"]
    return account


async def test_practice_separates_visitors_and_disables_regular_accounts(practice):
    options = (await practice.get("/v1/auth/options")).json()
    assert options == {"practice": True, "caregiver_signup": False, "demo_accounts": []}
    credentials = {"email": "nurse.aisha@demo.kiro", "password": "kiro-demo"}
    assert (await practice.post("/v1/auth/login", json=credentials)).status_code == 404
    assert (await practice.post("/v1/auth/demo", json=credentials)).status_code == 404
    signup = {"email": "guest@example.org", "display_name": "Guest", "password": "NotForLogin"}
    assert (await practice.post("/v1/auth/caregiver/signup", json=signup)).status_code == 404
    patient = await start(practice, language="zh")
    assert patient["preferred_language"] == "zh" and patient["practice_expires_at"]
    assert not {"manage_family", "read_aloud", "live_captions"}.intersection(patient["capabilities"])
    assert "respond_to_offers" in patient["capabilities"]
    assert not (await practice.get("/v1/companion")).json()["voice"]["available"]
    assert (await practice.post("/v1/family/invitations")).status_code == 404
    conversations = (await practice.get("/v1/conversations")).json()
    assert len(conversations) == 1
    async with browser() as stranger:
        nurse = await start(stranger, role="nurse")
        assert "live_captions" not in nurse["capabilities"]
        assert "manage_ai_provider" not in nurse["capabilities"]
        assert (await stranger.post("/v1/demo/clock", json={"mode": "real"})).status_code == 404
        assert (await stranger.get("/v1/conversations/" + conversations[0]["id"])).status_code == 404
        own = (await stranger.get("/v1/conversations")).json()
        assert len(own) == 1 and own[0]["id"] != conversations[0]["id"]


async def test_practice_switch_rotates_csrf_cookie_and_keeps_expiry(practice):
    patient = await start(practice)
    previous = practice.cookies.get("kiro_session")
    conversation = (await practice.get("/v1/conversations")).json()[0]["id"]
    switch = await practice.post("/v1/auth/practice/switch")
    assert switch.status_code == 200
    nurse = switch.json()
    assert nurse["role"] == "nurse" and nurse["id"] != patient["id"]
    assert nurse["practice_expires_at"] == patient["practice_expires_at"]
    assert (await practice.get("/v1/conversations")).json()[0]["id"] == conversation
    assert (await practice.post("/v1/auth/practice/switch")).status_code == 403
    async with browser() as stale:
        stale.cookies.set("kiro_session", previous)
        assert (await stale.get("/v1/me")).status_code == 401
    practice.headers["x-kiro-csrf"] = nurse["csrf_token"]
    assert (await practice.post("/v1/auth/practice/switch")).json()["id"] == patient["id"]


async def test_practice_join_is_single_use_under_contention(practice):
    patient = await start(practice, language="ms")
    code = (await practice.post("/v1/auth/practice/pair")).json()["code"]
    async with session_scope() as db:
        workspace = await db.scalar(select(PracticeWorkspace))
        assert code not in workspace.code_hash
    async with browser() as first, browser() as second:
        results = await asyncio.gather(*[
            client.post("/v1/auth/practice/join", json={"code": code.lower()}) for client in (first, second)
        ])
        assert sorted(result.status_code for result in results) == [200, 400]
        nurse = next(result.json() for result in results if result.status_code == 200)
        assert nurse["role"] == "nurse" and nurse["id"] == str(workspace.staff_user_id)
        assert nurse["practice_expires_at"] == patient["practice_expires_at"]


async def test_practice_expiry_and_capacity(practice, monkeypatch):
    monkeypatch.setattr(get_settings(), "practice_max_active", 1)
    await start(practice)
    assert (await practice.post("/v1/auth/practice", json={"role": "nurse"})).status_code == 503
    old = (await practice.post("/v1/auth/practice/pair")).json()["code"]
    code = (await practice.post("/v1/auth/practice/pair")).json()["code"]
    assert (await practice.post("/v1/auth/practice/join", json={"code": old})).status_code == 400
    past = datetime.now(UTC) - timedelta(seconds=1)
    async with session_scope() as db:
        await db.execute(update(PracticeWorkspace).values(expires_at=past))
        await db.execute(update(AuthSession).values(expires_at=past))
    assert (await practice.post("/v1/auth/practice/join", json={"code": code})).status_code == 400
    assert (await practice.post("/v1/auth/practice/switch")).status_code == 401
    await start(practice)


async def test_demo_accounts_gated_and_failed_logins_throttled(seeded, monkeypatch):
    async with browser() as client:
        credentials = {"email": "nurse.aisha@demo.kiro", "password": "kiro-demo"}
        response = await client.get("/v1/auth/options")
        assert len(response.json()["demo_accounts"]) == 8
        assert "password" not in response.text and "kiro-demo" not in response.text
        assert (await client.post("/v1/auth/demo", json=credentials)).status_code == 200
        assert (await client.post("/v1/auth/practice", json={"role": "patient"})).status_code == 404
        monkeypatch.setattr(get_settings(), "app_env", "production")
        auth_attempts.attempts.clear()
        assert (await client.get("/v1/me")).status_code == 401
        assert (await client.get("/v1/auth/options")).json()["demo_accounts"] == []
        assert (await client.post("/v1/auth/demo", json=credentials)).status_code == 404
        denied = await client.post("/v1/auth/login", json=credentials, headers={"origin": "https://wrong.example"})
        assert denied.status_code == 403
        for _ in range(10):
            assert (await client.post("/v1/auth/login", json=credentials)).status_code == 401
        assert (await client.post("/v1/auth/login", json=credentials)).status_code == 429
        auth_attempts.attempts.clear()
