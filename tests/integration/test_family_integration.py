"""Cross-account workflows over the published endpoints, with synthetic data and the real database."""

import asyncio
import uuid
from datetime import timedelta

import httpx
import pytest
from conftest import mark_online
from family_helpers import caregiver, link_pair, ok
from kiro_api import family_events
from kiro_api.core import now
from kiro_api.db import session_scope
from kiro_api.domain.scheduling import gateway
from kiro_api.main import app
from kiro_api.models import CompanionSession
from kiro_api.seed import add_family_to_demo
from sqlalchemy import update
from test_family_sharing import enter, grants


async def test_review_history_uses_current_uninterrupted_grants_and_has_no_caregiver_cursor(login):
    patient, unrelated = await login("lin"), await login("tan")
    async with caregiver("History") as family, caregiver("OtherHistory") as other:
        link, agent = await link_pair(patient, family)
        link = await grants(patient, link, summaries=True, transcripts=True)
        ids = []
        for i in range(10):
            sid = ok(await enter(patient, link, agent))["session"]["id"]
            path = f"/v1/companion/sessions/{sid}"
            ok(
                await patient.post(
                    path + "/messages", {"text": f"I have been gardening with my family, day {i}."}
                )
            )
            ok(await patient.post(path + "/end"))
            ids.append(uuid.UUID(sid))
        # The cursor must work even with tied timestamps in a fixed demo clock.
        async with session_scope() as db:
            await db.execute(
                update(CompanionSession).where(CompanionSession.id.in_(ids)).values(ended_at=await now(db))
            )
        home = ok(await patient.get("/v1/family"))
        first = home["reviewable_sessions"]
        assert len(first) == 8
        cursor = home["reviewable_sessions_next"]
        path = f"/v1/family/reviews?before={cursor}"
        last = ok(await patient.get(path))
        combined = first + last["sessions"]
        assert len(combined) == 10 and not last["next_before"]
        assert {r["session_id"] for r in combined} == {str(i) for i in ids}
        assert set(first[0]) == {
            "session_id",
            "link_id",
            "agent_name",
            "caregiver_name",
            "ended_at",
            "recap_shared",
            "transcript_shared",
        }
        assert not ok(await family.get("/v1/family"))["reviewable_sessions"]
        for outsider in (family, other, unrelated):
            assert (await outsider.get(path)).status_code == 404
        session_path = f"/v1/family/sessions/{ids[0]}"
        reviewed = ok(await patient.get(session_path + "/review"))
        ok(
            await patient.post(
                session_path + "/share",
                {"review_token": reviewed["review_token"], "share_recap": True, "share_transcript": False},
            )
        )
        fresh = ok(await patient.get("/v1/family/reviews"))
        tail = ok(await patient.get(f"/v1/family/reviews?before={fresh['next_before']}"))
        item = next(i for i in fresh["sessions"] + tail["sessions"] if i["session_id"] == str(ids[0]))
        assert item["recap_shared"] and not item["transcript_shared"]
        for sid in ids[1:3]:
            share_path = f"/v1/family/sessions/{sid}"
            approved = ok(await patient.get(share_path + "/review"))
            ok(await patient.post(share_path + "/share", {
                "review_token": approved["review_token"], "share_transcript": True, "share_recap": False,
            }))
        view = ok(await family.get(f"/v1/family/links/{link['id']}/shared"))
        assert [r["session_id"] for r in view["recaps"]] == [str(ids[0])]
        by_session = {t["session_id"]: [x["text"] for x in t["turns"] if x["role"] == "patient"]
                      for t in view["transcripts"]}
        assert by_session == {str(ids[i]): [f"I have been gardening with my family, day {i}."] for i in (1, 2)}
        link = await grants(patient, link, summaries=False, transcripts=False)
        link = await grants(patient, link, summaries=True, transcripts=True)
        assert ok(await patient.get("/v1/family/reviews"))["sessions"] == []
        assert (await patient.get(path)).status_code == 404

        sid = ok(await enter(patient, link, agent))["session"]["id"]
        path = f"/v1/companion/sessions/{sid}"
        ok(await patient.post(path + "/messages", {"text": "I made a painting today."}))
        ok(await patient.post(path + "/end"))
        assert len(ok(await patient.get("/v1/family/reviews"))["sessions"]) == 1
        async with session_scope() as db:
            await db.execute(
                update(CompanionSession)
                .where(CompanionSession.id == uuid.UUID(sid))
                .values(ended_at=await now(db) - timedelta(days=3650))
            )
        assert ok(await patient.get("/v1/family/reviews"))["sessions"] == []


@pytest.mark.parametrize("callback", [False, True])
async def test_human_call_on_a_second_device_takes_priority_over_family_ai(login, callback):
    patient, second, nurse = await login("lin"), await login("lin"), await login("aisha")
    await mark_online("patient.lin@demo.kiro")
    await mark_online("nurse.aisha@demo.kiro")
    call_path = f"/v1/conversations/{ok(await patient.get('/v1/conversations'))[0]['id']}/calls"
    async with caregiver("Handoff") as cg:
        link, agent = await link_pair(patient, cg)
        if callback:
            sid = ok(await enter(patient, link, agent))["session"]["id"]
            ring = ok(await nurse.post(call_path, {}))
            assert ok(await patient.get(f"/v1/companion/sessions/{sid}"))["session"]["status"] == "active"
            accepted = ok(
                await second.post(f"/v1/calls/{ring['id']}/accept", {"expected_version": ring["version"]})
            )
            assert accepted["status"] == "accepted"
        else:
            start_ai, start_call = await asyncio.gather(
                enter(patient, link, agent), second.post(call_path, {})
            )
            ring = ok(start_call)
            assert ring["status"] == "ringing"
            if start_ai.status_code == 200:
                sid = start_ai.json()["session"]["id"]
            else:
                assert start_ai.json()["error"]["code"] == "human_call_in_progress"
                sid = None
        if sid:
            session = ok(await patient.get(f"/v1/companion/sessions/{sid}"))["session"]
            assert session["status"] == "ended" and session["end_reason"] == "human_call"
            assert (await patient.post(f"/v1/companion/sessions/{sid}/media-token")).status_code == 409
            assert (
                await patient.post(f"/v1/companion/sessions/{sid}/messages", {"text": "another turn"})
            ).status_code == 409
        assert (await enter(patient, link, agent)).json()["error"]["code"] == "human_call_in_progress"
        ok(await second.post(f"/v1/calls/{ring['id']}/end", {}))
        assert ok(await enter(patient, link, agent))["session"]["status"] == "active"


async def test_seeded_family_uses_confirmed_real_rows_and_never_restores_withdrawn_access(login):
    father = await login("tan")
    clinic = await login("ben")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as browser:
        assert ok(await browser.get("/v1/auth/demo-options")) == {"family_example": True}
        me = ok(
            await browser.post(
                "/v1/auth/login", json={"email": "caregiver.mei@demo.kiro", "password": "kiro-demo"}
            )
        )
        assert me["role"] == "caregiver"
        home = ok(await browser.get("/v1/family"))
        link = home["links"][0]
        assert link["patient_name"] == "Mr Tan" and link["status"] == "active"
        assert {k for k, v in link["grants"].items() if v} == {"summaries", "appointments"}
        agent = home["agents"][0]
        assert agent["name"] == "Garden Companion" and agent["enabled"]
        assert not any("voice" in field for field in (*home, *agent))
        data = ok(await browser.get(f"/v1/family/links/{link['id']}/shared"))
        assert len(data["recaps"]) == len(data["appointments"]) == 1
        assert not data["checkins"] and not data["transcripts"] and not data["instructions"]
        ctx = ok(await clinic.get(f"/v1/patients/{father.me['patient_id']}/context"))
        assert data["appointments"][0]["id"] == ctx["appointments"][0]["id"]
        assert ctx["family_caregivers"][0]["display_name"] == me["display_name"]
        assert (await browser.get(f"/v1/patients/{father.me['patient_id']}/context")).status_code == 404
        ok(await father.post(f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]}))
        await add_family_to_demo()
        assert not ok(await browser.get("/v1/family"))["links"]
        assert not ok(await clinic.get(f"/v1/patients/{father.me['patient_id']}/context"))[
            "family_caregivers"
        ]


async def test_clinic_changes_wake_only_family_members_with_the_individual_category(login):
    father, clinic = await login("lin"), await login("chen")
    pid = father.me["patient_id"]
    ctx = ok(await clinic.get(f"/v1/patients/{pid}/context"))
    appt = ctx["appointments"][0]
    fact = next(
        f for f in ctx["facts"] if f["fact_type"] == "medication_instruction" and f["status"] == "active"
    )
    async with caregiver("Visits") as visits, caregiver("Instructions") as instructions:
        lv, _ = await link_pair(father, visits)
        li, _ = await link_pair(father, instructions)
        await grants(father, lv, appointments=True)
        await grants(father, li, instructions=True)
        ve, ie = asyncio.Event(), asyncio.Event()
        hub = family_events.hub
        await hub.start()
        for event, who in [(ve, visits), (ie, instructions)]:
            hub.listeners[uuid.UUID(who.me["id"])].add(event)
        try:
            # An authoritative gateway commit updates the same appointment visible to both roles.
            result = await gateway.execute(
                str(uuid.uuid4()),
                "cancel",
                {"appointment_id": appt["id"], "patient_id": pid},
                {"appointment": appt["version"]},
            )
            assert result["ok"]
            await asyncio.wait_for(ve.wait(), 2)
            assert not ie.is_set()
            assert not ok(await visits.get(f"/v1/family/links/{lv['id']}/shared"))["appointments"]
            ve.clear()
            saved = await clinic.post(
                f"/v1/record-facts/{fact['id']}/supersede",
                {
                    "expected_version": fact["version"],
                    "content": "Bring the printed plan to the clinic.",
                    "content_patient_language": "带上已打印的计划。",
                },
            )
            assert saved.is_success, saved.text
            await asyncio.wait_for(ie.wait(), 2)
            assert not ve.is_set()
            owned = ok(await instructions.get(f"/v1/family/links/{li['id']}/shared"))
            assert (
                len(owned["instructions"]) == 1 and owned["instructions"][0]["version"] == fact["version"] + 1
            )
            assert not ok(await visits.get(f"/v1/family/links/{lv['id']}/shared"))["instructions"]
        finally:
            for who in (visits, instructions):
                hub.listeners.pop(uuid.UUID(who.me["id"]), None)
            await hub.stop()
