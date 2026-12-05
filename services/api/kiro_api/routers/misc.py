from __future__ import annotations

import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai.adapters import AIUnavailable, text_ai
from ..auth import Actor, authorized_conversation, current_actor, staff_actor
from ..config import get_settings
from ..core import AppError, audit, clock_info, not_found, set_state, sha256
from ..db import get_db
from ..models import ChatMessage

log = logging.getLogger("kiro.misc")
router = APIRouter(prefix="/v1", tags=["misc"])

SPEAKABLE = ("approved_reply", "approved_summary", "action_result", "reminder", "offer")


@router.post("/messages/{message_id}/speech", responses={200: {"content": {"audio/wav": {}}}})
async def speech(message_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Synthetic read-aloud of the exact text of an approved/sent message via Gemini 3.8 TTS (WAV)."""
    m = await db.get(ChatMessage, message_id)
    if m is None:
        raise not_found("message")
    await authorized_conversation(db, actor, m.conversation_id)
    if m.origin not in SPEAKABLE:
        raise AppError(409, "not_speakable", "Read-aloud is only available for reviewed clinic messages.")
    s = get_settings()
    text_hash = sha256(m.text)
    identity = f"{s.gemini_tts_model}|{s.gemini_readaloud_voice}"
    cache = Path(s.tts_cache_dir) / f"{sha256(f'{identity}|{m.language}|{m.text}')}.wav"
    if cache.exists():
        audio = cache.read_bytes()
    else:
        try:
            audio = await text_ai().speech.synthesize(m.text, m.language)
        except AIUnavailable as e:
            log.warning("tts unavailable: %s", str(e)[:80])
            raise AppError(503, "tts_unavailable", "Read-aloud is not available right now.")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(audio)
    await audit(db, actor.id, "message.speech", "message", m.id)
    await db.commit()
    return Response(audio, media_type="audio/wav", headers={
        "X-Kiro-Text-Hash": text_hash, "X-Kiro-Synthetic-Voice": "true", "Cache-Control": "private, max-age=3600"})


def _dev_only() -> None:
    if not get_settings().demo_controls:
        raise not_found()


@router.post("/demo/clock")
async def set_clock(req: S.ClockRequest, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    """Clearly labelled demo clock (development only)."""
    _dev_only()
    value: dict = {"mode": req.mode}
    if req.mode == "offset":
        value["seconds"] = req.seconds or 0
    elif req.mode == "fixed":
        if req.at is None:
            raise AppError(422, "missing_at", "Fixed mode needs `at`.")
        value["at"] = req.at.isoformat()
    await set_state(db, "clock", value)
    await audit(db, actor.id, "demo.clock", "app_state", None)
    await db.commit()
    return await clock_info(db)


@router.post("/demo/run-scheduler")
async def run_scheduler(actor: Actor = Depends(staff_actor)):
    """Run one reminder tick + outbox pass now (development only; the worker also does this every few seconds)."""
    _dev_only()
    from ..domain.delivery import dispatch_pending
    from ..domain.reminders import tick

    from ..domain.companion import companion_tick

    n = await tick()
    d = await dispatch_pending()
    comp = await companion_tick()
    return {"occurrences_processed": n, "dispatched": d, "nudges": comp["nudges"], "trend_alerts": comp["trend_alerts"]}


@router.post("/demo/faults")
async def set_faults(faults: dict[str, bool], actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    """Development-only fault injection, e.g. {"asr": true} simulates a caption provider outage (demo step 8)."""
    _dev_only()
    allowed = {k: bool(v) for k, v in faults.items() if k in ("asr",)}
    await set_state(db, "faults", allowed)
    await audit(db, actor.id, "demo.faults", "app_state", None)
    await db.commit()
    return allowed


@router.get("/demo/faults")
async def get_faults(actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    _dev_only()
    from ..core import get_state
    return await get_state(db, "faults")


@router.post("/demo/reset-kiro-memory")
async def reset_kiro_memory(actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    """Development only: give Kiro a clean start across this clinic, so a demo can be run again from scratch.

    Clears Kiro Companion's saved memories, empties Kiro's conversation summaries, and closes appointment suggestions
    still waiting (pending or offered). Kiro may raise any earlier request again. Chat history, records,
    appointments and bookings are kept.
    """
    _dev_only()
    from sqlalchemy import delete, select

    from ..core import append_event, now
    from ..domain.insights import insights_out
    from ..domain.suggestions import emit_offer, emit_suggestion
    from ..models import CompanionMemory, Conversation, ConversationInsight, Suggestion

    t = await now(db)
    convs = select(Conversation.id).where(Conversation.org_id == actor.user.org_id)
    patients = select(Conversation.patient_id).where(Conversation.org_id == actor.user.org_id)

    memories = (await db.execute(delete(CompanionMemory).where(CompanionMemory.patient_id.in_(patients)))).rowcount or 0

    summaries = 0
    for row in (await db.execute(select(ConversationInsight).where(
            ConversationInsight.conversation_id.in_(convs)).with_for_update())).scalars():
        # Emptied, not deleted: the revision keeps rising, so open screens accept this and every later summary.
        row.summary, row.key_points, row.follow_ups, row.concerns = "", [], [], []
        row.source_counts, row.status, row.call_id = {}, "empty", None
        row.revision += 1
        row.updated_at = t
        await db.flush()
        await append_event(db, row.conversation_id, "insights.updated",
                           {"insights": insights_out(row, row.conversation_id).model_dump(mode="json")}, audience="staff")
        summaries += 1

    closed = 0
    for sg in (await db.execute(select(Suggestion).where(Suggestion.conversation_id.in_(convs)).with_for_update())).scalars():
        if sg.status in ("pending", "offered"):
            # "expired", not "dismissed": a dismissed request is never raised again in that conversation.
            sg.status, sg.closed_at, sg.updated_at = "expired", t, t
            sg.fingerprint = ""
            await emit_suggestion(db, sg)
            await emit_offer(db, sg)  # a sent offer shows as no longer available to the patient
            closed += 1
        elif sg.fingerprint and sg.status in ("dismissed", "booked", "declined"):
            # Bookings and replies stay on record; only the dedupe key goes, so the same request can come up again.
            sg.fingerprint = ""

    await audit(db, actor.id, "demo.reset_kiro_memory", "app_state", None)
    await db.commit()
    return {"memories": memories, "summaries": summaries, "suggestions": closed}
