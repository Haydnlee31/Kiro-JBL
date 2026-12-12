from __future__ import annotations

import base64
import hmac
import logging
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import jwt
import pytest
from conftest import mark_online
from kiro_api import livekit_media
from kiro_api.config import Settings, get_settings
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain.calls import expire_abandoned, expire_ringing, on_participant
from kiro_api.main import event_ticket_filter
from kiro_api.rtc import RTCHub, mint_media_token, verify_media_token, ws_call_assist, ws_rtc_signaling
from livekit import api
from pydantic import SecretStr, ValidationError

SECRET = "synthetic-livekit-signing-key-for-tests-only"
CONFIG = {
    "call_media_provider": "livekit",
    "livekit_url": "wss://voice.example.test",
    "livekit_api_key": "unit-test",
    "livekit_api_secret": SecretStr(SECRET),
    "livekit_token_ttl_s": 90,
}


@pytest.mark.parametrize("invalid", [
    {"call_media_provider": "automatic"}, {"livekit_api_key": ""}, {"livekit_api_secret": "short"},
    {"livekit_url": ""}, {"livekit_url": "https://voice.example.test"},
    {"livekit_url": "ws://voice.example.test"}, {"livekit_url": "wss://user:password@example.test"},
    {"livekit_url": "wss://voice.example.test/?token=secret"}, {"livekit_url": "wss://voice.example.test/path"},
    {"livekit_url": "ws://127.0.0.1:7880", "app_env": "production"}, {"livekit_token_ttl_s": 301},
])
def test_livekit_configuration_fails_closed(invalid):
    with pytest.raises((RuntimeError, ValidationError)):
        Settings(_env_file=None, **(CONFIG | invalid))


def test_media_credentials_redacted_without_breaking_access_log_format():
    args = ("client", "GET", f"/rtc?access_token={SECRET}&token={SECRET}", "1.1", 101)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 1, '%s - "%s %s HTTP/%s" %d', args, None)
    assert event_ticket_filter.filter(record)
    assert SECRET not in record.getMessage() and record.getMessage().count("[redacted]") == 2
    assert len(record.args) == 5


@pytest.fixture
def provider(monkeypatch):
    for key, value in CONFIG.items():
        monkeypatch.setattr(get_settings(), key, value)
    room = AsyncMock()
    room.create_room.side_effect = lambda request: api.Room(name=request.name, max_participants=2)
    client = SimpleNamespace(room=room)

    @asynccontextmanager
    async def fake_client():
        yield client

    monkeypatch.setattr(livekit_media, "_client", fake_client)
    return client


async def ringing(login):
    patient, nurse = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conversation = (await patient.get("/v1/conversations")).json()[0]
    call = (await patient.post(f"/v1/conversations/{conversation['id']}/calls")).json()
    assert call["status"] == "ringing"
    return patient, nurse, f"/v1/calls/{call['id']}", call["version"]


async def test_direct_default_ignores_livekit_credentials(login):
    patient, _, path, _ = await ringing(login)
    token = (await patient.post(path + "/media-token")).json()
    assert token["provider"] == "webrtc" and token["livekit"] is None
    assert token["ice_servers"] == []
    assert verify_media_token(token["token"])["room"] == token["room"]


@pytest.mark.parametrize("url", ["turn:secret:password@server:3478", "https://relay", "turn:relay:70000",
                                 "turn:relay:3478?transport=bad", "turn:", "stun:relay"])
def test_turn_rejects_invalid_origins(url):
    with pytest.raises(RuntimeError, match="Invalid TURN"):
        Settings(_env_file=None, webrtc_turn_urls=url, webrtc_turn_secret=SecretStr(SECRET))


async def test_turn_credentials_are_ephemeral_and_not_identifying(login, monkeypatch):
    patient, _, path, _ = await ringing(login)
    settings = get_settings()
    monkeypatch.setattr(settings, "webrtc_stun_urls", "stun:relay.example:3478")
    monkeypatch.setattr(settings, "webrtc_turn_urls", "turn:relay.example:3478,turns:relay.example:5349?transport=tcp")
    monkeypatch.setattr(settings, "webrtc_turn_secret", SecretStr(SECRET))
    response = await patient.post(path + "/media-token")
    assert SECRET not in response.text
    stun, turn = response.json()["ice_servers"]
    assert stun == {"urls": settings.stun_urls}
    assert turn["urls"] == settings.turn_urls
    username = turn["username"]
    assert patient.me["id"] not in username
    ttl = int(username.split(":")[0]) - int(time.time())
    assert settings.call_max_minutes * 60 <= ttl <= settings.call_max_minutes * 60 + 100
    assert base64.b64decode(turn["credential"]) == hmac.digest(SECRET.encode(), username.encode(), "sha1")
    second = (await patient.post(path + "/media-token")).json()["ice_servers"][1]
    assert username != second["username"]


async def test_logout_revokes_issued_and_open_media_sockets(login):
    patient, _, path, _ = await ringing(login)
    data = (await patient.post(path + "/media-token")).json()
    claims = verify_media_token(data["token"])
    assert not claims["name"]
    session_id = uuid.UUID(claims["metadata"]["session_id"])
    hub = RTCHub()
    connected = AsyncMock()
    hub.sessions[connected] = session_id
    await hub.close_revoked_sessions()
    connected.close.assert_not_awaited()
    hostile = AsyncMock(headers={"origin": "https://untrusted.example"})
    await ws_rtc_signaling(hostile, data["room"], data["token"])
    hostile.close.assert_awaited_once_with(code=4403)
    assert (await patient.post("/v1/auth/logout")).status_code == 200
    await hub.close_revoked_sessions()
    connected.close.assert_awaited_once_with(code=4401, reason="session_ended")
    for handler, target in ((ws_rtc_signaling, data["room"]), (ws_call_assist, uuid.UUID(path.split("/")[-1]))):
        socket = AsyncMock(headers={"origin": get_settings().web_origin})
        await handler(socket, target, data["token"])
        socket.close.assert_awaited_once_with(code=4403)
        socket.accept.assert_not_awaited()


async def test_signaling_rejects_companion_other_identity_and_closed_calls(login):
    patient, nurse, path, _ = await ringing(login)
    data = (await patient.post(path + "/media-token")).json()
    room, identity = data["room"], data["identity"]
    call_id = path.split("/")[-1]
    metadata = {"call_id": call_id, "role": "patient"}
    assert verify_media_token(mint_media_token(room, identity, "", metadata, 0)) is None
    companion = f"companion-{uuid.uuid4()}"
    for target, user, meta in (
        (companion, identity, {"companion_session_id": str(uuid.uuid4())}),
        (companion, identity, metadata),
        (room, f"user:{nurse.me['id']}", metadata),
        (room, f"user:{uuid.uuid4()}", metadata),
    ):
        socket = AsyncMock()
        await ws_rtc_signaling(socket, target, mint_media_token(target, user, "", meta, 120))
        socket.close.assert_awaited_once_with(code=4403)
        socket.accept.assert_not_awaited()
    assert (await patient.post(path + "/cancel")).status_code == 200
    for handler, target in ((ws_rtc_signaling, room), (ws_call_assist, uuid.UUID(call_id))):
        socket = AsyncMock()
        await handler(socket, target, data["token"])
        socket.close.assert_awaited_once()
        socket.accept.assert_not_awaited()


async def test_assist_retires_after_timeout_even_without_livekit_access(login, provider):
    patient, _, path, _ = await ringing(login)
    room = (await patient.post(path + "/media-token")).json()["room"]
    assert room.startswith("kiro-lk-")
    call_id = uuid.UUID(path.split("/")[-1])
    hub = RTCHub()
    connection = SimpleNamespace(ws=AsyncMock(), interp_task=Mock())
    hub.assist[call_id] = {patient.me["id"]: connection}
    await hub.retire_finished_calls()
    connection.ws.close.assert_not_awaited()
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "offset", "seconds": 60})
        assert await expire_ringing(db) == 1
    await hub.retire_finished_calls()
    connection.interp_task.cancel.assert_called_once()
    connection.ws.close.assert_awaited_once_with(code=1000, reason="call_ended")
    assert not hub.assist


async def test_only_participants_get_separate_short_lived_mic_tokens(login, provider):
    patient, nurse, path, version = await ringing(login)
    other = await login("chen")
    assert (await other.post(path + "/media-token")).status_code == 404
    assert (await nurse.post(path + "/media-token")).status_code == 409
    provider.room.create_room.assert_not_awaited()
    caller = await patient.post(path + "/media-token")
    assert caller.status_code == 200 and caller.headers["cache-control"] == "no-store"
    assert (await nurse.post(path + "/accept", {"expected_version": version})).status_code == 200
    callee = await nurse.post(path + "/media-token")
    room = caller.json()["room"]
    for response, actor, identity in ((caller, patient, "caller"), (callee, nurse, "callee")):
        data = response.json()
        assert data["provider"] == "livekit" and SECRET not in response.text
        assert data["room"] == room and data["url"] == get_settings().ws_public_url
        assert verify_media_token(data["token"])["identity"] == f"user:{actor.me['id']}"
        access = data["livekit"]
        assert access["identity"] == identity and access["url"] == CONFIG["livekit_url"]
        assert verify_media_token(access["token"]) is None
        claims = jwt.decode(access["token"], SECRET, algorithms=["HS256"], issuer="unit-test")
        assert claims["sub"] == identity and "metadata" not in claims and "name" not in claims
        assert 0 < claims["exp"] - time.time() <= data["expires_in_s"] == 90
        assert claims["video"] == {
            "roomJoin": True, "room": room, "canPublish": True, "canSubscribe": True,
            "canPublishSources": ["microphone"], "canPublishData": False, "canUpdateOwnMetadata": False,
        }
        socket = AsyncMock()
        await ws_rtc_signaling(socket, room, data["token"])
        socket.close.assert_awaited_once_with(code=4401)
        socket.accept.assert_not_awaited()
    request = provider.room.create_room.await_args.args[0]
    assert request.name == room and request.max_participants == 2
    assert request.departure_timeout >= get_settings().reconnect_grace_s


async def test_provider_failure_or_configuration_change_never_downgrades(login, provider, monkeypatch):
    patient, _, path, _ = await ringing(login)
    provider.room.create_room.side_effect = TimeoutError(SECRET)
    failed = await patient.post(path + "/media-token")
    assert failed.status_code == 503 and SECRET not in failed.text and "token" not in failed.text
    monkeypatch.setattr(get_settings(), "call_media_provider", "webrtc")
    assert (await patient.post(path + "/media-token")).status_code == 503


async def test_end_during_livekit_provisioning_does_not_issue_tokens(login, provider):
    patient, nurse, path, _ = await ringing(login)

    async def end_while_creating(request):
        assert (await nurse.post(path + "/end")).status_code == 200
        return api.Room(name=request.name, max_participants=2)

    provider.room.create_room.side_effect = end_while_creating
    denied = await patient.post(path + "/media-token")
    assert denied.status_code == 409 and "token" not in denied.text


async def test_only_active_livekit_humans_drive_state_and_reconnect(login, provider):
    patient, nurse, path, version = await ringing(login)
    room = (await patient.post(path + "/media-token")).json()["room"]
    await nurse.post(path + "/accept", {"expected_version": version})
    async with session_scope() as db:
        for actor in (patient, nurse):
            await on_participant(db, room, f"user:{actor.me['id']}", True)
    assert (await patient.get(path)).json()["status"] == "accepted"
    provider.room.list_rooms.return_value = api.ListRoomsResponse(rooms=[api.Room(name=room)])

    async def observe(*active):
        people = [api.ParticipantInfo(identity=name, state=api.ParticipantInfo.ACTIVE) for name in active]
        if "callee" not in active:
            people.append(api.ParticipantInfo(identity="callee", state=api.ParticipantInfo.JOINED))
        provider.room.list_participants.return_value = api.ListParticipantsResponse(participants=people)
        await livekit_media.reconcile(provider)
        return (await patient.get(path)).json()

    first = await observe("caller", "kiro-assist:bot")
    assert first["status"] == "accepted" and first["caller_in_room"] and not first["callee_in_room"]
    both = await observe("caller", "callee")
    assert both["status"] == "active" and both["active_at"]
    assert (await observe("caller", "callee"))["version"] == both["version"]
    provider.room.list_participants.side_effect = TimeoutError()
    await livekit_media.reconcile(provider)
    assert (await patient.get(path)).json()["status"] == "active"
    provider.room.list_participants.side_effect = None
    assert (await observe("caller"))["status"] == "reconnecting"
    resumed = await observe("caller", "callee")
    assert resumed["status"] == "active" and resumed["active_at"] == both["active_at"]
    await observe("caller")
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "offset", "seconds": 60})
        assert await expire_abandoned(db) == 1
    await livekit_media.reconcile(provider)
    provider.room.delete_room.assert_awaited_once_with(api.DeleteRoomRequest(room=room))
    assert (await nurse.post(path + "/media-token")).status_code == 409


async def test_missed_room_deletion_retries_without_touching_other_rooms(login, provider):
    patient, _, path, _ = await ringing(login)
    room = (await patient.post(path + "/media-token")).json()["room"]
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "offset", "seconds": 60})
        assert await expire_ringing(db) == 1
    provider.room.list_rooms.return_value = api.ListRoomsResponse(
        rooms=[api.Room(name=name) for name in (room, "kiro-lk-other-database", "another-app")],
    )
    provider.room.delete_room.side_effect = [TimeoutError(), None]
    await livekit_media.reconcile(provider)
    await livekit_media.reconcile(provider)
    assert [args.args[0].room for args in provider.room.delete_room.await_args_list] == [room, room]
    assert (await patient.get(path)).json()["status"] == "missed"
