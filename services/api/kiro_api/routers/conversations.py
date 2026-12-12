from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, accessible_conversation_ids, authorized_conversation, current_actor
from ..core import append_event, audit
from ..db import get_db
from ..domain.calls import OPEN_STATES, staff_online
from ..domain.chat import after_message_commit, send_human_message
from ..languages import text_language
from ..models import Call, CallbackRequest, ChatMessage, CompanionAlert, Conversation, Patient
from ..serial import message_out, person

router = APIRouter(prefix="/v1", tags=["conversations"])


async def _conv_out(db: AsyncSession, c: Conversation, staff: bool = False) -> S.ConversationOut:
    patient = await db.get(Patient, c.patient_id)
    open_call = (await db.execute(select(Call.id).where(Call.conversation_id == c.id, Call.status.in_(OPEN_STATES)))).scalar_one_or_none()
    cb = (await db.execute(select(func.count()).select_from(CallbackRequest).where(
        CallbackRequest.conversation_id == c.id, CallbackRequest.status == "open"))).scalar_one()
    open_alerts = urgent = open_sugg = 0
    if staff:
        rows = (await db.execute(select(CompanionAlert.severity).where(
            CompanionAlert.patient_id == c.patient_id, CompanionAlert.status == "open"))).scalars().all()
        open_alerts, urgent = len(rows), sum(1 for r in rows if r == "urgent")
        from ..domain.suggestions import open_counts

        open_sugg = await open_counts(db, c.id)
    last = (await db.execute(select(ChatMessage).where(ChatMessage.conversation_id == c.id)
                             .order_by(ChatMessage.created_at.desc()).limit(1))).scalar_one_or_none()
    return S.ConversationOut(
        id=c.id, clinic_name=c.clinic_name,
        patient=S.PersonRef(id=patient.id, display_name=patient.display_name, role="patient"),
        patient_id=patient.id, patient_language=patient.preferred_language,
        assigned_staff=await person(db, c.assigned_staff_id), staff_online=await staff_online(db, c.assigned_staff_id),
        last_sequence=c.last_sequence, open_call_id=open_call, open_callbacks=cb,
        last_message_preview=(last.text[:80] if last else None), last_message_at=last.created_at if last else None,
        open_alerts=open_alerts, urgent_alerts=urgent, open_suggestions=open_sugg,
    )


@router.get("/conversations", response_model=list[S.ConversationOut])
async def list_conversations(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    ids = await accessible_conversation_ids(db, actor.user)
    convs = (await db.execute(select(Conversation).where(Conversation.id.in_(ids)))).scalars().all() if ids else []
    out = [await _conv_out(db, c, actor.is_staff) for c in convs]
    out.sort(key=lambda c: c.last_message_at.timestamp() if c.last_message_at else 0, reverse=True)
    return out


@router.get("/conversations/{conversation_id}", response_model=S.ConversationOut)
async def get_conversation(conversation_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    return await _conv_out(db, await authorized_conversation(db, actor, conversation_id), actor.is_staff)


@router.get("/conversations/{conversation_id}/messages", response_model=S.MessagePage)
async def list_messages(
    conversation_id: uuid.UUID, before: datetime | None = None, limit: int = Query(50, ge=1, le=200),
    actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db),
):
    """Sent chat history only. Drafts live in a separate staff-only table and never appear here."""
    conv = await authorized_conversation(db, actor, conversation_id)
    q = select(ChatMessage).where(ChatMessage.conversation_id == conv.id)
    if before:
        q = q.where(ChatMessage.created_at < before)
    rows = (await db.execute(q.order_by(ChatMessage.created_at.desc()).limit(limit + 1))).scalars().all()
    more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    viewer_lang = "en"
    if actor.role == "patient":
        viewer_lang = text_language((await db.get(Patient, conv.patient_id)).preferred_language)
    items = [await message_out(db, m, viewer_lang) for m in rows]
    return S.MessagePage(items=items, next_before=rows[0].created_at if more and rows else None)


@router.post("/conversations/{conversation_id}/messages", response_model=S.MessageOut)
async def post_message(conversation_id: uuid.UUID, req: S.SendMessageRequest, actor: Actor = Depends(current_actor),
                       db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    patient = await db.get(Patient, conv.patient_id)
    m, duplicate = await send_human_message(db, actor, conv, req.text, req.language, req.client_id)
    await db.commit()
    if not duplicate:
        after_message_commit(m, patient.preferred_language)
    return await message_out(db, m)


@router.post("/conversations/{conversation_id}/callbacks", response_model=S.CallbackOut)
async def request_callback(conversation_id: uuid.UUID, req: S.CallbackRequestIn, actor: Actor = Depends(current_actor),
                           db: AsyncSession = Depends(get_db)):
    """Creates a request. It is not a promise that a nurse is available."""
    conv = await authorized_conversation(db, actor, conversation_id)
    if req.call_id is not None:
        linked = await db.get(Call, req.call_id)
        if linked is None or linked.conversation_id != conv.id:
            from ..core import not_found
            raise not_found("call")
    cb = CallbackRequest(conversation_id=conv.id, call_id=req.call_id, requested_by=actor.id, note=req.note)
    db.add(cb)
    await db.flush()
    await db.refresh(cb)
    await append_event(db, conv.id, "callback.updated", {"callback": S.CallbackOut.model_validate(cb).model_dump(mode="json")})
    await audit(db, actor.id, "callback.request", "callback", cb.id)
    await db.commit()
    return S.CallbackOut.model_validate(cb)


@router.get("/conversations/{conversation_id}/callbacks", response_model=list[S.CallbackOut])
async def list_callbacks(conversation_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    rows = (await db.execute(select(CallbackRequest).where(CallbackRequest.conversation_id == conv.id)
                             .order_by(CallbackRequest.created_at.desc()).limit(20))).scalars().all()
    return [S.CallbackOut.model_validate(r) for r in rows]


@router.post("/callbacks/{callback_id}/done", response_model=S.CallbackOut)
async def complete_callback(callback_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    cb = await db.get(CallbackRequest, callback_id)
    if cb is None or not actor.is_staff:
        from ..core import not_found
        raise not_found("callback")
    await authorized_conversation(db, actor, cb.conversation_id)
    cb.status = "done"
    await append_event(db, cb.conversation_id, "callback.updated", {"callback": S.CallbackOut.model_validate(cb).model_dump(mode="json")})
    await db.commit()
    return S.CallbackOut.model_validate(cb)
