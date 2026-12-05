"""Exercise enrollment cancellation, provider reconciliation and reset without real provider traffic."""

import asyncio
import base64
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from kiro_api.ai import inworld
from kiro_api.ai.adapters import AIUnavailable
from kiro_api.config import get_settings
from kiro_api.db import session_scope
from kiro_api.domain.family_voice import reconcile_voice_deletions
from kiro_api.models import FamilyAgent, FamilyVoiceDeletion, Patient
from kiro_api.seed import reset_all
from sqlalchemy import select
from test_family_voice import caregiver, latest, link_pair, ok


def live_enrollment(agent, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_mode", "live")
    monkeypatch.setattr(settings, "inworld_api_key", "fake-no-provider-requests")
    return {
        "expected_version": agent["version"],
        "consent": True,
        "audio_wav_base64": base64.b64encode(inworld.wav_bytes(bytes(320000), 16000)).decode(),
    }


async def test_revoking_during_create_and_cleanup_never_restores_voice(login, monkeypatch):
    lin = await login("lin")
    creating, finish_create, looking, finish_lookup = [asyncio.Event() for _ in range(4)]
    deleted = []

    async def clone(*args):
        creating.set()
        await finish_create.wait()
        return "workspace__owned"

    async def remove(key, ident, settings):
        if ident is None:
            looking.set()
            await finish_lookup.wait()
            return False
        deleted.append(ident)
        return True

    monkeypatch.setattr(inworld, "clone_voice", clone)
    monkeypatch.setattr(inworld, "remove_clone", remove)
    async with caregiver("Race") as member:
        link, a = await link_pair(lin, member)
        url = f"/v1/family/agents/{a['id']}/voice/enroll"
        create = asyncio.create_task(member.post(url, live_enrollment(a, monkeypatch)))
        try:
            await asyncio.wait_for(creating.wait(), timeout=3)
            assert (
                await lin.post(f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]})
            ).is_success
            reconcile = asyncio.create_task(reconcile_voice_deletions())
            await asyncio.wait_for(looking.wait(), timeout=3)
            # The catalog lookup can be slow. A late creation callback must still be able to
            # acquire the agent lock and hand its exact ID to durable deletion immediately.
            finish_create.set()
            response = await asyncio.wait_for(create, timeout=3)
            assert response.status_code == 409 and response.json()["error"]["code"] == "enrollment_cancelled"
            finish_lookup.set()
            await reconcile
            await reconcile_voice_deletions()
            async with session_scope() as db:
                agent = await db.get(FamilyAgent, uuid.UUID(a["id"]))
                assert agent.voice_status == "deleted" and agent.provider_voice_id is None
                assert agent.patient_voice_consent is False
            assert deleted == ["workspace__owned"]
        finally:
            finish_create.set()
            finish_lookup.set()


async def test_ambiguous_create_keeps_cleanup_through_late_catalog_visibility_and_reset(login, monkeypatch):
    lin = await login("lin")
    visible = False
    key = ""
    seen = []

    async def lose_response(name, *args):
        nonlocal key
        key = name
        raise TimeoutError

    def catalog(request):
        params = request.url.params
        if request.method == "DELETE":
            seen.append(request.url.path)
            return httpx.Response(200, json={})
        assert request.method == "GET" and params["filter"] == 'source = "IVC" AND owned = "true"'
        if not visible:
            return httpx.Response(200, json={"voices": []})
        if not params.get("pageToken"):
            return httpx.Response(
                200,
                json={
                    "voices": [
                        {"displayName": "somebody-else", "source": "IVC", "voiceId": "workspace__not_ours"}
                    ],
                    "nextPageToken": "second",
                },
            )
        return httpx.Response(
            200,
            json={
                "voices": [
                    {"displayName": key, "source": "IVC", "owned": False, "voiceId": "external__other"},
                    {"displayName": key, "source": "IVC", "owned": True, "voiceId": "workspace__late"},
                ]
            },
        )

    monkeypatch.setattr(inworld, "clone_voice", lose_response)
    monkeypatch.setattr(
        inworld,
        "client",
        lambda _: httpx.AsyncClient(
            transport=httpx.MockTransport(catalog), base_url="https://fixture.invalid"
        ),
    )
    async with caregiver("Late") as member:
        _, a = await link_pair(lin, member)
        url = f"/v1/family/agents/{a['id']}/voice/enroll"
        response = await member.post(url, live_enrollment(a, monkeypatch))
        assert response.status_code == 503
        for _ in range(4):
            async with session_scope() as db:
                job = await db.scalar(
                    select(FamilyVoiceDeletion).where(FamilyVoiceDeletion.enrollment_key == key)
                )
                assert job.status == "pending"
                job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
            await reconcile_voice_deletions()
        with pytest.raises(RuntimeError, match="waiting for Inworld"):
            await reset_all()
        async with session_scope() as db:
            assert await db.scalar(select(Patient.id).limit(1))
            job = await db.scalar(
                select(FamilyVoiceDeletion).where(FamilyVoiceDeletion.enrollment_key == key)
            )
            assert job.status == "pending" and job.attempts >= 4
            job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        visible = True
        await reset_all()
        assert seen == ["/voices/v1/voices/workspace__late"]


async def test_definitive_create_rejection_allows_retry_without_phantom_clone(login, monkeypatch):
    lin = await login("lin")
    async with caregiver("Reject") as member:
        _, a = await link_pair(lin, member)
        payload = live_enrollment(a, monkeypatch)
        monkeypatch.setattr(
            inworld,
            "client",
            lambda _: httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(422, json={"detail": "sample text must stay private"})
                ),
                base_url="https://fixture.invalid",
            ),
        )
        response = await member.post(f"/v1/family/agents/{a['id']}/voice/enroll", payload)
        assert response.status_code == 503 and "stay private" not in response.text
        assert (await latest(member, a["id"]))["voice_status"] == "deleted"


async def test_inworld_without_asr_only_allows_owner_preview(login, monkeypatch):
    lin = await login("lin")
    async with caregiver("Quiet") as member:
        _, a = await link_pair(lin, member)
        live_enrollment(a, monkeypatch)
        monkeypatch.setattr(get_settings(), "gemini_api_key", "")
        assert ok(await member.get("/v1/family/voice-capabilities"))["mode"] == "live"
        assert ok(await lin.get("/v1/family/voice-capabilities"))["mode"] == "unavailable"


async def test_malformed_stream_and_imposter_voice_are_never_returned(monkeypatch):
    def client(response):
        return lambda _: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: response), base_url="https://fixture.invalid"
        )

    monkeypatch.setattr(
        inworld,
        "client",
        client(
            httpx.Response(
                200,
                json={
                    "voice": {
                        "voiceId": "workspace__not-ours",
                        "displayName": "another-enrollment",
                        "source": "IVC",
                    }
                },
            )
        ),
    )
    with pytest.raises(AIUnavailable):
        await inworld.clone_voice("kiro-this-enrollment", "sample", "en", get_settings())
    for bad in (b'{"result":{"usage":{}}}\n', b"[]\n", b'{"result":null}\n'):
        monkeypatch.setattr(inworld, "client", client(httpx.Response(200, content=bad)))
        with pytest.raises(AIUnavailable):
            async for _ in inworld.InworldVoice("workspace__our-voice", get_settings()).stream("hello", "en"):
                pytest.fail("unexpected PCM")
