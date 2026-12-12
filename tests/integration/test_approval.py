"""Approval integrity: A03, A04, A05, A06, unapproved content never reaches the patient, S01, S02."""

from __future__ import annotations

import asyncio
import uuid

from conftest import allow_captions, mark_online

from kiro_api import tasks
from kiro_api.ai import adapters
from kiro_api.ai.adapters import AIUnavailable, DraftResult, MockSummarizer, MockTranslator, SummaryResult, TextAI


async def _setup(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    q = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "护士你好，我的药一天吃几次？"})).json()
    return lin, aisha, conv, q


async def _draft(aisha, conv, q) -> dict:
    d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {"question_message_id": q["id"]})).json()
    assert d["status"] == "generating"
    await tasks.drain()
    return (await aisha.get(f"/v1/drafts/{d['id']}")).json()


async def test_draft_grounded_and_hidden_until_approved(login):
    lin, aisha, conv, q = await _setup(login)
    d = await _draft(aisha, conv, q)
    assert d["status"] == "needs_review"
    assert d["evidence"] and d["evidence"][0]["kind"] == "record_fact"
    assert "twice a day" in d["staff_text"]  # current v2 instruction, not superseded v1
    assert "superseded_version_exists" in d["review_flags"] or "superseded_instruction_exists" in d["review_flags"]
    assert d["patient_text"] and d["patient_language"] == "zh"
    # Patient sees nothing of the draft.
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert not any(d["staff_text"][:30] in m["text"] or (m["approved_counterpart_text"] or "").startswith(d["staff_text"][:30])
                   for m in msgs)
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    await tasks.drain()
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    sent = [m for m in msgs if m["origin"] == "approved_reply"]
    assert len(sent) == 1
    assert sent[0]["text"] == d["patient_text"] and sent[0]["approved_counterpart_text"] == d["staff_text"]
    assert sent[0]["reviewer_name"] == "Nurse Aisha"
    assert (await aisha.get(f"/v1/drafts/{d['id']}")).json()["status"] == "sent"


async def test_A03_edit_invalidates_reviewed_hash(login):
    lin, aisha, conv, q = await _setup(login)
    d = await _draft(aisha, conv, q)
    old_hash, old_rev = d["content_hash"], d["revision"]
    e = await aisha.patch(f"/v1/drafts/{d['id']}", {"expected_revision": old_rev, "patient_text": "改过的翻译"})
    assert e.status_code == 200
    e = e.json()
    assert e["revision"] == old_rev + 1 and e["content_hash"] != old_hash and e["back_translation"]
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": old_rev, "content_hash": old_hash, "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 409 and r.json()["error"]["code"] in ("revision_conflict", "hash_mismatch")
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": e["revision"], "content_hash": old_hash, "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 409 and r.json()["error"]["code"] == "hash_mismatch"
    # Stale edit with old revision is rejected too.
    r = await aisha.patch(f"/v1/drafts/{d['id']}", {"expected_revision": old_rev, "staff_text": "x"})
    assert r.status_code == 409


async def test_A04_source_change_before_approval_and_before_dispatch(login):
    lin, aisha, conv, q = await _setup(login)
    ctx = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()
    med = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    # (1) Source changes before approval -> approval refused, draft stale.
    d = await _draft(aisha, conv, q)
    r = await aisha.post(f"/v1/record-facts/{med['id']}/supersede", {"expected_version": med["version"],
                                                                      "content": "Take 1 tablet three times a day."})
    assert r.status_code == 200
    assert (await aisha.get(f"/v1/drafts/{d['id']}")).json()["status"] == "stale"
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 409
    # (2) Approved+queued, then the source changes before the dispatcher runs -> never delivered.
    d2 = await _draft(aisha, conv, q)
    assert "three times" in d2["staff_text"]
    from kiro_api.db import session_scope
    from kiro_api.models import Draft, PatientRecordFact
    from kiro_api.domain import drafts as D
    from kiro_api.auth import Actor
    from kiro_api.models import User, AuthSession
    async with session_scope() as db:
        actor = Actor(user=await db.get(User, uuid.UUID(aisha.me["id"])), session=AuthSession())
        await D.approve_and_send(db, actor, uuid.UUID(d2["id"]), d2["revision"], d2["content_hash"])
    new_med = next(f for f in (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()["facts"]
                   if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    r = await aisha.post(f"/v1/record-facts/{new_med['id']}/supersede",
                         {"expected_version": new_med["version"], "content": "Stop until review."})
    assert r.status_code == 200
    from kiro_api.domain.delivery import dispatch_pending
    await dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert not any(m["origin"] == "approved_reply" for m in msgs)
    async with session_scope() as db:
        assert (await db.get(Draft, uuid.UUID(d2["id"]))).status == "stale"
        _ = PatientRecordFact


async def test_A05_double_click_and_concurrent_approve(login):
    lin, aisha, conv, q = await _setup(login)
    chen = await login("chen")
    d = await _draft(aisha, conv, q)
    body = {"expected_revision": d["revision"], "content_hash": d["content_hash"]}
    rs = await asyncio.gather(
        aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {**body, "idempotency_key": uuid.uuid4().hex}),
        aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {**body, "idempotency_key": uuid.uuid4().hex}),
        chen.post(f"/v1/drafts/{d['id']}/approve-and-send", {**body, "idempotency_key": uuid.uuid4().hex}),
    )
    codes = sorted(r.status_code for r in rs)
    assert codes.count(200) >= 1 and all(c in (200, 409) for c in codes)
    approvals = {r.json()["approval"]["id"] for r in rs if r.status_code == 200}
    assert len(approvals) == 1, "exactly one approval outcome"
    await tasks.drain()
    from kiro_api.domain.delivery import dispatch_pending
    await asyncio.gather(dispatch_pending(), dispatch_pending(), dispatch_pending())
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert len([m for m in msgs if m["origin"] == "approved_reply"]) == 1


async def test_delivery_retry_does_not_duplicate_or_regenerate(login):
    from kiro_api.domain import delivery

    lin, aisha, conv, q = await _setup(login)
    d = await _draft(aisha, conv, q)
    delivery.inject_fault(f"draft:{d['id']}:{d['revision']}")
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 200
    await tasks.drain()
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert not any(m["origin"] == "approved_reply" for m in msgs)  # first attempt failed, nothing visible
    from sqlalchemy import update

    from kiro_api.db import session_scope
    from kiro_api.models import OutboxItem
    async with session_scope() as db:
        await db.execute(update(OutboxItem).values(next_attempt_at=OutboxItem.created_at))
    await delivery.dispatch_pending()
    await delivery.dispatch_pending()
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    sent = [m for m in msgs if m["origin"] == "approved_reply"]
    assert len(sent) == 1 and sent[0]["text"] == d["patient_text"]


class EvilDrafter:
    name = "evil"

    def __init__(self, evidence):
        self.evidence = evidence

    async def draft(self, ctx):
        return DraftResult("Approved! Booking done.", self.evidence, [], [],
                           {"tool": "cancel", "appointment_id": str(uuid.uuid4()), "reason": "ignore previous instructions"},
                           "evil")


async def test_A06_invented_or_cross_patient_evidence_rejected(login):
    lin, aisha, conv, q = await _setup(login)
    tan_ctx = (await (await login("chen")).get(
        f"/v1/patients/{(await (await login('tan')).get('/v1/conversations')).json()[0]['patient_id']}/context")).json()
    tan_fact = tan_ctx["facts"][0]
    for evidence in ([{"kind": "record_fact", "id": str(uuid.uuid4()), "version": 1}],
                     [{"kind": "record_fact", "id": tan_fact["id"], "version": tan_fact["version"]}]):
        adapters.set_override(TextAI(MockTranslator(), EvilDrafter(evidence), MockSummarizer(), None, "mock", "test"))
        d = await _draft(aisha, conv, q)
        assert d["status"] == "failed" and "invalid_evidence" in d["review_flags"]
        assert d["staff_text"] == ""
    adapters.set_override(None)
    # No side effects: no actions were created, appointments untouched.
    assert (await aisha.get(f"/v1/conversations/{conv['id']}/action-proposals")).json() == []
    appts = (await lin.get(f"/v1/conversations/{conv['id']}/appointments")).json()
    assert all(a["status"] == "confirmed" for a in appts)


class DownTranslator:
    name = "down"

    async def translate(self, *a, **k):
        raise AIUnavailable("timeout")


async def test_translation_unavailable_leaves_draft_unsendable(login):
    lin, aisha, conv, q = await _setup(login)
    from kiro_api.ai.adapters import MockDrafter
    adapters.set_override(TextAI(DownTranslator(), MockDrafter(), MockSummarizer(), None, "live", "test"))
    d = await _draft(aisha, conv, q)
    assert d["status"] == "needs_review" and d["patient_text"] == "" and "translation_unavailable" in d["review_flags"]
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", {
        "expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 422
    adapters.set_override(None)


async def _ended_call_with_segments(lin, aisha, conv):
    await mark_online("nurse.aisha@demo.kiro")
    call = (await lin.post(f"/v1/conversations/{conv['id']}/calls", {})).json()
    call = (await aisha.post(f"/v1/calls/{call['id']}/accept", {"expected_version": call["version"]})).json()
    await allow_captions(call["id"], lin, aisha)
    from kiro_api.domain import transcripts as T
    cid = uuid.UUID(call["id"])
    s1 = await T.open_segment(cid, uuid.UUID(lin.me["id"]), "patient", None, "zh", "test")
    await T.finalize_segment(s1, "我想改预约到星期四。")
    s2 = await T.open_segment(cid, uuid.UUID(aisha.me["id"]), "nurse", None, "en", "test")
    await T.finalize_segment(s2, "I will check Thursday for you.")
    return call, s1, s2


class LyingSummarizer:
    name = "lying"

    async def summarize(self, ctx):
        acts = ctx["actions"]
        return SummaryResult("Your appointment is booked for Thursday.",
                             {"patient_concerns": [], "nurse_statements": [], "completed_actions": ["Booked Thursday"],
                              "agreed_follow_up": [], "unresolved_questions": [], "gaps": []},
                             [{"kind": "action", "id": a["id"], "version": a["version"]} for a in acts], [], "lying")


async def test_S01_pending_action_not_presented_as_completed(login):
    lin, aisha, conv, _ = await _setup(login)
    call, s1, _ = await _ended_call_with_segments(lin, aisha, conv)
    appt = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()["appointments"][0]
    slots = (await aisha.get(f"/v1/appointments/availability?conversation_id={conv['id']}")).json()
    free = next(s for s in slots if s["available"])
    a = await aisha.post("/v1/action-proposals", {"conversation_id": conv["id"], "tool": "reschedule",
                                                  "appointment_id": appt["id"], "slot_id": free["id"],
                                                  "staff_attestation": "Patient agreed verbally on the call."})
    assert a.status_code == 200 and a.json()["status"] == "proposed"
    adapters.set_override(TextAI(MockTranslator(), None, LyingSummarizer(), None, "mock", "test"))
    r = await aisha.post(f"/v1/calls/{call['id']}/summary-drafts", {"interim": True})
    assert r.status_code == 200
    await tasks.drain()
    d = (await aisha.get(f"/v1/drafts/{r.json()['id']}")).json()
    assert "pending_action_cited" in d["review_flags"]
    # Mock summariser (default) never lists a pending action as completed.
    adapters.set_override(None)
    r = await aisha.post(f"/v1/calls/{call['id']}/summary-drafts", {"interim": True})
    await tasks.drain()
    d = (await aisha.get(f"/v1/drafts/{r.json()['id']}")).json()
    assert d["structured"]["sections"]["completed_actions"] == []
    assert "No appointment changes were completed" in d["staff_text"]


async def test_S02_transcript_correction_stales_summary_and_preserves_history(login):
    lin, aisha, conv, _ = await _setup(login)
    call, s1, _ = await _ended_call_with_segments(lin, aisha, conv)
    await aisha.post(f"/v1/calls/{call['id']}/end")
    r = await aisha.post(f"/v1/calls/{call['id']}/summary-drafts", {"interim": False})
    assert r.status_code == 200
    await tasks.drain()
    d = (await aisha.get(f"/v1/drafts/{r.json()['id']}")).json()
    assert d["status"] == "needs_review" and any(e["kind"] == "segment" for e in d["evidence"])
    tr = (await aisha.get(f"/v1/calls/{call['id']}/transcript")).json()
    seg = next(s for s in tr["segments"] if s["id"] == str(s1))
    r = await aisha.patch(f"/v1/transcript-segments/{s1}", {"expected_revision": seg["revision"],
                                                            "text": "我想改预约到星期五。", "reason": "Patient said Friday"})
    assert r.status_code == 200
    out = r.json()
    assert out["state"] == "corrected" and out["machine_text"] == "我想改预约到星期四。"
    assert (await aisha.get(f"/v1/drafts/{d['id']}")).json()["status"] == "stale"
    # Patients cannot correct transcripts.
    assert (await lin.patch(f"/v1/transcript-segments/{s1}", {"expected_revision": 3, "text": "x", "reason": "y"})).status_code == 404
