"""Exercise the actual family websocket handler, durable PostgreSQL notifications, and reconnect."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import AsyncExitStack
from types import SimpleNamespace

import httpx
import pytest
from kiro_api import family_events
from kiro_api import ws as clinic_ws
from kiro_api.auth import accessible_conversation_ids
from kiro_api.db import session_scope
from kiro_api.main import app
from kiro_api.models import User


class Socket:
    def __init__(self):
        self.headers = {}
        self.out = asyncio.Queue()
        self.incoming = asyncio.Queue()

    async def accept(self):
        pass

    async def close(self, code):
        await self.out.put({"closed": code})

    async def send_json(self, value):
        await self.out.put(value)

    async def receive(self):
        return await self.incoming.get()


async def expect_refresh(socket):
    assert await asyncio.wait_for(socket.out.get(), 2) == {"type": "invalidate"}


async def test_family_wakeups_do_not_replay_clinic_or_cross_families(login):
    patient = await login("lin")
    other_patient = await login("tan")
    await family_events.hub.start()
    try:
        async with AsyncExitStack() as stack:

            async def caregiver(name, owner):
                http = await stack.enter_async_context(
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
                )
                me = (
                    await http.post(
                        "/v1/auth/caregiver/signup",
                        json={
                            "display_name": name,
                            "email": f"{name}@example.test",
                            "password": "test-family-only",
                        },
                    )
                ).json()
                http.headers["x-kiro-csrf"] = me["csrf_token"]
                code = (await owner.post("/v1/family/invitations")).json()["code"]
                pending = (await http.post("/v1/family/invitations/accept", json={"code": code})).json()
                link = (
                    await owner.post(
                        f"/v1/family/links/{pending['id']}/confirm", {"expected_version": pending["version"]}
                    )
                ).json()
                return SimpleNamespace(http=http, me=me, link=link)

            async def connect(cg):
                ticket = (await cg.http.post("/v1/events/ticket")).json()["ticket"]
                socket = Socket()
                task = asyncio.create_task(family_events.events(socket, ticket))

                async def disconnect():
                    await socket.incoming.put({"type": "websocket.disconnect"})
                    await asyncio.wait_for(task, 2)

                stack.push_async_callback(disconnect)
                await expect_refresh(socket)
                return socket

            mei = await caregiver("mei", patient)
            other = await caregiver("kia", other_patient)
            first, unrelated = await connect(mei), await connect(other)
            clinic = (await patient.get("/v1/conversations")).json()[0]["id"]
            async with session_scope() as db:
                user = await db.get(User, uuid.UUID(mei.me["id"]))
                allowed = await accessible_conversation_ids(db, user)
            assert allowed == []
            conn = clinic_ws.Conn(Socket(), user, uuid.uuid4(), set(allowed))
            await clinic_ws._subscribe(conn, {clinic: 0})
            assert conn.queue.empty() and not conn.subscribed
            # Family sockets ignore user-supplied foreign cursors.
            await first.incoming.put(
                {"type": "websocket.receive", "text": '{"type":"subscribe","cursors":{"foreign":0}}'}
            )
            lnk = mei.link
            r = await patient.patch(
                f"/v1/family/links/{lnk['id']}/grants",
                {"expected_version": lnk["version"], "grants": {"instructions": True}},
            )
            assert r.status_code == 200, r.text
            await expect_refresh(first)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(unrelated.out.get(), 0.08)
            shared = await mei.http.get(f"/v1/family/links/{lnk['id']}/shared")
            assert shared.status_code == 200 and shared.json()["instructions"]
            rev = await patient.post(
                f"/v1/family/links/{lnk['id']}/revoke", {"expected_version": r.json()["version"]}
            )
            assert rev.status_code == 200, rev.text
            await expect_refresh(first)
            assert (await mei.http.get(f"/v1/family/links/{lnk['id']}/shared")).status_code == 404
            new_socket = await connect(mei)
            assert new_socket.out.empty() and (await mei.http.get("/v1/family")).json()["links"] == []
            assert (await other.http.get(f"/v1/family/links/{lnk['id']}/shared")).status_code == 404
    finally:
        await family_events.hub.stop()


async def test_expiring_family_text_removes_replay_copy_but_preserves_staff_alert(login):
    from datetime import timedelta

    from kiro_api.core import now
    from kiro_api.models import CompanionAlert, CompanionSession, CompanionTurn, Event, FamilySessionShare
    from kiro_api.retention import purge
    from sqlalchemy import select
    from test_family_sharing import enter, grants
    from test_family_voice import caregiver, link_pair, ok

    patient = await login("lin")
    async with caregiver("Mei") as mei:
        link, agent = await link_pair(patient, mei)
        link = await grants(patient, link, summaries=True, transcripts=True)
        sid = uuid.UUID(ok(await enter(patient, link, agent))["session"]["id"])
        path = f"/v1/companion/sessions/{sid}"
        ok(await patient.post(path + "/messages", {"text": "I fell down and I can't get up."}))
        ok(await patient.post(path + "/end"))
        review = ok(await patient.get(f"/v1/family/sessions/{sid}/review"))
        ok(
            await patient.post(
                f"/v1/family/sessions/{sid}/share",
                {
                    "review_token": review["review_token"],
                    "share_recap": True,
                    "share_transcript": True,
                },
            )
        )
        async with session_scope() as db:
            session = await db.get(CompanionSession, sid)
            session.ended_at = await now(db) - timedelta(days=2)
            alert = await db.scalar(select(CompanionAlert).where(CompanionAlert.session_id == sid))
            assert alert is not None
        await purge(days=1)
        async with session_scope() as db:
            assert await db.get(FamilySessionShare, sid) is None
            assert await db.scalar(select(CompanionTurn.id).where(CompanionTurn.session_id == sid)) is None
            persisted = await db.scalar(
                select(Event).where(
                    Event.type == "companion.alert.updated",
                    Event.payload["alert"]["session_id"].as_string() == str(sid),
                )
            )
            assert (
                persisted.payload["alert"]["quote"] is None and persisted.payload["alert"]["turn_id"] is None
            )
            assert (
                await db.scalar(
                    select(Event.id).where(
                        Event.type == "companion.turn",
                        Event.payload["turn"]["session_id"].as_string() == str(sid),
                    )
                )
                is None
            )
            assert await db.get(CompanionAlert, alert.id) is not None


@pytest.mark.parametrize("remove", ["unlink", "delete_agent"])
async def test_hidden_clone_deletion_status_is_owner_scoped_and_refreshed(login, remove):
    from kiro_api.domain.family_voice import reconcile_voice_deletions
    from test_family_voice import caregiver, latest, link_pair, ok

    patient = await login("lin")
    async with caregiver("Mei") as mei, caregiver("Jun") as jun:
        link, agent = await link_pair(patient, mei)
        agent_url = f"/v1/family/agents/{agent['id']}"
        assert (
            await mei.post(
                agent_url + "/voice/enroll",
                {
                    "consent": True,
                    "use_fixture": True,
                    "language": "en",
                    "expected_version": agent["version"],
                },
            )
        ).status_code == 204
        assert ok(await mei.get("/v1/family"))["pending_voice_deletions"] == 0
        if remove == "unlink":
            ok(
                await patient.post(
                    f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]}
                )
            )
        else:
            current = await latest(mei, agent["id"])
            assert (
                await mei.http.request(
                    "DELETE",
                    agent_url,
                    headers={"x-kiro-csrf": mei.me["csrf_token"]},
                    json={"expected_version": current["version"]},
                )
            ).status_code == 204
        mine = ok(await mei.get("/v1/family"))
        assert mine["pending_voice_deletions"] == 1 and mine["agents"] == []
        assert ok(await jun.get("/v1/family"))["pending_voice_deletions"] == 0
        assert ok(await patient.get("/v1/family"))["pending_voice_deletions"] == 0
        # Subscribe after the link/agent disappeared. The cleanup commit must wake its original owner.
        owner_id = uuid.UUID(mei.me["id"])
        signal = asyncio.Event()
        await family_events.hub.start()
        family_events.hub.listeners[owner_id].add(signal)
        try:
            await reconcile_voice_deletions()
            await asyncio.wait_for(signal.wait(), 2)
        finally:
            family_events.hub.listeners.pop(owner_id)
            await family_events.hub.stop()
        assert ok(await mei.get("/v1/family"))["pending_voice_deletions"] == 0
