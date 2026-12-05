"""T01, T02 (appointments) and R01, R02, R03 (reminders) with real transactions and a fixed demo clock."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain import reminders as R
from kiro_api.domain.delivery import dispatch_pending
from kiro_api.domain.scheduling import MockSchedulingGateway


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


async def _ctx(login):
    lin, tan, aisha, ben = await login("lin"), await login("tan"), await login("aisha"), await login("ben")
    lconv = (await lin.get("/v1/conversations")).json()[0]
    tconv = (await tan.get("/v1/conversations")).json()[0]
    return lin, tan, aisha, ben, lconv, tconv


async def test_action_requires_patient_confirmation(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    appt = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()["appointments"][0]
    slot = next(s for s in (await aisha.get(f"/v1/appointments/availability?conversation_id={lconv['id']}")).json() if s["available"])
    r = await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                  "appointment_id": appt["id"], "slot_id": slot["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "confirmation_required"
    # A nurse message cannot stand in for the patient's confirmation.
    nurse_msg = (await aisha.post(f"/v1/conversations/{lconv['id']}/messages", {"text": "Thursday 3pm ok?"})).json()
    r = await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                  "appointment_id": appt["id"], "slot_id": slot["id"],
                                                  "patient_confirmation_message_id": nurse_msg["id"]})
    assert r.status_code == 422
    ok = (await lin.post(f"/v1/conversations/{lconv['id']}/messages", {"text": "好的，星期四下午三点可以。"})).json()
    r = await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                  "appointment_id": appt["id"], "slot_id": slot["id"],
                                                  "patient_confirmation_message_id": ok["id"]})
    assert r.status_code == 200
    # Patient sees 'requested', not 'confirmed at the new time', before execution.
    pa = (await lin.get(f"/v1/conversations/{lconv['id']}/appointments")).json()[0]
    assert pa["change_requested"] is True and _dt(pa["starts_at"]) == _dt(appt["starts_at"])
    a = r.json()
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]})
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    card = [m for m in msgs if m["origin"] == "action_result"]
    assert len(card) == 1 and card[0]["card"]["status"] == "rescheduled" and card[0]["card"]["authoritative"]
    assert "星期" in card[0]["text"]
    pa = (await lin.get(f"/v1/conversations/{lconv['id']}/appointments")).json()[0]
    assert _dt(pa["starts_at"]) == _dt(slot["starts_at"]) and pa["change_requested"] is False


async def test_T01_two_requests_same_slot(login):
    lin, tan, aisha, ben, lconv, tconv = await _ctx(login)
    lappt = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()["appointments"][0]
    tappt = (await ben.get(f"/v1/patients/{tconv['patient_id']}/context")).json()["appointments"][0]
    slot = next(s for s in (await aisha.get(f"/v1/appointments/availability?conversation_id={lconv['id']}")).json() if s["available"])
    a1 = (await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                    "appointment_id": lappt["id"], "slot_id": slot["id"],
                                                    "staff_attestation": "Agreed on call"})).json()
    a2 = (await ben.post("/v1/action-proposals", {"conversation_id": tconv["id"], "tool": "reschedule",
                                                  "appointment_id": tappt["id"], "slot_id": slot["id"],
                                                  "staff_attestation": "Agreed on call"})).json()
    r1, r2 = await asyncio.gather(
        aisha.post(f"/v1/action-proposals/{a1['id']}/approve-and-execute", {"expected_version": a1["version"]}),
        ben.post(f"/v1/action-proposals/{a2['id']}/approve-and-execute", {"expected_version": a2["version"]}),
    )
    statuses = sorted([r1.json()["status"], r2.json()["status"]])
    assert statuses == ["failed", "succeeded"], statuses
    loser_ctx = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json() if r1.json()["status"] == "failed" \
        else (await ben.get(f"/v1/patients/{tconv['patient_id']}/context")).json()
    loser_orig = lappt if r1.json()["status"] == "failed" else tappt
    assert _dt(loser_ctx["appointments"][0]["starts_at"]) == _dt(loser_orig["starts_at"])  # original booking intact
    assert loser_ctx["appointments"][0]["status"] == "booked"
    loser = r1 if r1.json()["status"] == "failed" else r2
    assert loser.json()["result"]["code"] == "slot_taken"


async def test_T02_timeout_after_commit_reconciles_without_duplicate(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    appt = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()["appointments"][0]
    slot = next(s for s in (await aisha.get(f"/v1/appointments/availability?conversation_id={lconv['id']}")).json() if s["available"])
    a = (await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                   "appointment_id": appt["id"], "slot_id": slot["id"],
                                                   "staff_attestation": "Agreed"})).json()
    MockSchedulingGateway.inject_timeout_after_commit(f"action:{a['id']}")
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]})
    assert r.json()["status"] == "unknown"
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    assert not any(m["origin"] == "action_result" for m in msgs)  # no premature confirmation
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/reconcile")
    assert r.json()["status"] == "succeeded"
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/reconcile")  # idempotent
    assert r.json()["status"] == "succeeded"
    ctx = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()
    assert len(ctx["appointments"]) == 1 and _dt(ctx["appointments"][0]["starts_at"]) == _dt(slot["starts_at"])
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    assert len([m for m in msgs if m["origin"] == "action_result"]) == 1


async def _set_clock(at: datetime):
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "fixed", "at": at.isoformat()})


async def _med_schedule(aisha, lconv, times=("08:30",), days=3):
    ctx = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()
    med = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    start = date(2030, 1, 7)
    r = await aisha.post("/v1/reminder-schedules", {"conversation_id": lconv["id"], "source_kind": "medication_instruction",
                                                    "source_id": med["id"], "local_times": list(times),
                                                    "start_date": start.isoformat(),
                                                    "end_date": (start + timedelta(days=days - 1)).isoformat()})
    assert r.status_code == 200, r.text
    rem = r.json()
    assert rem["status"] == "draft" and rem["patient_text"].startswith("用药提醒")
    return med, rem


async def test_reminder_approval_binds_content(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=ZoneInfo("Asia/Singapore")))
    med, rem = await _med_schedule(aisha, lconv)
    # Patient can't see draft schedules.
    assert (await lin.get(f"/v1/conversations/{lconv['id']}/reminder-schedules")).json() == []
    e = (await aisha.patch(f"/v1/reminder-schedules/{rem['id']}", {"expected_revision": 1, "local_times": ["09:00"]})).json()
    r = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    assert r.status_code == 409
    r = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": e["revision"], "content_hash": e["content_hash"]})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["next_due_at"].startswith("2030-01-07T01:00")  # 09:00 SGT
    # Approved schedules are not editable (new schedule needed).
    assert (await aisha.patch(f"/v1/reminder-schedules/{rem['id']}", {"expected_revision": 2, "staff_text": "x"})).status_code == 409


async def test_R01_restart_and_concurrent_ticks_deliver_once(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    sgt = ZoneInfo("Asia/Singapore")
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=sgt))
    med, rem = await _med_schedule(aisha, lconv)
    await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    await _set_clock(datetime(2030, 1, 7, 8, 31, tzinfo=sgt))
    await asyncio.gather(R.tick(), R.tick(), R.tick())  # three workers racing
    await R.tick()  # "restart"
    await asyncio.gather(dispatch_pending(), dispatch_pending())
    await dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    rem_msgs = [m for m in msgs if m["origin"] == "reminder"]
    assert len(rem_msgs) == 1 and rem_msgs[0]["text"] == rem["patient_text"]
    assert rem_msgs[0]["card"]["delayed"] is False
    s = (await aisha.get(f"/v1/conversations/{lconv['id']}/reminder-schedules")).json()[0]
    assert s["next_due_at"].startswith("2030-01-08T00:30")


async def test_R02_source_change_invalidates_future_occurrences(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    sgt = ZoneInfo("Asia/Singapore")
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=sgt))
    med, rem = await _med_schedule(aisha, lconv)
    await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    # Due occurrence is queued, then the instruction changes before dispatch.
    await _set_clock(datetime(2030, 1, 7, 8, 31, tzinfo=sgt))
    await R.tick()
    r = await aisha.post(f"/v1/record-facts/{med['id']}/supersede", {"expected_version": med["version"],
                                                                      "content": "Take 1 tablet three times a day."})
    assert r.status_code == 200
    await dispatch_pending()
    s = (await aisha.get(f"/v1/conversations/{lconv['id']}/reminder-schedules")).json()[0]
    assert s["status"] == "invalidated" and s["next_due_at"] is None
    await _set_clock(datetime(2030, 1, 8, 8, 31, tzinfo=sgt))
    await R.tick()
    await dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    assert not any(m["origin"] == "reminder" for m in msgs)
    # Appointment reminders are invalidated by reschedule too.
    appt = (await aisha.get(f"/v1/patients/{lconv['patient_id']}/context")).json()["appointments"][0]
    await _set_clock(datetime.now(sgt))
    ar = (await aisha.post("/v1/reminder-schedules", {"conversation_id": lconv["id"], "source_kind": "appointment",
                                                      "source_id": appt["id"], "local_times": ["09:00"],
                                                      "start_date": date.today().isoformat(),
                                                      "end_date": (date.today() + timedelta(days=5)).isoformat()})).json()
    await aisha.post(f"/v1/reminder-schedules/{ar['id']}/approve", {"expected_revision": 1, "content_hash": ar["content_hash"]})
    slot = next(s for s in (await aisha.get(f"/v1/appointments/availability?conversation_id={lconv['id']}")).json() if s["available"])
    a = (await aisha.post("/v1/action-proposals", {"conversation_id": lconv["id"], "tool": "reschedule",
                                                   "appointment_id": appt["id"], "slot_id": slot["id"],
                                                   "staff_attestation": "Agreed"})).json()
    await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]})
    s = next(x for x in (await aisha.get(f"/v1/conversations/{lconv['id']}/reminder-schedules")).json() if x["id"] == ar["id"])
    assert s["status"] == "invalidated"


async def test_R03_offline_catchup_no_flood(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    sgt = ZoneInfo("Asia/Singapore")
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=sgt))
    med, rem = await _med_schedule(aisha, lconv, times=("08:30", "19:30"), days=5)
    await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    # Worker "offline" for ~2.5 days; it comes back 10 minutes after the 08:30 dose on day 3.
    await _set_clock(datetime(2030, 1, 9, 8, 40, tzinfo=sgt))
    await R.tick()
    await dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    rem_msgs = [m for m in msgs if m["origin"] == "reminder"]
    assert len(rem_msgs) == 1 and rem_msgs[0]["card"]["delayed"] is True  # only the in-window one, labelled delayed
    s = (await aisha.get(f"/v1/conversations/{lconv['id']}/reminder-schedules")).json()[0]
    statuses = [o["status"] for o in s["occurrences"]]
    assert statuses.count("missed") == 4 and statuses.count("delayed") == 1
    assert "两" not in rem_msgs[0]["text"] or rem_msgs[0]["text"] == rem["patient_text"]  # fixed approved text only


async def test_patient_can_stop_reminders(login):
    lin, tan, aisha, ben, lconv, _ = await _ctx(login)
    sgt = ZoneInfo("Asia/Singapore")
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=sgt))
    med, rem = await _med_schedule(aisha, lconv)
    await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    r = await lin.post(f"/v1/reminder-schedules/{rem['id']}/stop")
    assert r.status_code == 200 and r.json()["status"] == "stopped"
    await _set_clock(datetime(2030, 1, 7, 8, 31, tzinfo=sgt))
    await R.tick()
    await dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{lconv['id']}/messages")).json()["items"]
    assert not any(m["origin"] == "reminder" for m in msgs)
    _ = uuid
