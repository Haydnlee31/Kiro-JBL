"""C02, C03, L05, call lifecycle, W01 reconnect/replay over a real WebSocket."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import mark_online
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain.calls import expire_ringing, on_participant


def test_connection_logs_redact_event_tickets():
    import logging

    from kiro_api.main import event_ticket_filter

    for path in ("/v1/events?ticket=synthetic.ticket", "/v1/family/events?other=1&ticket=synthetic.ticket"):
        record = logging.makeLogRecord({"msg": 'WebSocket %s [accepted]', "args": (path,)})
        assert event_ticket_filter.filter(record)
        assert "ticket=[redacted]" in record.getMessage() and "synthetic.ticket" not in record.getMessage()


async def _conv(c):
    return (await c.get("/v1/conversations")).json()[0]


async def test_C02_offline_nurse_gives_missed_not_fake_connection(login):
    lin = await login("lin")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    assert call["status"] == "missed" and call["end_reason"] == "staff_offline"
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert msgs[-1]["origin"] == "call_event" and "not available" in msgs[-1]["text"]
    cb = await lin.post(f"/v1/conversations/{conv['id']}/callbacks", {"note": "Please call me", "call_id": call["id"]})
    assert cb.status_code == 200 and cb.json()["status"] == "open"


async def test_C02_decline_and_timeout(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    # Patient cannot accept their own outgoing call.
    assert (await lin.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).status_code == 403
    r = await aisha.post(f"/v1/calls/{call['id']}/decline", {"expected_version": call["version"]})
    assert r.json()["status"] == "declined"
    # Timeout -> missed.
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "offset", "seconds": 60})
    async with session_scope() as db:
        assert await expire_ringing(db) == 1
    r = (await lin.get(f"/v1/calls/{call['id']}")).json()
    assert r["status"] == "missed" and r["end_reason"] == "no_answer"
    # Accepting a missed call fails.
    assert (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": r["version"]})).status_code == 409


async def test_C02_busy(login):
    lin, tan, chen = await login("lin"), await login("tan"), await login("chen")
    await mark_online("nurse.aisha@demo.kiro")
    await mark_online("patient.lin@demo.kiro")
    conv = await _conv(lin)
    call = (await chen.post(f"/v1/conversations/{conv['id']}/calls", {})).json()  # Dr Chen calls Lin back
    assert call["status"] == "ringing" and call["callee"]["id"] == lin.me["id"]
    # Meanwhile a second call to Lin's conversation is refused (one open call per conversation).
    r = await lin.post(f"/v1/conversations/{conv['id']}/calls", {})
    assert r.status_code == 409


async def test_C03_concurrent_accept_single_winner(login):
    lin, aisha = await login("lin"), await login("aisha")
    aisha2 = await login("aisha")  # same nurse on two devices
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    rs = await asyncio.gather(*[c.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})
                                for c in (aisha, aisha2, aisha, aisha2)])
    assert sorted(r.status_code for r in rs) == [200, 409, 409, 409]


async def test_call_active_only_when_both_humans_join(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    room = (await lin.post(f"/v1/calls/{call['id']}/media-token")).json()["room"]
    async with session_scope() as db:
        await on_participant(db, room, f"kiro-assist:{call['id']}:x", True)  # AI joining changes nothing
        await on_participant(db, room, f"user:{lin.me['id']}", True)
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "accepted"
    async with session_scope() as db:
        await on_participant(db, room, f"user:{aisha.me['id']}", True)
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "active"
    async with session_scope() as db:
        await on_participant(db, room, f"user:{aisha.me['id']}", False)
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "reconnecting"
    async with session_scope() as db:
        await on_participant(db, room, f"user:{aisha.me['id']}", True)
    assert (await lin.get(f"/v1/calls/{call['id']}")).json()["status"] == "active"


async def test_L05_unsupported_dialect_rejected_supported_languages_work(login):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    st = (await lin.get("/v1/status")).json()
    langs = {l["code"]: l["status"] for l in st["languages"]}
    assert set(langs) == {"en", "zh", "ms"}
    assert all(v == "supported" for v in langs.values())
    assert st["transcription_model"] is None and st["ai_detail"] == ""  # patients get no provider diagnostics
    conv = await _conv(lin)
    assert (await lin.post(f"/v1/conversations/{conv['id']}/calls", {"patient_language": "nan"})).status_code == 422
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {"patient_language": "zh"})).json()
    assert call["status"] == "ringing"
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    assert (await lin.post(f"/v1/calls/{call['id']}/transcription-consent", {"consent": True})).status_code == 200
    assert (await lin.post(f"/v1/calls/{call['id']}/media-token")).status_code == 200


@pytest.fixture
async def live_server(seeded):
    import uvicorn
    from kiro_api.main import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8011, log_level="warning", lifespan="on"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    yield "http://127.0.0.1:8011"
    server.should_exit = True
    await task


async def test_W01_disconnect_resume_replay(login, live_server):
    import httpx
    import websockets

    async def client(email):
        h = httpx.AsyncClient(base_url=live_server)
        me = (await h.post("/v1/auth/login", json={"email": email, "password": "kiro-demo"})).json()
        return h, me

    lh, lme = await client("patient.lin@demo.kiro")
    ah, ame = await client("nurse.aisha@demo.kiro")
    conv = (await lh.get("/v1/conversations")).json()[0]

    async def ticket(h, me):
        return (await h.post("/v1/events/ticket", headers={"x-kiro-csrf": me["csrf_token"]})).json()

    t = await ticket(lh, lme)
    url = t["url"].replace(":8000", ":8011")
    seen: list[dict] = []
    async with websockets.connect(f"{url}?ticket={t['ticket']}") as ws:
        assert json.loads(await ws.recv())["type"] == "ready"
        await ws.send(json.dumps({"type": "subscribe", "cursors": {conv["id"]: 0}}))
        await ah.post(f"/v1/conversations/{conv['id']}/messages", json={"text": "First"}, headers={"x-kiro-csrf": ame["csrf_token"]})
        while True:
            ev = json.loads(await asyncio.wait_for(ws.recv(), 5))
            if ev["type"] == "event":
                seen.append(ev["event"])
                if ev["event"]["payload"].get("message", {}).get("text") == "First":
                    break
    cursor = max(e["sequence"] for e in seen)
    # While disconnected: nurse sends two messages and drafts (staff-only events).
    for txt in ("Second", "Third"):
        await ah.post(f"/v1/conversations/{conv['id']}/messages", json={"text": txt}, headers={"x-kiro-csrf": ame["csrf_token"]})
    await ah.post(f"/v1/conversations/{conv['id']}/drafts", json={}, headers={"x-kiro-csrf": ame["csrf_token"]})
    await asyncio.sleep(0.5)
    t = await ticket(lh, lme)
    replay: list[dict] = []
    async with websockets.connect(f"{url}?ticket={t['ticket']}") as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "subscribe", "cursors": {conv["id"]: cursor}}))
        try:
            while True:
                ev = json.loads(await asyncio.wait_for(ws.recv(), 1.5))
                if ev["type"] == "event":
                    replay.append(ev["event"])
        except TimeoutError:
            pass
    texts = [e["payload"]["message"]["text"] for e in replay if e["type"] == "message.created"]
    assert texts == ["Second", "Third"]
    seqs = [e["sequence"] for e in replay]
    assert seqs == sorted(seqs) and all(s > cursor for s in seqs)
    assert not any(e["payload"].get("draft") for e in replay)  # staff-only events never replayed to patient
    # Bad ticket is refused.
    with pytest.raises(Exception):
        async with websockets.connect(f"{url}?ticket=forged.ticket") as ws:
            await asyncio.wait_for(ws.recv(), 2)
    await lh.aclose()
    await ah.aclose()
    _ = (uuid, datetime, UTC, timedelta)


async def test_switching_from_clinic_to_family_retires_only_the_shared_browser_session(login, live_server):
    import httpx
    import websockets
    from websockets.exceptions import ConnectionClosedError

    patient = await login("tan")
    separate = await login("ben")
    conv = await _conv(patient)
    async with httpx.AsyncClient(base_url=live_server) as shared:
        login_path = "/v1/auth/login"
        staff = (await shared.post(login_path, json={"email": "nurse.ben@demo.kiro", "password": "kiro-demo"})).json()
        old_cookie = shared.cookies.get("kiro_session")
        ticket = (await shared.post("/v1/events/ticket", headers={"x-kiro-csrf": staff["csrf_token"]})).json()
        url = live_server.replace("http://", "ws://") + "/v1/events?ticket=" + ticket["ticket"]
        async with websockets.connect(url) as socket:
            assert conv["id"] in json.loads(await socket.recv())["conversations"]
            await socket.send(json.dumps({"type": "subscribe", "cursors": {conv["id"]: conv["last_sequence"]}}))
            await socket.send('{"type":"ping"}')
            assert json.loads(await socket.recv())["type"] == "pong"
            wrong = await shared.post(login_path, json={"email": "caregiver.mei@demo.kiro", "password": "incorrect"})
            assert wrong.status_code == 401 and (await shared.get("/v1/me")).json()["id"] == staff["id"]
            family = await shared.post(login_path, json={"email": "caregiver.mei@demo.kiro", "password": "kiro-demo"})
            assert family.json()["role"] == "caregiver"
            assert (await shared.get("/v1/me", headers={"Cookie": "kiro_session=" + old_cookie})).status_code == 401
            assert not (await shared.get("/v1/conversations")).json()
            assert (await separate.get("/v1/me")).json()["id"] == staff["id"]
            sent = await patient.post(f"/v1/conversations/{conv['id']}/messages", {"text": "See you at my appointment."})
            assert sent.is_success
            with pytest.raises(ConnectionClosedError) as closed:
                await asyncio.wait_for(socket.recv(), 5)
            assert closed.value.rcvd.code == 4001
        assert (await patient.get(f"/v1/conversations/{conv['id']}")).json()["staff_online"]
        assert (await separate.post("/v1/auth/logout")).is_success
        assert not (await patient.get(f"/v1/conversations/{conv['id']}")).json()["staff_online"]


async def test_clinic_socket_drops_queued_replay_after_a_patient_assignment_ends(login, live_server):
    import websockets
    from kiro_api.models import StaffAssignment
    from sqlalchemy import delete

    doctor = await login("chen")
    tan = await login("tan")
    conv = await _conv(tan)
    ticket = (await doctor.post("/v1/events/ticket")).json()["ticket"]
    url = live_server.replace("http://", "ws://") + "/v1/events?ticket=" + ticket
    async with websockets.connect(url) as socket:
        assert conv["id"] in json.loads(await socket.recv())["conversations"]
        async with session_scope() as db:
            await db.execute(delete(StaffAssignment).where(
                StaffAssignment.staff_user_id == uuid.UUID(doctor.me["id"]),
                StaffAssignment.patient_id == uuid.UUID(tan.me["patient_id"]),
            ))
        await socket.send(json.dumps({"type": "subscribe", "cursors": {conv["id"]: 0}}))
        await socket.send('{"type":"ping"}')
        assert json.loads(await asyncio.wait_for(socket.recv(), 5)) == {"type": "pong"}
        sent = await tan.post(f"/v1/conversations/{conv['id']}/messages", {"text": "Preparing for my visit."})
        assert sent.is_success
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(socket.recv(), 0.5)
        await socket.send('{"type":"ping"}')
        assert json.loads(await socket.recv()) == {"type": "pong"}
