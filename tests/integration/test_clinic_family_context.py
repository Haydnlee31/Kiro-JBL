"""Confirmed family relationships in the assigned clinician's existing patient workspace."""

import uuid

from kiro_api import ws
from kiro_api.auth import accessible_conversation_ids
from kiro_api.db import session_scope
from kiro_api.models import User
from test_family_events import Socket
from test_family_sharing import enter, grants
from test_family_voice import caregiver, link_pair, ok


async def invite(patient, member):
    code = ok(await patient.post("/v1/family/invitations"))["code"]
    return ok(await member.post("/v1/family/invitations/accept", {"code": code}))


async def clinic_updates(person, conversation):
    async with session_scope() as db:
        user = await db.get(User, uuid.UUID(person.me["id"]))
        allowed = set(await accessible_conversation_ids(db, user))
    conn = ws.Conn(Socket(), user, uuid.uuid4(), allowed)
    await ws._subscribe(conn, {conversation["id"]: conversation["last_sequence"]})
    events = []
    while not conn.queue.empty():
        event = conn.queue.get_nowait()["event"]
        if event["type"] == "family.sharing.updated":
            events.append(event["payload"])
    return events


async def test_only_confirmed_caregivers_and_current_grants_reach_assigned_clinicians(login):
    patient, other_patient = await login("lin"), await login("tan")
    nurse, doctor, other_nurse = await login("aisha"), await login("chen"), await login("ben")
    conv = ok(await patient.get("/v1/conversations"))[0]
    target = f"/v1/patients/{conv['patient_id']}/context"
    async with caregiver("Mei") as mei, caregiver("Jun") as jun:
        await link_pair(other_patient, jun)
        abandoned = await invite(patient, mei)
        assert ok(await nurse.get(target))["family_caregivers"] == []
        ok(
            await mei.post(
                f"/v1/family/links/{abandoned['id']}/revoke", {"expected_version": abandoned["version"]}
            )
        )
        assert await clinic_updates(nurse, conv) == []
        pending = await invite(patient, mei)
        link = ok(
            await patient.post(
                f"/v1/family/links/{pending['id']}/confirm", {"expected_version": pending["version"]}
            )
        )
        assert ok(await nurse.get(target))["family_caregivers"] == [
            {"display_name": "Mei", "grants": link["grants"]}
        ]
        link = await grants(patient, link, summaries=True, appointments=True)
        projection = [{"display_name": "Mei", "grants": link["grants"]}]
        for staff in (doctor, nurse):
            response = await staff.get(target)
            assert response.headers["cache-control"] == "private, no-store"
            assert ok(response)["family_caregivers"] == projection
        for unrelated in (mei, jun, patient, other_patient, other_nurse):
            assert (await unrelated.get(target)).status_code == 404
        ok(await mei.post(f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]}))
        for staff in (doctor, nurse):
            assert ok(await staff.get(target))["family_caregivers"] == []
            assert await clinic_updates(staff, conv) == [{}, {}, {}]
        for unrelated in (mei, jun, patient, other_nurse):
            assert await clinic_updates(unrelated, conv) == []


async def test_family_session_safety_and_source_reach_clinic_without_a_family_release(login):
    patient, nurse, doctor, other_nurse = (
        await login("lin"),
        await login("aisha"),
        await login("chen"),
        await login("ben"),
    )
    conv = ok(await patient.get("/v1/conversations"))[0]
    target = f"/v1/patients/{conv['patient_id']}/wellbeing"
    async with caregiver("Mei") as mei:
        link, agent = await link_pair(patient, mei)
        session = ok(await enter(patient, link, agent))["session"]
        path = f"/v1/companion/sessions/{session['id']}"
        ok(await patient.post(path + "/messages", {"text": "I fell and hit my head."}))
        ok(await patient.post(path + "/end"))
        for staff in (nurse, doctor):
            response = await staff.get(target)
            assert response.headers["cache-control"] == "private, no-store"
            snapshot = ok(response)
            assert snapshot["sessions"][0]["family_agent_id"] == agent["id"]
            assert snapshot["sessions"][0]["status"] == "ended"
            assert any(
                a["severity"] == "urgent" and a["session_id"] == session["id"] for a in snapshot["alerts"]
            )
            detail = await staff.get(path)
            assert detail.headers["cache-control"] == "private, no-store"
            assert ok(detail)["turns"]
            assert (await staff.post(path + "/media-token")).status_code == 404
        for unauthorized in (other_nurse, mei):
            assert (await unauthorized.get(target)).status_code == 404
            assert (await unauthorized.get(path)).status_code == 404
        shared = ok(await mei.get(f"/v1/family/links/{link['id']}/shared"))
        assert not any(shared.values())
