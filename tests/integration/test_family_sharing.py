"""Prospective grants, separate shared categories, and reviewed release over the actual HTTP paths."""

import pytest
from family_helpers import caregiver, link_pair, ok

SESSIONS = "/v1/companion/sessions"


async def grants(patient, link, **values):
    return ok(
        await patient.patch(
            f"/v1/family/links/{link['id']}/grants",
            {"grants": {**link["grants"], **values}, "expected_version": link["version"]},
        )
    )


async def enter(patient, link, agent, *, mode="text"):
    return await patient.post(
        SESSIONS,
        {
            "family_agent_id": agent["id"],
            "acknowledge_ai": True,
            "mode": mode,
            "expected_agent_version": agent["version"],
            "expected_link_version": link["version"],
        },
    )


@pytest.mark.parametrize("withdrawal", ["unlink", "delete_agent", "disable_agent"])
async def test_family_chat_is_text_only_and_stops_on_withdrawal(login, withdrawal):
    patient = await login("lin")
    async with caregiver("Mei") as member:
        link, agent = await link_pair(patient, member)
        rejected = await enter(patient, link, agent, mode="voice")
        assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "family_text_only"
        detail = ok(await enter(patient, link, agent))
        assert detail["media"] is None and detail["session"]["mode"] == "text"
        session_url = f"{SESSIONS}/{detail['session']['id']}"
        assert (await patient.post(session_url + "/media-token")).status_code == 503
        agent_url = f"/v1/family/agents/{agent['id']}"
        if withdrawal == "unlink":
            ok(
                await patient.post(
                    f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]}
                )
            )
        elif withdrawal == "delete_agent":
            response = await member.http.request(
                "DELETE",
                agent_url,
                headers={"x-kiro-csrf": member.me["csrf_token"]},
                json={"expected_version": agent["version"]},
            )
            assert response.status_code == 204
        else:
            ok(await member.patch(agent_url, {"expected_version": agent["version"], "enabled": False}))
        assert ok(await patient.get(session_url))["session"]["status"] == "ended"
        assert (await patient.post(session_url + "/messages", {"text": "Hello"})).status_code == 409
        assert (await enter(patient, link, agent)).status_code == 404


async def test_only_patient_reviewed_recap_is_shared_and_regrant_is_prospective(login):
    lin, tan = await login("lin"), await login("tan")
    async with caregiver("Mei") as mei, caregiver("Jun") as jun, caregiver("Sister") as sister:
        link, a = await link_pair(lin, mei)
        other, b = await link_pair(tan, jun)
        second, c = await link_pair(lin, sister)
        link = await grants(lin, link, summaries=True, transcripts=True)
        view = f"/v1/family/links/{link['id']}/shared"
        assert (await jun.get(view)).status_code == 404
        assert (await sister.get(view)).status_code == 404
        assert (await enter(lin, other, b)).status_code == 404
        sid = ok(await enter(lin, link, a))["session"]["id"]
        assert (await enter(lin, second, c)).status_code == 409
        assert ok(await enter(lin, link, a))["session"]["id"] == sid
        for person in [mei, jun, sister, tan]:
            assert (await person.get(f"{SESSIONS}/{sid}")).status_code == 404
            assert (await person.post(f"{SESSIONS}/{sid}/media-token")).status_code == 404
        ok(
            await lin.post(
                f"{SESSIONS}/{sid}/messages", {"text": "I slept well after walking in the garden."}
            )
        )
        assert all(not group for group in ok(await mei.get(view)).values())
        ok(await lin.post(f"{SESSIONS}/{sid}/end"))
        reviewpath = f"/v1/family/sessions/{sid}"
        assert (await mei.get(reviewpath + "/review")).status_code == 404
        review = ok(await lin.get(reviewpath + "/review"))
        assert review["can_share_recap"] and review["can_share_transcript"]
        release = {"review_token": review["review_token"], "share_recap": True, "share_transcript": False}
        assert (
            await lin.post(reviewpath + "/share", {**release, "review_token": "0" * 64})
        ).status_code == 409
        ok(await lin.post(reviewpath + "/share", release))
        data = ok(await mei.get(view))
        assert data["recaps"][0]["text"] == review["recap"]
        assert data["transcripts"] == []
        # Being linked to the same patient does not let a second caregiver open this agent's history.
        assert not ok(await sister.get(f"/v1/family/links/{second['id']}/shared"))["recaps"]
        link = await grants(lin, link, summaries=False)
        assert not ok(await mei.get(view))["recaps"]
        link = await grants(lin, link, summaries=True)
        assert not ok(await mei.get(view))["recaps"]
        assert not ok(await lin.get(reviewpath + "/review"))["can_share_recap"]
        ok(await lin.post(f"/v1/family/links/{link['id']}/revoke", {"expected_version": link["version"]}))
        assert (await mei.get(view)).status_code == 404
        assert (await enter(lin, link, a)).status_code == 404


async def test_chart_categories_do_not_grant_clinic_or_staff_permissions(login):
    lin = await login("lin")
    async with caregiver("Mei") as mei:
        link, _agent = await link_pair(lin, mei)
        target = f"/v1/family/links/{link['id']}/shared"
        link = await grants(lin, link, appointments=True)
        data = ok(await mei.get(target))
        assert data["appointments"] and not data["instructions"]
        link = await grants(lin, link, appointments=False, instructions=True)
        data = ok(await mei.get(target))
        assert data["instructions"] and not data["appointments"]
        assert all(set(x) == {"id", "title", "text", "version"} for x in data["instructions"])
        assert not ok(await mei.get("/v1/conversations"))
        conv = ok(await lin.get("/v1/conversations"))[0]
        for path in [
            f"/v1/conversations/{conv['id']}/messages",
            f"/v1/patients/{conv['patient_id']}/wellbeing",
            f"/v1/patients/{conv['patient_id']}/context",
        ]:
            assert (await mei.get(path)).status_code == 404
        assert (await mei.post(f"/v1/conversations/{conv['id']}/calls")).status_code == 404
        assert (
            await mei.patch(
                f"/v1/family/links/{link['id']}/grants",
                {"expected_version": link["version"], "grants": {"transcripts": True}},
            )
        ).status_code == 404
