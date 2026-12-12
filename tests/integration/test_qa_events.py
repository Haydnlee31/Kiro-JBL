"""QA (Section 15, rule 7): examine what a PATIENT socket actually receives (replay path in kiro_api.ws._subscribe).

Staff-only data (drafts, record facts, action proposals, unapproved schedules, review flags, staff notes, provider
diagnostics) must never be in an audience="all" event.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import allow_captions, mark_online
from kiro_api import tasks
from kiro_api import ws as wsmod
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain import transcripts as T
from kiro_api.domain.delivery import dispatch_pending
from kiro_api.models import User

SGT = ZoneInfo("Asia/Singapore")


class _FakeWS:
    pass


async def _patient_events(client, conv_id: str) -> list[dict]:
    async with session_scope() as db:
        user = await db.get(User, uuid.UUID(client.me["id"]))
    conn = wsmod.Conn(_FakeWS(), user, uuid.uuid4(), {uuid.UUID(conv_id)})
    await wsmod._subscribe(conn, {conv_id: 0})
    out = []
    while not conn.queue.empty():
        f = conn.queue.get_nowait()
        if f["type"] == "event":
            out.append(f["event"])
    return out


async def _set_clock(at: datetime):
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "fixed", "at": at.isoformat()})


async def _med(aisha, conv):
    ctx = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()
    return next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")


async def _draft_reminder(aisha, conv, staff_text="UNAPPROVED-REMINDER-TEXT"):
    med = await _med(aisha, conv)
    r = (await aisha.post("/v1/reminder-schedules", {"conversation_id": conv["id"], "source_kind": "medication_instruction",
                                                     "source_id": med["id"], "local_times": ["08:30"],
                                                     "start_date": "2030-01-07", "end_date": "2030-01-09"})).json()
    r = (await aisha.patch(f"/v1/reminder-schedules/{r['id']}", {"expected_revision": r["revision"],
                                                                "staff_text": staff_text,
                                                                "patient_text": staff_text + "-ZH"})).json()
    assert r["status"] == "draft"
    return med, r


async def test_invalidated_draft_reminder_not_visible_to_patient(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=SGT))
    med, rem = await _draft_reminder(aisha, conv)
    r = await aisha.post(f"/v1/record-facts/{med['id']}/supersede", {"expected_version": med["version"], "content": "New."})
    assert r.status_code == 200
    evs = await _patient_events(lin, conv["id"])
    leaked_events = [e for e in evs if "UNAPPROVED-REMINDER-TEXT" in json.dumps(e, ensure_ascii=False)]
    listed = (await lin.get(f"/v1/conversations/{conv['id']}/reminder-schedules")).json()
    assert leaked_events == [] and listed == []


async def test_cancelled_draft_reminder_not_visible_to_patient(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=SGT))
    _, rem = await _draft_reminder(aisha, conv)
    assert (await aisha.post(f"/v1/reminder-schedules/{rem['id']}/cancel")).status_code == 200
    evs = await _patient_events(lin, conv["id"])
    assert not [e for e in evs if "UNAPPROVED-REMINDER-TEXT" in json.dumps(e, ensure_ascii=False)]
    assert (await lin.get(f"/v1/conversations/{conv['id']}/reminder-schedules")).json() == []


async def test_draft_reminder_hidden_while_draft(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=SGT))
    _, rem = await _draft_reminder(aisha, conv)
    evs = await _patient_events(lin, conv["id"])
    assert not [e for e in evs if "UNAPPROVED-REMINDER-TEXT" in json.dumps(e, ensure_ascii=False)]
    assert (await lin.post(f"/v1/reminder-schedules/{rem['id']}/stop")).status_code == 404


STAFF_ONLY_KEYS = {"staff_text", "evidence", "review_flags", "missing_information", "back_translation", "arguments",
                   "entity_versions", "staff_attestation", "failure_reason", "prompt_version", "generator"}


def _walk_keys(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", k
            yield from _walk_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for x in obj:
            yield from _walk_keys(x, path)


async def test_full_journey_patient_stream_has_no_staff_only_data(login):
    """Run a broad journey (chat, call+captions, drafts incl. edited/rejected, summary, action, reminders, record
    update) and inspect every event a patient socket would replay."""
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    await mark_online("nurse.aisha@demo.kiro")
    q = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我的药一天吃几次？"})).json()
    # Call with captions.
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    cid = uuid.UUID(call["id"])
    s1 = await T.open_segment(cid, uuid.UUID(lin.me["id"]), "patient", None, "zh", "test")
    await T.finalize_segment(s1, "我想改预约。")
    await T.translate_segment(s1)
    await aisha.post(f"/v1/calls/{call['id']}/end")
    # Rejected draft, edited-but-unsent draft, sent draft.
    secrets = []
    for i in range(3):
        d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {"question_message_id": q["id"]})).json()
        await tasks.drain()
        d = (await aisha.get(f"/v1/drafts/{d['id']}")).json()
        if i == 0:
            d = (await aisha.patch(f"/v1/drafts/{d['id']}", {"expected_revision": d["revision"],
                                                             "staff_text": "REJECTED-DRAFT-TEXT"})).json()
            await aisha.post(f"/v1/drafts/{d['id']}/reject", {"expected_revision": d["revision"], "reason": "STAFF-NOTE"})
            secrets.append("REJECTED-DRAFT-TEXT")
        elif i == 1:
            e = (await aisha.patch(f"/v1/drafts/{d['id']}", {"expected_revision": d["revision"],
                                                             "staff_text": "UNSENT-DRAFT-EDIT"})).json()
            secrets.append("UNSENT-DRAFT-EDIT")
            _ = e
        else:
            await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
                "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    sd = (await aisha.post(f"/v1/calls/{call['id']}/summary-drafts", {"interim": False})).json()
    await tasks.drain()
    await dispatch_pending()
    # Action proposal (rejected) and record update.
    appt = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()["appointments"][0]
    a = (await aisha.post("/v1/action-proposals", {"conversation_id": conv["id"], "tool": "cancel",
                                                   "appointment_id": appt["id"],
                                                   "staff_attestation": "STAFF-ATTESTATION-SECRET"})).json()
    await aisha.post(f"/v1/action-proposals/{a['id']}/reject")
    evs = await _patient_events(lin, conv["id"])
    types = {e["type"] for e in evs}
    assert "draft.updated" not in types and "action.updated" not in types
    blob = json.dumps(evs, ensure_ascii=False)
    for s in secrets + ["STAFF-NOTE", "STAFF-ATTESTATION-SECRET", "Blood pressure follow-up", "no known drug allergies",
                        str(sd["id"])]:
        assert s not in blob, s
    bad_keys = sorted({p for e in evs for p, k in _walk_keys(e["payload"]) if k in STAFF_ONLY_KEYS
                       and not p.startswith(".message.")})  # message.* has approved counterpart only
    assert bad_keys == [], bad_keys
    # Message payloads: approved messages carry only the approved bilingual pair.
    for e in evs:
        if e["type"] == "message.created":
            m = e["payload"]["message"]
            assert m["origin"] in ("human", "approved_reply", "approved_summary", "action_result", "reminder", "call_event")


async def test_staff_correction_note_not_sent_to_patient(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    await mark_online("nurse.aisha@demo.kiro")
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    s = await T.open_segment(uuid.UUID(call["id"]), uuid.UUID(lin.me["id"]), "patient", None, "zh", "test")
    await T.finalize_segment(s, "我想改预约到星期四。")
    tr = (await aisha.get(f"/v1/calls/{call['id']}/transcript")).json()
    rev = tr["segments"][0]["revision"]
    r = await aisha.patch(f"/v1/transcript-segments/{s}", {"expected_revision": rev, "flagged": True,
                                                           "reason": "STAFF-ONLY: patient seems confused, check meds"})
    assert r.status_code == 200
    evs = await _patient_events(lin, conv["id"])
    assert "STAFF-ONLY" not in json.dumps(evs, ensure_ascii=False)
    assert "STAFF-ONLY" not in (await lin.get(f"/v1/calls/{call['id']}/transcript")).text
