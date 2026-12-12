"""Amendment B backend: interpreter listeners, staff-only insights, proactive appointment suggestions → offers."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from conftest import allow_captions, mark_online
from kiro_api.ai import adapters
from kiro_api.ai.adapters import MockDrafter, MockSummarizer, TextAI, TranslationResult, UnavailableAdapter
from kiro_api.db import session_scope
from kiro_api.domain import transcripts as T
from kiro_api.domain.calls import on_participant
from kiro_api.models import (
    ActionProposal,
    Appointment,
    AppointmentSlot,
    Call,
    Event,
    ReminderSchedule,
    Suggestion,
)
from sqlalchemy import select, update

TZ = ZoneInfo("Asia/Singapore")


class DictTranslator:
    name = "dict"

    def __init__(self, table):
        self.table = table

    async def translate(self, text, source, target, glossary=None):
        return TranslationResult(self.table.get(text, text), source, target, provider="dict")


async def _conv(c):
    """Mdm Lin's conversation (Nurse Aisha also has Mr Lim)."""
    convs = (await c.get("/v1/conversations")).json()
    return next(x for x in convs if x["patient"]["display_name"] == "Mdm Lin")


async def _suggestions(staff, conv_id):
    r = await staff.get(f"/v1/conversations/{conv_id}/suggestions")
    assert r.status_code == 200, r.text
    return r.json()


async def _events(conv_id, types):
    async with session_scope() as db:
        return (await db.execute(select(Event).where(Event.conversation_id == uuid.UUID(conv_id), Event.type.in_(types))
                                 .order_by(Event.sequence))).scalars().all()


async def _local(iso):
    from datetime import datetime

    return datetime.fromisoformat(iso).astimezone(TZ)


# ---------------------------------------------------------------- interpreter


async def test_interpreter_toggle_participants_only_and_active_rules(login, drain):
    lin, aisha, ben, chen = await login("lin"), await login("aisha"), await login("ben"), await login("chen")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    v = call["version"]
    r = (await lin.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})).json()
    assert r["interpreter_listeners"] == [lin.me["id"]] and r["interpreter_active_for"] == []
    assert r["version"] == v  # does not invalidate the nurse's accept
    n_events = len(await _events(conv["id"], ["call.state.changed"]))
    await lin.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})  # idempotent: no new event
    assert len(await _events(conv["id"], ["call.state.changed"])) == n_events
    # not on the call -> 404 (even Dr Chen, who can see the conversation)
    assert (await chen.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})).status_code == 404
    assert (await ben.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})).status_code == 404
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": v})).json()
    async with session_scope() as db:
        c = await db.get(Call, uuid.UUID(call["id"]))
        room = c.room_name
    for uid in (lin.me["id"], aisha.me["id"]):
        async with session_scope() as db:
            await on_participant(db, room, f"user:{uid}", True)
    r = (await aisha.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})).json()
    assert r["status"] == "active" and set(r["interpreter_listeners"]) == {lin.me["id"], aisha.me["id"]}
    assert r["interpreter_active_for"] == []  # no caption consent yet
    await lin.post(f"/v1/calls/{call['id']}/transcription-consent", {"consent": True})
    r = (await aisha.post(f"/v1/calls/{call['id']}/transcription-consent", {"consent": True})).json()
    assert set(r["interpreter_active_for"]) == {lin.me["id"], aisha.me["id"]}
    r = (await lin.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": False})).json()
    assert r["interpreter_active_for"] == [aisha.me["id"]]
    r = (await lin.post(f"/v1/calls/{call['id']}/transcription-consent", {"consent": False})).json()
    assert r["interpreter_active_for"] == []
    await lin.post(f"/v1/calls/{call['id']}/end")
    assert (await lin.post(f"/v1/calls/{call['id']}/interpreter", {"enabled": True})).status_code == 409
    await drain()


# ---------------------------------------------------------------- detection


async def test_patient_chat_creates_staff_only_suggestion(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})
    await drain()
    sg = await _suggestions(aisha, conv["id"])
    assert len(sg) == 1
    s = sg[0]
    assert s["status"] == "pending" and s["tool"] == "reschedule" and s["requested_by"] == "patient"
    assert s["trigger_source"] == "chat" and s["trigger_quote"] == "我想改到星期四下午"
    local = await _local(s["starts_at"])
    assert local.weekday() == 3 and local.hour == 15 and s["matches_preference"] is True
    assert s["preference"]["weekdays"] == [3] and s["preference"]["part_of_day"] == "afternoon"
    assert s["appointment_kind"] == "Follow-up review" and s["previous_starts_at"]
    # staff list shows the count
    assert (await aisha.get(f"/v1/conversations/{conv['id']}")).json()["open_suggestions"] == 1
    # patients never see suggestions: 404 and no patient-audience events, no offer message
    assert (await lin.get(f"/v1/conversations/{conv['id']}/suggestions")).status_code == 404
    assert (await lin.get(f"/v1/conversations/{conv['id']}")).json()["open_suggestions"] == 0
    evs = await _events(conv["id"], ["suggestion.updated", "insights.updated", "offer.updated"])
    assert evs and all(e.audience == "staff" for e in evs)
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert not any(m["offer"] for m in msgs)


async def test_nurse_chat_creates_suggestion(login, drain):
    aisha = await login("aisha")
    conv = await _conv(aisha)
    await aisha.post(f"/v1/conversations/{conv['id']}/messages", {"text": "Can we move it to Thursday afternoon?"})
    await drain()
    (s,) = await _suggestions(aisha, conv["id"])
    assert s["tool"] == "reschedule" and s["requested_by"] == "staff"
    assert (await _local(s["starts_at"])).weekday() == 3


async def test_non_scheduling_messages_create_nothing(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    for t in ("我要换药", "我大约三点吃药", "When is my appointment?", "change my medicine please"):
        await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": t})
    await drain()
    assert await _suggestions(aisha, conv["id"]) == []


async def test_call_segment_creates_suggestion(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    await mark_online("nurse.aisha@demo.kiro")
    conv = await _conv(lin)
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    adapters.set_override(TextAI(DictTranslator({"我想改到星期四下午": "I'd like to change it to Thursday afternoon"}),
                                 MockDrafter(), MockSummarizer(), UnavailableAdapter("x"), "live", "test"))
    s = await T.open_segment(uuid.UUID(call["id"]), uuid.UUID(lin.me["id"]), "patient", None, "zh", "test")
    await T.finalize_segment(s, "我想改到星期四下午")
    await T.translate_segment(s)
    await drain()
    (sg,) = await _suggestions(aisha, conv["id"])
    assert sg["trigger_source"] == "call" and sg["tool"] == "reschedule"
    assert sg["evidence"][0]["english"] == "I'd like to change it to Thursday afternoon"


async def test_companion_turn_creates_suggestion(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    assert (await lin.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True})).status_code == 200
    sid = (await lin.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    r = await lin.post(f"/v1/companion/sessions/{sid}/messages", {"text": "护士可以帮我把预约改到星期五上午吗？"})
    assert r.status_code == 200
    await drain()
    (sg,) = await _suggestions(aisha, conv["id"])
    assert sg["trigger_source"] == "companion" and sg["tool"] == "reschedule"
    local = await _local(sg["starts_at"])
    assert local.weekday() == 4 and local.hour < 12


async def test_new_evidence_updates_open_suggestion_without_duplicates(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})
    await drain()
    (a,) = await _suggestions(aisha, conv["id"])
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})  # same request again
    await drain()
    (b,) = await _suggestions(aisha, conv["id"])
    assert b["id"] == a["id"] and b["revision"] == a["revision"] and len(b["evidence"]) == 2
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "Can I change it to Friday morning instead?"})
    await drain()
    (c,) = await _suggestions(aisha, conv["id"])
    assert c["id"] == a["id"] and c["revision"] == a["revision"] + 1
    assert (await _local(c["starts_at"])).weekday() == 4
    # the old revision can no longer be sent
    r = await aisha.post(f"/v1/suggestions/{a['id']}/send", {"expected_revision": a["revision"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "revision_conflict"


async def test_dismissed_request_is_not_raised_again(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})
    await drain()
    (a,) = await _suggestions(aisha, conv["id"])
    assert (await aisha.post(f"/v1/suggestions/{a['id']}/dismiss", {"expected_revision": a["revision"]})).json()["status"] == "dismissed"
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})
    await drain()
    assert [x["status"] for x in await _suggestions(aisha, conv["id"])] == ["dismissed"]
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "那改到星期五上午可以吗？"})  # materially new
    await drain()
    assert sorted(x["status"] for x in await _suggestions(aisha, conv["id"])) == ["dismissed", "pending"]


# ---------------------------------------------------------------- send → accept → booked + reminders


async def _pending(lin, aisha, drain, text="我想改到星期四下午"):
    conv = await _conv(lin)
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": text})
    await drain()
    (s,) = await _suggestions(aisha, conv["id"])
    return conv, s


async def test_send_then_accept_books_and_activates_reminders(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain)
    before = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]
    # patient cannot respond to an unsent suggestion; staff cannot respond at all
    assert (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-unsent-1"})).status_code == 404
    sent = (await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})).json()
    assert sent["status"] == "offered" and sent["offer_text"].startswith("护士可以把您的") and sent["offer_text_en"]
    assert [(p["local_time"]) for p in sent["reminder_plan"]] == ["10:00", "08:00"]
    assert (await aisha.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-staff-1"})).status_code == 404
    # the patient now sees the offer card in chat, with live status
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    offer_msgs = [m for m in msgs if m["offer"]]
    assert len(offer_msgs) == 1 and offer_msgs[0]["origin"] == "offer"
    offer = offer_msgs[0]["offer"]
    assert offer["status"] == "offered" and offer["text"] == sent["offer_text"] and offer["language"] == "zh"
    template = offer["text"].replace(sent["clinician"], "").replace(sent["location"], "")  # seed names are data
    for bad in ("mock", "demo", "synthetic", "Mock", "Demo", "模拟", "示范"):
        assert bad not in template and bad not in sent["offer_text_en"].replace(sent["clinician"], "").replace(sent["location"], "")
    assert any(e.audience == "all" for e in await _events(conv["id"], ["offer.updated"]))
    # accept (patient confirmation) → gateway → booked + reminders
    r = (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-accept-1"})).json()
    assert r["offer"]["status"] == "booked" and r["duplicate"] is False
    after = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]
    assert after["starts_at"] != before["starts_at"] and (await _local(after["starts_at"])).weekday() == 3
    async with session_scope() as db:
        sg = await db.get(Suggestion, uuid.UUID(s["id"]))
        act = await db.get(ActionProposal, sg.action_id)
        assert act.status == "succeeded" and act.approval_id == sg.approval_id
        assert act.patient_confirmation_message_id == sg.response_message_id
        rems = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.source_kind == "appointment")
                                 .order_by(ReminderSchedule.start_date))).scalars().all()
        appt = await db.get(Appointment, sg.appointment_id)
    assert [r.status for r in rems] == ["approved", "approved"] and all(r.approval_id == sg.approval_id for r in rems)
    appt_day = appt.starts_at.astimezone(TZ).date()
    assert [(r.start_date, r.local_times) for r in rems] == [(appt_day - timedelta(days=1), ["10:00"]), (appt_day, ["08:00"])]
    assert all(r.source_version == appt.version and r.patient_language == "zh" for r in rems)
    assert len((await lin.get(f"/v1/conversations/{conv['id']}/reminder-schedules")).json()) == 2
    # chat: patient's confirmation + fixed booking confirmation
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert any(m["card"] and m["card"].get("type") == "offer_response" and m["sender_role"] == "patient" for m in msgs)
    assert any(m["origin"] == "action_result" and m["card"]["status"] == "rescheduled" for m in msgs)
    # idempotent retry; a different key is a conflict
    r2 = (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-accept-1"})).json()
    assert r2["duplicate"] is True and r2["offer"]["status"] == "booked"
    r3 = await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-accept-2"})
    assert r3.status_code == 409
    # saying the same thing again right after booking does not raise a new suggestion
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我想改到星期四下午"})
    await drain()
    assert [x["status"] for x in await _suggestions(aisha, conv["id"])] == ["booked"]


async def test_decline_keeps_booking_and_notifies_staff(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain)
    before = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]
    await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})
    r = (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "decline", "idempotency_key": "k-decline"})).json()
    assert r["offer"]["status"] == "declined"
    (x,) = await _suggestions(aisha, conv["id"])
    assert x["status"] == "declined" and x["responded_at"]
    assert (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]["starts_at"] == before["starts_at"]


async def test_send_with_slot_override_and_dismiss_after_send_withdraws(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain)
    assert s["alternatives"], "staff get a few other free slots to choose from"
    alt = s["alternatives"][0]
    sent = (await aisha.post(f"/v1/suggestions/{s['id']}/send",
                             {"expected_revision": s["revision"], "slot_id": alt["id"]})).json()
    assert sent["slot_id"] == alt["id"] and sent["status"] == "offered"
    d = (await aisha.post(f"/v1/suggestions/{s['id']}/dismiss", {})).json()
    assert d["status"] == "dismissed"
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert [m["offer"]["status"] for m in msgs if m["offer"]] == ["withdrawn"]
    r = await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-late-1"})
    assert r.status_code == 409


async def test_slot_taken_at_accept_fails_and_reproposes(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain)
    before = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]
    await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})
    async with session_scope() as db:  # someone else takes the slot before the patient answers
        other = (await db.execute(select(Appointment).where(Appointment.kind == "Medication review"))).scalar_one()
        await db.execute(update(AppointmentSlot).where(AppointmentSlot.id == uuid.UUID(s["slot_id"]))
                         .values(reserved_by=other.id, version=AppointmentSlot.version + 1))
    r = (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-race-1"})).json()
    assert r["offer"]["status"] == "failed"
    rows = await _suggestions(aisha, conv["id"])
    new = [x for x in rows if x["status"] == "pending"]
    failed = [x for x in rows if x["status"] == "failed"]
    assert len(new) == 1 and len(failed) == 1 and new[0]["supersedes_id"] == s["id"]
    assert new[0]["slot_id"] != s["slot_id"] and "could not be booked" in new[0]["rationale"]
    assert failed[0]["failure_reason"]
    assert (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]["starts_at"] == before["starts_at"]


async def test_cancel_suggestion_has_no_reminders(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain, text="请帮我取消预约")
    assert s["tool"] == "cancel" and s["slot_id"] is None
    sent = (await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})).json()
    assert sent["reminder_plan"] == []
    r = (await lin.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-cancel-1"})).json()
    assert r["offer"]["status"] == "booked"  # the requested change went through
    assert (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]["status"] == "cancelled"


async def test_other_staff_and_patients_cannot_touch_suggestions(login, drain):
    lin, aisha, ben, tan = await login("lin"), await login("aisha"), await login("ben"), await login("tan")
    conv, s = await _pending(lin, aisha, drain)
    assert (await ben.get(f"/v1/conversations/{conv['id']}/suggestions")).status_code == 404
    assert (await ben.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})).status_code == 404
    assert (await lin.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})).status_code == 404
    await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})
    assert (await tan.post(f"/v1/offers/{s['id']}/respond", {"response": "accept", "idempotency_key": "k-tan-0001"})).status_code == 404


# ---------------------------------------------------------------- insights


async def test_insights_are_staff_only(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    assert (await aisha.get(f"/v1/conversations/{conv['id']}/insights")).json()["status"] == "empty"
    await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我头有点痛，想改到星期四下午"})
    await drain()
    ins = (await aisha.get(f"/v1/conversations/{conv['id']}/insights")).json()
    assert ins["status"] == "ready" and ins["revision"] >= 1 and ins["summary"]
    assert ins["source_counts"]["messages"] >= 2 and ins["concerns"] and ins["follow_ups"]
    assert len(ins["key_points"]) <= 5 and len(ins["follow_ups"]) <= 4 and len(ins["concerns"]) <= 3
    assert (await lin.get(f"/v1/conversations/{conv['id']}/insights")).status_code == 404
    evs = await _events(conv["id"], ["insights.updated"])
    assert evs and all(e.audience == "staff" for e in evs)


async def test_patient_socket_replay_excludes_staff_only_amendment_b_events(login, drain):
    """Replay path used by the WebSocket: a patient never receives suggestion/insights events."""
    from kiro_api.ws import Conn  # noqa: F401  (Conn.can_see filters by audience server-side)

    lin, aisha = await login("lin"), await login("aisha")
    conv, s = await _pending(lin, aisha, drain)
    async with session_scope() as db:
        rows = (await db.execute(select(Event).where(Event.conversation_id == uuid.UUID(conv["id"]),
                                                     Event.audience == "all"))).scalars().all()
    assert not any(e.type in ("suggestion.updated", "insights.updated") for e in rows)
    assert not any(e.type == "offer.updated" for e in rows)  # nothing patient-visible before the staff tap


_ = date


async def test_manual_suggestion_without_slot_picks_earliest_free_and_chinese_kind(login, drain):
    lin, aisha = await login("lin"), await login("aisha")
    conv = await _conv(lin)
    appt = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()[0]
    r = await aisha.post(f"/v1/conversations/{conv['id']}/suggestions", {"tool": "reschedule", "appointment_id": appt["id"]})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["slot_id"] and s["starts_at"] != appt["starts_at"] and "Proposed:" not in s["rationale"]
    sent = (await aisha.post(f"/v1/suggestions/{s['id']}/send", {"expected_revision": s["revision"]})).json()
    assert "复诊" in sent["offer_text"] and "Follow-up review" not in sent["offer_text"]
