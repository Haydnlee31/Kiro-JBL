"""Amendment B endpoints: staff-only insights and suggestions; the patient's offer response."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, authorized_conversation, current_actor, staff_actor
from ..core import not_found
from ..db import get_db, session_scope
from ..domain import suggestions as SG
from ..domain.insights import insights_out
from ..models import ConversationInsight, Suggestion
from ..serial import offer_out

router = APIRouter(prefix="/v1", tags=["assist"])


@router.get("/conversations/{conversation_id}/insights", response_model=S.InsightsOut)
async def get_insights(conversation_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    """Staff-only working notes (patients get 404)."""
    conv = await authorized_conversation(db, actor, conversation_id)
    row = (await db.execute(select(ConversationInsight).where(ConversationInsight.conversation_id == conv.id))).scalar_one_or_none()
    return insights_out(row, conv.id)


@router.get("/conversations/{conversation_id}/suggestions", response_model=list[S.SuggestionOut])
async def list_suggestions(conversation_id: uuid.UUID, actor: Actor = Depends(staff_actor),
                           db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    await SG.expire_stale(db, conv.id)
    await db.commit()
    is_open = case((Suggestion.status.in_(("pending", "offered", "accepted")), 0), else_=1)
    rows = (await db.execute(select(Suggestion).where(Suggestion.conversation_id == conv.id)
                             .order_by(is_open, Suggestion.created_at.desc()).limit(20))).scalars().all()
    return [await SG.suggestion_out(db, x, alternatives=x.status == "pending") for x in rows]


@router.post("/conversations/{conversation_id}/suggestions", response_model=S.SuggestionOut)
async def create_suggestion(conversation_id: uuid.UUID, req: S.CreateSuggestionRequest, actor: Actor = Depends(staff_actor),
                            db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    sg = await SG.create_manual(db, actor, conv, req.tool, req.appointment_id, req.slot_id)
    await db.commit()
    return await SG.suggestion_out(db, sg)


async def _staff_suggestion(db: AsyncSession, actor: Actor, suggestion_id: uuid.UUID) -> Suggestion:
    sg = await db.get(Suggestion, suggestion_id)
    if sg is None:
        raise not_found("suggestion")
    await authorized_conversation(db, actor, sg.conversation_id)
    return sg


@router.post("/suggestions/{suggestion_id}/send", response_model=S.SuggestionOut)
async def send_suggestion(suggestion_id: uuid.UUID, req: S.SendSuggestionRequest, actor: Actor = Depends(staff_actor),
                          db: AsyncSession = Depends(get_db)):
    """The one staff tap: approves the exact offer (and its follow-up reminders) and sends it to the patient."""
    await _staff_suggestion(db, actor, suggestion_id)
    sg = await SG.send(db, actor, suggestion_id, req.expected_revision, req.slot_id)
    await db.commit()
    return await SG.suggestion_out(db, sg)


@router.post("/suggestions/{suggestion_id}/dismiss", response_model=S.SuggestionOut)
async def dismiss_suggestion(suggestion_id: uuid.UUID, req: S.DismissSuggestionRequest,
                             actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    await _staff_suggestion(db, actor, suggestion_id)
    sg = await SG.dismiss(db, actor, suggestion_id, req.expected_revision)
    await db.commit()
    return await SG.suggestion_out(db, sg)


@router.post("/offers/{offer_id}/respond", response_model=S.OfferRespondOut)
async def respond_offer(offer_id: uuid.UUID, req: S.OfferRespondRequest, actor: Actor = Depends(current_actor),
                        db: AsyncSession = Depends(get_db)):
    """Patient only. Accept = the patient's confirmation; the booking executes only now, then reminders activate."""
    if actor.role != "patient":
        raise not_found("offer")
    sg = await db.get(Suggestion, offer_id)
    if sg is None or sg.offer_message_id is None:
        raise not_found("offer")
    await authorized_conversation(db, actor, sg.conversation_id)
    await db.close()
    sg, dup = await SG.respond(actor, offer_id, req.response, req.idempotency_key)
    async with session_scope() as fresh:
        sg = await fresh.get(Suggestion, sg.id)
        return S.OfferRespondOut(offer=await offer_out(fresh, sg), duplicate=dup)
