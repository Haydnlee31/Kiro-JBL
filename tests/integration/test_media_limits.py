from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import mark_online
from kiro_api.config import get_settings
from kiro_api.db import session_scope
from kiro_api.domain.calls import expire_abandoned
from kiro_api.models import Call, CompanionSession, StaffAssignment, User
from kiro_api.rtc import AudioBudget, RTCHub, rtc_hub, ws_companion_voice
from sqlalchemy import delete, update


async def start_voice(login):
    patient = await login("lin")
    enabled = await patient.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True})
    assert enabled.status_code == 200
    data = (await patient.post("/v1/companion/sessions", {"mode": "voice"})).json()
    return uuid.UUID(data["session"]["id"]), data["media"]


async def expire_elsewhere(session_id):
    async with session_scope() as db:
        await db.execute(update(CompanionSession).where(CompanionSession.id == session_id)
                         .values(status="ended", ended_at=datetime.now(UTC)))


def test_audio_burst_frame_limits():
    assert not AudioBudget().accepts(bytes(12002))
    assert not AudioBudget().accepts(bytes(5))
    budget = AudioBudget()
    assert all(budget.accepts(bytes(12000)) for _ in range(20))
    assert not budget.accepts(bytes(12000))
    budget.updated -= 1.0
    assert budget.accepts(bytes(12000))


async def test_maintenance_retires_worker_expired_voice(login):
    session_id, media = await start_voice(login)
    hub = RTCHub()
    socket = AsyncMock()
    hub.companion[media["room"]] = {socket}
    await hub.retire_finished_calls()
    socket.close.assert_not_awaited()
    await expire_elsewhere(session_id)
    await hub.retire_finished_calls()
    socket.close.assert_awaited_once_with(code=1000, reason="room_closed")
    assert not hub.companion


async def test_worker_expiry_blocks_new_audio_before_next_maintenance(login, monkeypatch):
    session_id, media = await start_voice(login)
    provider = AsyncMock()
    monkeypatch.setattr("kiro_worker.asr.speech_recognizer", Mock(return_value=provider))
    socket = AsyncMock(headers={}, state=SimpleNamespace())

    async def incoming():
        await expire_elsewhere(session_id)
        return {"type": "websocket.receive", "bytes": b"\xff\x1f" * 2880}

    socket.receive.side_effect = incoming
    await ws_companion_voice(socket, session_id, media["token"])
    socket.accept.assert_awaited_once()
    socket.close.assert_awaited_once_with(code=4401, reason="session_ended")
    provider.begin.assert_not_awaited()
    provider.append.assert_not_awaited()
    provider.close.assert_awaited_once()
    assert socket not in rtc_hub.recognizers and socket not in rtc_hub.sessions
    assert media["room"] not in rtc_hub.companion


async def test_voice_exclusivity_and_process_capacity(login, monkeypatch):
    session_id, media = await start_voice(login)
    monkeypatch.setattr(get_settings(), "max_ai_streams", 1)
    existing = AsyncMock()
    assert rtc_hub.claim_recognizer(existing)
    try:
        busy = AsyncMock(headers={}, state=SimpleNamespace())
        await ws_companion_voice(busy, session_id, media["token"])
        busy.close.assert_awaited_once_with(code=1013, reason="voice_capacity")
        busy.accept.assert_not_awaited()
        rtc_hub.companion[media["room"]] = {existing}
        duplicate = AsyncMock(headers={}, state=SimpleNamespace())
        await ws_companion_voice(duplicate, session_id, media["token"])
        duplicate.close.assert_awaited_once_with(code=4409, reason="voice_in_use")
        duplicate.accept.assert_not_awaited()
    finally:
        rtc_hub.recognizers.discard(existing)
        rtc_hub.companion.pop(media["room"], None)


@pytest.mark.parametrize("disabled", [True, False])
async def test_staff_losing_access_ends_an_existing_call(login, disabled):
    patient, nurse = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conversation = (await patient.get("/v1/conversations")).json()[0]
    call = (await patient.post(f"/v1/conversations/{conversation['id']}/calls")).json()
    accepted = await nurse.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})
    assert accepted.status_code == 200
    staff_id = uuid.UUID(nurse.me["id"])
    async with session_scope() as db:
        assert await expire_abandoned(db) == 0
        if disabled:
            await db.execute(update(User).where(User.id == staff_id).values(disabled_at=datetime.now(UTC)))
        else:
            await db.execute(delete(StaffAssignment).where(StaffAssignment.staff_user_id == staff_id))
        assert await expire_abandoned(db) == 1
        ended = await db.get(Call, uuid.UUID(call["id"]))
        assert ended.status == "ended" and ended.end_reason == "access_revoked"
        assert await expire_abandoned(db) == 0
