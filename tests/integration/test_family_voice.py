"""Family voices must never cross family, consent-generation, or provider-mode boundaries."""

import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import Client
from kiro_api.ai import inworld
from kiro_api.config import get_settings
from kiro_api.core import AppError
from kiro_api.db import session_scope
from kiro_api.domain.family_voice import reconcile_voice_deletions
from kiro_api.models import FamilyVoiceDeletion
from sqlalchemy import select


@asynccontextmanager
async def caregiver(name):
    from kiro_api.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        r = await http.post(
            "/v1/auth/caregiver/signup",
            json={"display_name": name, "email": f"{name.lower()}@demo.kiro", "password": "family-demo-2026"},
        )
        assert r.status_code == 201, r.text
        yield Client(http, r.json())


def ok(r):
    assert r.is_success, r.text
    return r.json()


async def link_pair(patient, member):
    invite = ok(await patient.post("/v1/family/invitations"))
    link = ok(await member.post("/v1/family/invitations/accept", {"code": invite["code"]}))
    assert not any(link["grants"].values())
    link = ok(
        await patient.post(f"/v1/family/links/{link['id']}/confirm", {"expected_version": link["version"]})
    )
    agent = ok(await member.post(f"/v1/family/links/{link['id']}/agents", {"name": "Evening companion"}))
    return link, agent


async def latest(member, agent_id):
    return next(x for x in ok(await member.get("/v1/family"))["agents"] if x["id"] == agent_id)


async def test_a_pending_voice_preview_stops_when_the_shared_browser_changes_accounts(login, monkeypatch):
    patient = await login("lin")
    async with caregiver("Studio") as owner:
        _, agent = await link_pair(patient, owner)
        path = f"/v1/family/agents/{agent['id']}/voice"
        enrolled = await owner.post(path + "/enroll", {
            "use_fixture": True, "consent": True, "expected_version": agent["version"],
        })
        assert enrolled.status_code == 204
        started, resume = asyncio.Event(), asyncio.Event()

        async def delayed_preview(*_args):
            started.set()
            await asyncio.wait_for(resume.wait(), 4)
            return b"synthetic preview bytes"

        monkeypatch.setattr(inworld, "preview", delayed_preview)
        pending = asyncio.create_task(owner.post(path + "/preview"))
        try:
            await asyncio.wait_for(started.wait(), 3)
            switched = await owner.http.post("/v1/auth/login", json={
                "email": "caregiver.mei@demo.kiro", "password": "kiro-demo",
            })
            assert switched.is_success
        finally:
            resume.set()
        result = await pending
        assert result.status_code == 401 and result.json()["error"]["code"] == "unauthenticated"


async def test_fixture_enrollment_lifecycle_and_two_families(login):
    lin, tan = await login("lin"), await login("tan")
    async with caregiver("Mei") as mei, caregiver("Jun") as jun:
        _, agent = await link_pair(lin, mei)
        await link_pair(tan, jun)
        aid = agent["id"]
        path = f"/v1/family/agents/{aid}/voice"
        enroll = {
            "use_fixture": True,
            "consent": True,
            "language": "en",
            "expected_version": agent["version"],
        }
        assert (await mei.post(path + "/enroll", {**enroll, "consent": False})).status_code == 422
        for other in [jun, lin, tan]:
            assert (await other.post(path + "/enroll", enroll)).status_code == 404
        assert (await mei.post(path + "/enroll", enroll)).status_code == 204
        a = await latest(mei, aid)
        assert a["voice_status"] == "paused" and not a["patient_voice_consent"]
        assert (await mei.post(path + "/resume", {"expected_version": a["version"]})).status_code == 409
        assert (await jun.post(path + "/preview")).status_code == 404
        preview = await mei.post(path + "/preview")
        assert preview.headers["cache-control"] == "no-store" and preview.content.startswith(b"RIFF")
        assert (await mei.post(path + "/resume", {"expected_version": a["version"]})).status_code == 204
        a = await latest(mei, aid)
        assert a["voice_status"] == "ready" and not a["patient_voice_consent"]
        assert (await mei.post(path + "/pause", {"expected_version": a["version"]})).status_code == 204
        a = await latest(mei, aid)
        r = await mei.http.request(
            "DELETE",
            path,
            json={"expected_version": a["version"]},
            headers={"x-kiro-csrf": mei.me["csrf_token"]},
        )
        assert r.status_code == 204
        assert (await mei.post(path + "/preview")).status_code == 409
        await reconcile_voice_deletions()
        assert (await latest(mei, aid))["voice_status"] == "deleted"


async def test_missing_key_live_mode_leaves_text_available(login, monkeypatch):
    lin = await login("lin")
    async with caregiver("Irene") as member:
        link, a = await link_pair(lin, member)
        settings = get_settings()
        monkeypatch.setattr(settings, "ai_mode", "live")
        monkeypatch.setattr(settings, "inworld_api_key", "")
        assert ok(await member.get("/v1/family/voice-capabilities"))["mode"] == "unavailable"
        path = f"/v1/family/agents/{a['id']}/voice"
        assert (
            await member.post(path + "/enroll", {"consent": True, "expected_version": a["version"]})
        ).status_code == 503
        assert not inworld.family_voice("workspace__private", settings)
        req = {
            "mode": "text",
            "family_agent_id": a["id"],
            "acknowledge_ai": True,
            "expected_agent_version": a["version"],
            "expected_link_version": link["version"],
        }
        detail = ok(await lin.post("/v1/companion/sessions", req))
        assert detail["media"] is None and detail["session"]["mode"] == "text"


async def test_inworld_protocol_and_retry_after_failed_deletion(login, monkeypatch):
    lin = await login("lin")
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_mode", "live")
    monkeypatch.setattr(settings, "inworld_api_key", "test-only")
    requested = []
    delete_available = False

    def respond(request):
        import json

        requested.append(request.url.path)
        if request.url.path.endswith(":clone"):
            body = json.loads(request.content)
            assert body["displayName"].startswith("kiro-") and "test-only" not in str(body)
            assert body["languageCode"] == "en-US"
            return httpx.Response(200, json={"voice": {"voiceId": "workspace__private", "source": "IVC"}})
        if request.url.path.endswith(":stream"):
            body = json.loads(request.content)
            assert body["voiceId"] == "workspace__private" and body["audioConfig"]["audioEncoding"] == "PCM"
            return httpx.Response(
                200, content=b'{"result":{"audioContent":"AQI="}}\n{"result":{"audioContent":"AwQ="}}\n'
            )
        assert request.method == "DELETE" and request.url.path.endswith("/workspace__private")
        return httpx.Response(200 if delete_available else 503, json={})

    monkeypatch.setattr(
        inworld,
        "client",
        lambda _: httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="https://inworld.invalid"
        ),
    )
    async with caregiver("Wei") as member:
        _, a = await link_pair(lin, member)
        path = f"/v1/family/agents/{a['id']}/voice"
        sample = base64.b64encode(inworld.wav_bytes(b"\x00\x01" * 160000, 16000)).decode()
        assert (
            await member.post(
                path + "/enroll",
                {"consent": True, "expected_version": a["version"], "audio_wav_base64": sample},
            )
        ).status_code == 204
        del sample
        assert (await member.post(path + "/preview")).content.endswith(b"\x01\x02\x03\x04")
        a = await latest(member, a["id"])
        assert "workspace__private" not in str(a)
        r = await member.http.request(
            "DELETE",
            path,
            json={"expected_version": a["version"]},
            headers={"x-kiro-csrf": member.me["csrf_token"]},
        )
        assert r.status_code == 204
        await reconcile_voice_deletions()
        assert (await latest(member, a["id"]))["voice_status"] == "deleting"
        delete_available = True
        async with session_scope() as db:
            job = await db.scalar(select(FamilyVoiceDeletion).where(FamilyVoiceDeletion.status == "pending"))
            job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await reconcile_voice_deletions()
        assert (await latest(member, a["id"]))["voice_status"] == "deleted"
        assert requested.count("/voices/v1/voices:clone") == 1


def test_malformed_enrollment_samples_rejected():
    for value in [
        "!",
        base64.b64encode(b"RIFF").decode(),
        base64.b64encode(inworld.wav_bytes(b"\0\0")).decode(),
    ]:
        with pytest.raises(AppError):
            inworld.validated_wav(value)
