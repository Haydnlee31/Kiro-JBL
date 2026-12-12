"""QA (Section 15): approval integrity probes for drafts, actions and reminders (Section 5 policy)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from kiro_api import tasks
from kiro_api.ai import adapters
from kiro_api.ai.adapters import AIUnavailable, MockSummarizer, MockTranslator, TextAI
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain.delivery import dispatch_pending
from kiro_api.models import Approval, ChatMessage, Draft, GatewayOperation, OutboxItem
from sqlalchemy import func, select

SGT = ZoneInfo("Asia/Singapore")


async def _setup(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv = (await lin.get("/v1/conversations")).json()[0]
    q = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "我的药一天吃几次？"})).json()
    return lin, aisha, conv, q


async def _draft(aisha, conv, q) -> dict:
    d = (await aisha.post(f"/v1/conversations/{conv['id']}/drafts", {"question_message_id": q["id"]})).json()
    await tasks.drain()
    return (await aisha.get(f"/v1/drafts/{d['id']}")).json()


def _approve_body(d, **over):
    return {"expected_revision": d["revision"], "content_hash": d["content_hash"], "idempotency_key": uuid.uuid4().hex,
            **over}


async def _patient_replies(lin, conv) -> list[dict]:
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    return [m for m in msgs if m["origin"] in ("approved_reply", "approved_summary")]


async def test_cannot_approve_rejected_failed_or_stale_drafts(login):
    lin, aisha, conv, q = await _setup(login)
    # Rejected.
    d = await _draft(aisha, conv, q)
    r = await aisha.post(f"/v1/drafts/{d['id']}/reject", {"expected_revision": d["revision"], "reason": "wrong"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", _approve_body(d))
    assert r.status_code == 409
    # Editing a rejected draft is refused too (cannot resurrect it into needs_review).
    r = await aisha.patch(f"/v1/drafts/{d['id']}", {"expected_revision": d["revision"], "staff_text": "resurrect"})
    assert r.status_code == 409

    # Failed (provider down).
    class Down:
        name = "down"

        async def draft(self, ctx):
            raise AIUnavailable("down")

    adapters.set_override(TextAI(MockTranslator(), Down(), MockSummarizer(), None, "mock", "test"))
    f = await _draft(aisha, conv, q)
    adapters.set_override(None)
    assert f["status"] == "failed"
    r = await aisha.post(f"/v1/drafts/{f['id']}/approve-and-send", _approve_body(f))
    assert r.status_code == 409
    r = await aisha.patch(f"/v1/drafts/{f['id']}", {"expected_revision": f["revision"], "staff_text": "manual text"})
    assert r.status_code == 409

    # Stale (source superseded).
    s = await _draft(aisha, conv, q)
    med = next(e for e in s["evidence"] if e["kind"] == "record_fact")
    r = await aisha.post(f"/v1/record-facts/{med['id']}/supersede", {"expected_version": med["version"], "content": "New."})
    assert r.status_code == 200
    r = await aisha.post(f"/v1/drafts/{s['id']}/approve-and-send", _approve_body(s))
    assert r.status_code == 409
    await tasks.drain()
    await dispatch_pending()
    assert await _patient_replies(lin, conv) == []


async def test_hash_from_old_revision_cannot_be_replayed_and_edit_after_queue_refused(login):
    lin, aisha, conv, q = await _setup(login)
    d1 = await _draft(aisha, conv, q)
    d2 = (await aisha.patch(f"/v1/drafts/{d1['id']}", {"expected_revision": d1["revision"],
                                                       "staff_text": "Please take it twice a day."})).json()
    assert d2["revision"] == d1["revision"] + 1
    # Every mix of old/new revision and hash is refused, except the exact current pair.
    for rev, h in ((d1["revision"], d1["content_hash"]), (d2["revision"], d1["content_hash"]),
                   (d1["revision"], d2["content_hash"]), (d2["revision"], "0" * 64)):
        r = await aisha.post(f"/v1/drafts/{d1['id']}/approve-and-send",
                             {"expected_revision": rev, "content_hash": h, "idempotency_key": uuid.uuid4().hex})
        assert r.status_code == 409, (rev, h, r.text)
    r = await aisha.post(f"/v1/drafts/{d1['id']}/approve-and-send", _approve_body(d2))
    assert r.status_code == 200
    # After queueing: edit / reject / re-approve with a *different* hash are refused.
    r = await aisha.patch(f"/v1/drafts/{d1['id']}", {"expected_revision": d2["revision"], "staff_text": "sneaky change"})
    assert r.status_code == 409
    r = await aisha.post(f"/v1/drafts/{d1['id']}/reject", {"expected_revision": d2["revision"], "reason": "x"})
    assert r.status_code == 409
    r = await aisha.post(f"/v1/drafts/{d1['id']}/approve-and-send", _approve_body(d2, content_hash="f" * 64))
    assert r.status_code == 409
    await tasks.drain()
    await dispatch_pending()
    sent = await _patient_replies(lin, conv)
    assert len(sent) == 1 and sent[0]["approved_counterpart_text"] == "Please take it twice a day."


async def test_concurrent_edit_and_approve_has_one_consistent_outcome(login):
    lin, aisha, conv, q = await _setup(login)
    chen = await login("chen")
    for _ in range(3):
        d = await _draft(aisha, conv, q)
        edit, appr = await asyncio.gather(
            chen.patch(f"/v1/drafts/{d['id']}", {"expected_revision": d["revision"], "staff_text": f"EDIT {d['id']}"}),
            aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", _approve_body(d)),
        )
        assert not (edit.status_code == 200 and appr.status_code == 200), (edit.text, appr.text)
        assert {edit.status_code, appr.status_code} <= {200, 409}
    await tasks.drain()
    await dispatch_pending()
    # Whatever was delivered is exactly an approved (unedited) payload: no "EDIT" text ever reaches the patient.
    for m in await _patient_replies(lin, conv):
        assert "EDIT" not in m["text"] and "EDIT" not in (m["approved_counterpart_text"] or "")


async def test_draft_with_cross_patient_evidence_cannot_be_approved(login):
    """Even if a draft somehow carries another patient's record as evidence, approval must refuse it."""
    from kiro_api.domain.drafts import compute_hash

    lin, aisha, conv, q = await _setup(login)
    chen, tan = await login("chen"), await login("tan")
    tconv = (await tan.get("/v1/conversations")).json()[0]
    tfact = (await chen.get(f"/v1/patients/{tconv['patient_id']}/context")).json()["facts"][0]
    d = await _draft(aisha, conv, q)
    async with session_scope() as db:
        row = await db.get(Draft, uuid.UUID(d["id"]))
        row.evidence = [{"kind": "record_fact", "id": tfact["id"], "version": tfact["version"], "label": "x", "quote": None}]
        row.content_hash = compute_hash(row)
    d = (await aisha.get(f"/v1/drafts/{d['id']}")).json()
    r = await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", _approve_body(d))
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_source"
    assert "Medicine B" not in r.text
    await dispatch_pending()
    assert await _patient_replies(lin, conv) == []


async def test_approval_retry_is_one_approval_one_outbox_one_message(login):
    lin, aisha, conv, q = await _setup(login)
    d = await _draft(aisha, conv, q)
    rs = [await aisha.post(f"/v1/drafts/{d['id']}/approve-and-send", _approve_body(d)) for _ in range(3)]
    assert [r.status_code for r in rs] == [200, 200, 200]
    assert [r.json()["duplicate"] for r in rs] == [False, True, True]
    await tasks.drain()
    await dispatch_pending()
    async with session_scope() as db:
        n_appr = (await db.execute(select(func.count()).select_from(Approval).where(Approval.entity_id == uuid.UUID(d["id"])))).scalar_one()
        n_ob = (await db.execute(select(func.count()).select_from(OutboxItem).where(
            OutboxItem.logical_key.like(f"draft:{d['id']}:%")))).scalar_one()
        n_msg = (await db.execute(select(func.count()).select_from(ChatMessage).where(
            ChatMessage.delivery_key.like(f"draft:{d['id']}:%")))).scalar_one()
    assert (n_appr, n_ob, n_msg) == (1, 1, 1)


# ---------------------------------------------------------------- actions


async def _action(aisha, lin, conv, tool="reschedule"):
    appt = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()["appointments"][0]
    slot = next(s for s in (await aisha.get(f"/v1/appointments/availability?conversation_id={conv['id']}")).json()
                if s["available"])
    ok = (await lin.post(f"/v1/conversations/{conv['id']}/messages", {"text": "好的，可以。"})).json()
    body = {"conversation_id": conv["id"], "tool": tool, "appointment_id": appt["id"],
            "patient_confirmation_message_id": ok["id"]}
    if tool != "cancel":
        body["slot_id"] = slot["id"]
    r = await aisha.post("/v1/action-proposals", body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_action_executes_once_sequential_and_concurrent(login):
    lin, aisha, conv, _ = await _setup(login)
    chen = await login("chen")
    a = await _action(aisha, lin, conv)
    rs = await asyncio.gather(
        aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]}),
        chen.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]}),
        aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]}),
    )
    codes = sorted(r.status_code for r in rs)
    assert codes == [200, 409, 409], [r.text for r in rs]
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"] + 2})
    assert r.status_code == 409
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/reject")
    assert r.json()["status"] == "succeeded"  # reject after execution is a no-op, never an undo
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    assert len([m for m in msgs if m["origin"] == "action_result"]) == 1
    async with session_scope() as db:
        n = (await db.execute(select(func.count()).select_from(GatewayOperation))).scalar_one()
        n_appr = (await db.execute(select(func.count()).select_from(Approval).where(Approval.entity_id == uuid.UUID(a["id"])))).scalar_one()
    assert n == 1 and n_appr == 1


async def test_rejected_or_stale_version_action_cannot_execute(login):
    lin, aisha, conv, _ = await _setup(login)
    a = await _action(aisha, lin, conv)
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/reject")
    assert r.json()["status"] == "rejected"
    r = await aisha.post(f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": r.json()["version"]})
    assert r.status_code == 409
    # Appointment changed after proposal (another action executed first) -> second proposal fails authoritatively.
    a1 = await _action(aisha, lin, conv, tool="cancel")
    a2 = await _action(aisha, lin, conv, tool="reschedule")
    r1 = await aisha.post(f"/v1/action-proposals/{a1['id']}/approve-and-execute", {"expected_version": a1["version"]})
    assert r1.json()["status"] == "succeeded"
    r2 = await aisha.post(f"/v1/action-proposals/{a2['id']}/approve-and-execute", {"expected_version": a2["version"]})
    assert r2.json()["status"] == "failed"
    msgs = (await lin.get(f"/v1/conversations/{conv['id']}/messages")).json()["items"]
    cards = [m["card"]["status"] for m in msgs if m["origin"] == "action_result"]
    assert cards == ["cancelled"]


async def test_patient_cannot_drive_any_approval(login):
    lin, aisha, conv, q = await _setup(login)
    d = await _draft(aisha, conv, q)
    a = await _action(aisha, lin, conv)
    for path, body in [
        (f"/v1/drafts/{d['id']}/approve-and-send", _approve_body(d)),
        (f"/v1/drafts/{d['id']}/reject", {"expected_revision": d["revision"], "reason": "x"}),
        (f"/v1/action-proposals/{a['id']}/approve-and-execute", {"expected_version": a["version"]}),
        (f"/v1/action-proposals/{a['id']}/reject", {}),
    ]:
        r = await lin.post(path, body)
        assert r.status_code == 404, (path, r.text)
        assert "staff_text" not in r.text and "arguments" not in r.text
    assert (await aisha.get(f"/v1/drafts/{d['id']}")).json()["status"] == "needs_review"


# ---------------------------------------------------------------- reminders


async def _set_clock(at: datetime):
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "fixed", "at": at.isoformat()})


async def _reminder(aisha, conv):
    ctx = (await aisha.get(f"/v1/patients/{conv['patient_id']}/context")).json()
    med = next(f for f in ctx["facts"] if f["fact_key"] == "med-demo-a" and f["status"] == "active")
    r = await aisha.post("/v1/reminder-schedules", {"conversation_id": conv["id"], "source_kind": "medication_instruction",
                                                    "source_id": med["id"], "local_times": ["08:30"],
                                                    "start_date": "2030-01-07", "end_date": "2030-01-09"})
    assert r.status_code == 200, r.text
    return med, r.json()


async def test_reminder_tampered_hash_and_double_approve(login):
    lin, aisha, conv, _ = await _setup(login)
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=SGT))
    _, rem = await _reminder(aisha, conv)
    lin_view = await lin.post(f"/v1/reminder-schedules/{rem['id']}/approve",
                              {"expected_revision": 1, "content_hash": rem["content_hash"]})
    assert lin_view.status_code == 404
    invalid_hash = rem["content_hash"][:-1] + ("1" if rem["content_hash"].endswith("0") else "0")
    for body in ({"expected_revision": 1, "content_hash": invalid_hash},
                 {"expected_revision": 2, "content_hash": rem["content_hash"]},
                 {"expected_revision": 1, "content_hash": ""}):
        r = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", body)
        assert r.status_code == 409, (body, r.text)
    ok = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    assert ok.status_code == 200
    again = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    assert again.status_code == 409
    async with session_scope() as db:
        n = (await db.execute(select(func.count()).select_from(Approval).where(Approval.entity_id == uuid.UUID(rem["id"])))).scalar_one()
    assert n == 1


async def test_reminder_approval_on_superseded_source_is_refused(login):
    lin, aisha, conv, _ = await _setup(login)
    await _set_clock(datetime(2030, 1, 6, 12, 0, tzinfo=SGT))
    med, rem = await _reminder(aisha, conv)
    await aisha.post(f"/v1/record-facts/{med['id']}/supersede", {"expected_version": med["version"], "content": "Stop."})
    r = await aisha.post(f"/v1/reminder-schedules/{rem['id']}/approve", {"expected_revision": 1, "content_hash": rem["content_hash"]})
    assert r.status_code in (200, 409)
    assert r.json().get("status", "invalidated") != "approved"
    _ = (date, timedelta)
