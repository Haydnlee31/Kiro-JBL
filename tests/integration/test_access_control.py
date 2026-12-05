"""A01, A02: patients cannot reach staff data; nobody can reach another patient's data by guessing IDs."""

from __future__ import annotations

import uuid

import jwt_helper  # noqa: F401  (local helper module)
from conftest import mark_online


async def _lin_conv(c):
    return (await c.get("/v1/conversations")).json()[0]


async def test_patient_sees_only_own_conversation(login):
    lin, tan = await login("lin"), await login("tan")
    lc, tc = (await lin.get("/v1/conversations")).json(), (await tan.get("/v1/conversations")).json()
    assert len(lc) == 1 and len(tc) == 1 and lc[0]["id"] != tc[0]["id"]
    # A02: guessing the other conversation's id returns 404 for every endpoint.
    for path in (f"/v1/conversations/{tc[0]['id']}", f"/v1/conversations/{tc[0]['id']}/messages",
                 f"/v1/conversations/{tc[0]['id']}/appointments", f"/v1/conversations/{tc[0]['id']}/reminder-schedules"):
        r = await lin.get(path)
        assert r.status_code == 404, path
    r = await lin.post(f"/v1/conversations/{tc[0]['id']}/messages", {"text": "hi"})
    assert r.status_code == 404


async def test_patient_cannot_reach_staff_endpoints(login):
    """A01: staff-only resources return 404 for patients, with no draft or record bytes."""
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _lin_conv(lin)
    d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {})).json()
    for path in (f"/v1/patients/{conv['patient_id']}/context", f"/v1/conversations/{conv['id']}/drafts",
                 f"/v1/drafts/{d['id']}", f"/v1/appointments/availability?conversation_id={conv['id']}",
                 f"/v1/conversations/{conv['id']}/action-proposals"):
        r = await lin.get(path)
        assert r.status_code == 404, path
        assert "Medicine" not in r.text and "staff_text" not in r.text
    r = await lin.post(f"/v1/drafts/{d['id']}/approve-and-send",
                       {"expected_revision": 1, "content_hash": "x", "idempotency_key": "abcdefgh"})
    assert r.status_code == 404
    r = await lin.patch(f"/v1/drafts/{d['id']}", {"expected_revision": 1, "staff_text": "hacked"})
    assert r.status_code == 404


async def test_staff_scoped_to_assigned_patients(login):
    aisha, ben, chen = await login("aisha"), await login("ben"), await login("chen")
    a_convs = (await aisha.get("/v1/conversations")).json()
    b_convs = (await ben.get("/v1/conversations")).json()
    assert sorted(c["patient"]["display_name"] for c in a_convs) == ["Mdm Lin", "Mr Lim", "Puan Siti"] and len(b_convs) == 1
    assert len((await chen.get("/v1/conversations")).json()) == 2
    tan_patient = b_convs[0]["patient_id"]
    r = await aisha.get(f"/v1/patients/{tan_patient}/context")
    assert r.status_code == 404 and "Medicine B" not in r.text
    r = await aisha.post(f"/v1/conversations/{b_convs[0]['id']}/drafts", {})
    assert r.status_code == 404
    r = await aisha.get(f"/v1/patients/{uuid.uuid4()}/context")
    assert r.status_code == 404


async def test_csrf_and_auth_required(login, seeded):
    lin = await login("lin")
    conv = await _lin_conv(lin)
    r = await lin.http.post(f"/v1/conversations/{conv['id']}/messages", json={"text": "no csrf"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = await lin.http.post(f"/v1/conversations/{conv['id']}/messages", json={"text": "bad origin"},
                            headers={"x-kiro-csrf": lin.me["csrf_token"], "origin": "https://evil.example"})
    assert r.status_code == 403
    import httpx

    from kiro_api.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/v1/conversations")).status_code == 401


async def test_media_token_scope(login):
    """A02 for media: only the call's participants get a token, scoped to that room with mic-only publish."""
    lin, tan, aisha, chen = await login("lin"), await login("tan"), await login("aisha"), await login("chen")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _lin_conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    assert call["status"] == "ringing"
    # Callee cannot join before accepting; others never.
    assert (await aisha.post(f"/v1/calls/{call['id']}/media-token")).status_code == 409
    assert (await tan.post(f"/v1/calls/{call['id']}/media-token")).status_code == 404
    assert (await chen.post(f"/v1/calls/{call['id']}/media-token")).status_code == 404  # staff but not a participant
    from kiro_api.rtc import verify_media_token

    tok = (await lin.post(f"/v1/calls/{call['id']}/media-token")).json()
    claims = verify_media_token(tok["token"])
    assert claims is not None
    assert claims["room"] == tok["room"]
    assert claims["identity"] == f"user:{lin.me['id']}"
    assert claims["metadata"]["call_id"] == call["id"]
    # Tan can't read Lin's transcript, nor guess speech for Lin's messages.
    assert (await tan.get(f"/v1/calls/{call['id']}/transcript")).status_code == 404
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert (await tan.post(f"/v1/messages/{msgs[0]['id']}/speech")).status_code == 404


async def test_patient_event_replay_excludes_staff_events(login):
    """A01 for events: the replay query a patient socket uses never yields staff-audience events."""
    from kiro_api import ws as wsmod

    lin, aisha = await login("lin"), await login("aisha")
    conv = await _lin_conv(lin)
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想问一下药"})
    await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {})
    from kiro_api import tasks
    await tasks.drain()

    class FakeWS:
        pass

    from kiro_api.db import session_scope
    from kiro_api.models import User
    async with session_scope() as db:
        lin_user = await db.get(User, uuid.UUID(lin.me["id"]))
        aisha_user = await db.get(User, uuid.UUID(aisha.me["id"]))
    pc = wsmod.Conn(FakeWS(), lin_user, uuid.uuid4(), {uuid.UUID(conv["id"])})
    sc = wsmod.Conn(FakeWS(), aisha_user, uuid.uuid4(), {uuid.UUID(conv["id"])})
    await wsmod._subscribe(pc, {conv["id"]: 0})
    await wsmod._subscribe(sc, {conv["id"]: 0})
    p_types = [pc.queue.get_nowait()["event"]["type"] for _ in range(pc.queue.qsize())]
    p_events = []
    await wsmod._subscribe(pc, {conv["id"]: 0})
    while not pc.queue.empty():
        p_events.append(pc.queue.get_nowait())
    s_events = []
    while not sc.queue.empty():
        s_events.append(sc.queue.get_nowait())
    assert p_types
    assert not any(e["event"]["type"] == "draft.updated" for e in p_events)
    assert any(e["event"]["type"] == "draft.updated" for e in s_events)
    # Unauthorized subscription is silently ignored.
    tan = await login("tan")
    tconv = (await tan.get("/v1/conversations")).json()[0]
    pc2 = wsmod.Conn(FakeWS(), lin_user, uuid.uuid4(), {uuid.UUID(conv["id"])})
    await wsmod._subscribe(pc2, {tconv["id"]: 0})
    assert pc2.queue.empty()
