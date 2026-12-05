"""Demo control: "Reset Kiro memory" gives Kiro a clean start without touching records or bookings."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from kiro_api.db import session_scope
from kiro_api.models import CompanionMemory, Conversation, ConversationInsight, Event, Suggestion


async def _lin_conv(lin) -> uuid.UUID:
    return uuid.UUID((await lin.get("/v1/conversations")).json()[0]["id"])


async def test_reset_clears_memories_summaries_and_waiting_suggestions(login):
    lin, aisha = await login("lin"), await login("aisha")
    conv_id = await _lin_conv(lin)
    async with session_scope() as db:
        conv = await db.get(Conversation, conv_id)
        pid = conv.patient_id
        db.add(CompanionMemory(patient_id=pid, text="Enjoys morning walks"))
        db.add(ConversationInsight(conversation_id=conv_id, summary="Asked to move the follow-up.", key_points=["x"],
                                   follow_ups=["Offer Thursday"], concerns=["Dizzy"], status="ready", revision=3))
        base = dict(conversation_id=conv_id, patient_id=pid, tool="reschedule", trigger_source="call", requested_by="patient")
        waiting = Suggestion(**base, status="pending", fingerprint="fp-waiting")
        booked = Suggestion(**base, status="booked", fingerprint="fp-booked")
        dismissed = Suggestion(**base, status="dismissed", fingerprint="fp-dismissed")
        db.add_all([waiting, booked, dismissed])
        await db.flush()
        ids = waiting.id, booked.id, dismissed.id
        seq_before = conv.last_sequence

    r = await aisha.post("/v1/demo/reset-kiro-memory")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["memories"] >= 1 and body["summaries"] >= 1 and body["suggestions"] == 1

    async with session_scope() as db:
        assert (await db.execute(select(func.count()).select_from(CompanionMemory)
                                 .where(CompanionMemory.patient_id == pid))).scalar_one() == 0
        ins = (await db.execute(select(ConversationInsight).where(ConversationInsight.conversation_id == conv_id))).scalar_one()
        assert (ins.summary, ins.concerns, ins.follow_ups, ins.status, ins.call_id) == ("", [], [], "empty", None)
        assert ins.revision == 4  # still rising, so open screens accept the emptied summary and later ones
        w, b, d = [await db.get(Suggestion, i) for i in ids]
        # Waiting → expired (not dismissed, which would block the same request forever); records stay.
        assert (w.status, w.fingerprint) == ("expired", "") and w.closed_at is not None
        assert (b.status, b.fingerprint) == ("booked", "")
        assert (d.status, d.fingerprint) == ("dismissed", "")
        types = [e.type for e in (await db.execute(select(Event).where(
            Event.conversation_id == conv_id, Event.sequence > seq_before).order_by(Event.sequence))).scalars()]
        assert "insights.updated" in types and "suggestion.updated" in types

    # Open screens refetching get the emptied summary.
    out = (await aisha.get(f"/v1/conversations/{conv_id}/insights")).json()
    assert out["status"] == "empty" and out["summary"] == "" and out["revision"] == 4


async def test_reset_is_staff_only(login):
    lin = await login("lin")
    r = await lin.post("/v1/demo/reset-kiro-memory")
    assert r.status_code == 404, r.text
