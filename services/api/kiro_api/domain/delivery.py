"""Transactional outbox dispatcher (in-app delivery adapter).

Each outbox item is processed in its own transaction:
  1. claim the row (FOR UPDATE SKIP LOCKED) so parallel workers never double-process,
  2. re-lock sources (evidence / reminder source) FOR SHARE, then the draft/schedule FOR UPDATE,
  3. recheck that the approved payload is still current, otherwise block delivery and ask for re-review,
  4. insert exactly one ChatMessage keyed by the outbox logical key (unique constraint), mark sent.
A retry never asks an LLM to regenerate approved content: it re-sends the stored immutable payload.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..core import append_event, now
from ..db import session_scope
from ..models import (
    ChatMessage,
    Conversation,
    Draft,
    OutboxItem,
    Patient,
    ReminderOccurrence,
    ReminderSchedule,
)
from ..serial import message_out
from .drafts import emit_draft
from .evidence import lock_and_check
from .practice import active_workspace

log = logging.getLogger("kiro.delivery")


class DeliveryFault(Exception):
    """Injected by tests to simulate a channel failure after claim."""


_fault_once: set[str] = set()


def inject_fault(logical_key: str) -> None:
    _fault_once.add(logical_key)


async def _emit_message(db: AsyncSession, m: ChatMessage) -> None:
    await append_event(db, m.conversation_id, "message.created", {"message": (await message_out(db, m)).model_dump(mode="json")})


async def _deliver_draft(db: AsyncSession, ob: OutboxItem) -> str:
    p = ob.payload
    draft_id = uuid.UUID(p["draft_id"])
    stale = await lock_and_check(db, p["evidence"], uuid.UUID(p["recipient_patient_id"]), ob.conversation_id)
    d = (await db.execute(select(Draft).where(Draft.id == draft_id).with_for_update())).scalar_one()
    if d.status != "queued" or d.revision != p["revision"] or d.content_hash != p["content_hash"]:
        return "blocked"
    if stale:
        d.status = "stale"
        d.review_flags = sorted(set(d.review_flags) | {"source_changed_before_send"})
        await emit_draft(db, d)
        return "blocked"
    if ob.logical_key in _fault_once:
        _fault_once.discard(ob.logical_key)
        raise DeliveryFault("injected channel failure")
    existing = (await db.execute(select(ChatMessage).where(ChatMessage.delivery_key == ob.logical_key))).scalar_one_or_none()
    if existing is None:
        card = None
        if d.kind == "summary":
            card = {"type": "summary", "call_id": p.get("call_id"), "sections": (d.structured or {}).get("sections")}
        m = ChatMessage(
            conversation_id=ob.conversation_id,
            sender_user_id=uuid.UUID(p["reviewer_id"]),
            sender_role=p["reviewer_role"],
            origin="approved_summary" if d.kind == "summary" else "approved_reply",
            text=p["patient_text"],
            language=p["patient_language"],
            approved_counterpart_text=p["staff_text"] if p["patient_language"] != p["staff_language"] else None,
            approved_counterpart_language=p["staff_language"] if p["patient_language"] != p["staff_language"] else None,
            approval_id=uuid.UUID(p["approval_id"]),
            reviewer_name=p["reviewer_name"],
            reviewer_role=p["reviewer_role"],
            card=card,
            delivery_key=ob.logical_key,
            call_id=uuid.UUID(p["call_id"]) if p.get("call_id") else None,
        )
        db.add(m)
        await db.flush()
        await db.refresh(m)
        await _emit_message(db, m)
    d.status = "sent"
    await emit_draft(db, d)
    return "sent"


async def _deliver_reminder(db: AsyncSession, ob: OutboxItem) -> str:
    from .reminders import source_is_current  # local import avoids cycle

    p = ob.payload
    sched_id = uuid.UUID(p["schedule_id"])
    peek = await db.get(ReminderSchedule, sched_id)
    current = await source_is_current(db, peek.source_kind, peek.source_id, p["source_version"], lock=True)
    r = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.id == sched_id).with_for_update())).scalar_one()
    occ = (
        await db.execute(
            select(ReminderOccurrence)
            .where(ReminderOccurrence.id == uuid.UUID(p["occurrence_id"]), ReminderOccurrence.schedule_id == r.id)
            .with_for_update()
        )
    ).scalar_one()
    patient = await db.get(Patient, r.patient_id)
    if r.status != "approved" or r.revision != p["revision"] or not current or patient.reminders_opt_out:
        occ.status = "skipped"
        return "cancelled"
    existing = (await db.execute(select(ChatMessage).where(ChatMessage.delivery_key == ob.logical_key))).scalar_one_or_none()
    if existing is None:
        m = ChatMessage(
            conversation_id=r.conversation_id,
            sender_user_id=None,
            sender_role="system",
            origin="reminder",
            text=p["patient_text"],
            language=p["patient_language"],
            approved_counterpart_text=p["staff_text"] if p["patient_language"] != "en" else None,
            approved_counterpart_language="en" if p["patient_language"] != "en" else None,
            approval_id=uuid.UUID(p["approval_id"]),
            reviewer_name=p["reviewer_name"],
            reviewer_role=p["reviewer_role"],
            card={"type": "reminder", "schedule_id": str(r.id), "due_at": p["due_at"], "delayed": p.get("delayed", False),
                  "source_kind": r.source_kind},
            delivery_key=ob.logical_key,
        )
        db.add(m)
        await db.flush()
        await db.refresh(m)
        occ.message_id = m.id
        await _emit_message(db, m)
    occ.status = "delayed" if p.get("delayed") else "delivered"
    return "sent"


async def dispatch_one(outbox_id: uuid.UUID) -> str | None:
    s = get_settings()
    try:
        async with session_scope() as db:
            ob = (
                await db.execute(
                    select(OutboxItem).where(OutboxItem.id == outbox_id, OutboxItem.status == "pending",
                                             active_workspace(Conversation, OutboxItem.conversation_id))
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if ob is None:
                return None
            ob.attempts += 1
            if ob.kind == "draft":
                result = await _deliver_draft(db, ob)
            elif ob.kind == "reminder":
                result = await _deliver_reminder(db, ob)
            else:
                result = "failed"
            ob.status = result
            ob.result = {"at": (await now(db)).isoformat(), "outcome": result}
            return result
    except DeliveryFault:
        # Transaction rolled back: nothing patient-visible happened. Schedule a retry of the same payload.
        async with session_scope() as db:
            ob = (await db.execute(select(OutboxItem).where(OutboxItem.id == outbox_id).with_for_update())).scalar_one()
            ob.attempts += 1
            if ob.attempts >= s.outbox_max_attempts:
                ob.status = "failed"
            ob.next_attempt_at = (await now(db)) + timedelta(seconds=min(60, 2 ** ob.attempts))
            ob.result = {"outcome": "retry", "error": "channel_failure"}
            return "retry"


async def dispatch_pending(limit: int = 25) -> int:
    async with session_scope() as db:
        t = await now(db)
        ids = list(
            (
                await db.execute(
                    select(OutboxItem.id)
                    .where(OutboxItem.status == "pending", OutboxItem.next_attempt_at <= t,
                           active_workspace(Conversation, OutboxItem.conversation_id))
                    .order_by(OutboxItem.created_at)
                    .limit(limit)
                )
            ).scalars()
        )
    n = 0
    for i in ids:
        if await dispatch_one(i) is not None:
            n += 1
    return n
