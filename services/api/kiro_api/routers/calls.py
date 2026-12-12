from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, authorized_conversation, current_actor, staff_actor
from ..config import get_settings
from ..core import AppError, append_event, audit, conflict, invalid, not_found, now
from ..db import get_db
from ..domain.calls import (
    LIVEKIT_PREFIX,
    OPEN_STATES,
    call_event_message,
    can_join,
    emit_call,
    is_terminal,
    start_call,
    transition,
)
from ..domain.drafts import mark_dependents_stale
from ..domain.transcripts import stop_pending_batches
from ..languages import caption_route, text_language
from ..models import Call, Conversation, Patient, Readback, TranscriptSegment
from ..rtc import ice_servers, mint_media_token, rtc_hub
from ..serial import call_out, readback_out, segment_out
from ..tasks import spawn

router = APIRouter(prefix="/v1", tags=["calls"])


async def _participant_call(db: AsyncSession, actor: Actor, call_id: uuid.UUID, lock: bool = False) -> Call:
    q = select(Call).where(Call.id == call_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    call = (await db.execute(q)).scalar_one_or_none()
    if call is None or actor.id not in (call.caller_user_id, call.callee_user_id):
        raise not_found("call")
    await authorized_conversation(db, actor, call.conversation_id)
    return call


async def _viewable_call(db: AsyncSession, actor: Actor, call_id: uuid.UUID) -> Call:
    call = await db.get(Call, call_id)
    if call is None:
        raise not_found("call")
    await authorized_conversation(db, actor, call.conversation_id)
    if actor.role == "patient" and actor.id not in (call.caller_user_id, call.callee_user_id):
        raise not_found("call")
    return call


async def _delete_room(room: str, call_id: uuid.UUID, grace_s: float = 2.0) -> None:
    """Stop forwarded audio immediately; allow final assist messages a short grace period."""
    if room.startswith(LIVEKIT_PREFIX) and get_settings().call_media_provider == "livekit":
        from ..livekit_media import close_room

        spawn(close_room(room))
    await asyncio.sleep(grace_s)
    await rtc_hub.retire_room(room, call_id)


@router.post("/conversations/{conversation_id}/calls", response_model=S.CallOut)
async def create_call(conversation_id: uuid.UUID, req: S.StartCallRequest, actor: Actor = Depends(current_actor),
                      db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    patient = await db.get(Patient, conv.patient_id)
    lang = req.patient_language or patient.preferred_language
    if lang not in ("en", "zh", "ms"):
        raise invalid("invalid_language", "Unsupported language code.")
    call = await start_call(db, conv, actor.user, lang)
    await db.commit()
    return await call_out(db, call)


@router.get("/calls/{call_id}", response_model=S.CallOut)
async def get_call(call_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    return await call_out(db, await _viewable_call(db, actor, call_id))


@router.get("/conversations/{conversation_id}/calls", response_model=list[S.CallOut])
async def list_calls(conversation_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    rows = (await db.execute(select(Call).where(Call.conversation_id == conv.id).order_by(Call.created_at.desc()).limit(20))).scalars().all()
    return [await call_out(db, c) for c in rows]


@router.post("/calls/{call_id}/accept", response_model=S.CallOut)
async def accept(call_id: uuid.UUID, req: S.CallTransitionRequest, actor: Actor = Depends(current_actor),
                 db: AsyncSession = Depends(get_db)):
    call = await _participant_call(db, actor, call_id)
    if actor.id != call.callee_user_id:
        raise AppError(403, "not_callee", "Only the person being called can accept.")
    if actor.role == "patient":
        await db.execute(select(Patient.id).where(Patient.id == actor.user.patient_id).with_for_update())
    done = await transition(db, call_id, ("ringing",), "accepted", req.expected_version, accepted_at=await now(db))
    if done is None:
        await db.rollback()
        current = await db.get(Call, call_id)
        await db.refresh(current)
        if current.status == "ringing":
            raise conflict("version_conflict", "This call changed. Refresh and try again.",
                           {"current_version": current.version})
        raise conflict("call_not_ringing", "This call is no longer ringing.", {"status": current.status})
    if actor.role == "patient":
        from ..domain.companion import handoff_to_human
        await handoff_to_human(db, actor.user.patient_id)
    await emit_call(db, done)
    await audit(db, actor.id, "call.accept", "call", call_id, entity_version=done.version)
    await db.commit()
    return await call_out(db, done)


@router.post("/calls/{call_id}/decline", response_model=S.CallOut)
async def decline(call_id: uuid.UUID, req: S.CallTransitionRequest, actor: Actor = Depends(current_actor),
                  db: AsyncSession = Depends(get_db)):
    call = await _participant_call(db, actor, call_id)
    if actor.id != call.callee_user_id:
        raise AppError(403, "not_callee", "Only the person being called can decline.")
    done = await transition(db, call_id, ("ringing",), "declined", req.expected_version, end_reason="declined",
                            ended_at=await now(db))
    if done is None:
        raise conflict("call_state_conflict", "This call is no longer ringing.")
    await emit_call(db, done)
    await call_event_message(db, done, "Call declined. You can leave a message or request a callback.", "declined")
    await db.commit()
    spawn(_delete_room(done.room_name, done.id))
    return await call_out(db, done)


@router.post("/calls/{call_id}/cancel", response_model=S.CallOut)
async def cancel(call_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    call = await _participant_call(db, actor, call_id)
    if actor.id != call.caller_user_id:
        raise AppError(403, "not_caller", "Only the caller can cancel a ringing call.")
    if is_terminal(call.status):
        return await call_out(db, call)
    done = await transition(db, call_id, ("ringing",), "cancelled", end_reason="caller_cancelled", ended_at=await now(db))
    if done is None:
        raise conflict("call_state_conflict", "This call is no longer ringing.")
    await emit_call(db, done)
    await db.commit()
    spawn(_delete_room(done.room_name, done.id))
    return await call_out(db, done)


@router.post("/calls/{call_id}/end", response_model=S.CallOut)
async def end(call_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Idempotent: ending an already-ended call returns its terminal state."""
    call = await _participant_call(db, actor, call_id)
    if is_terminal(call.status):
        return await call_out(db, call)
    if call.status == "ringing":
        to, reason = ("cancelled", "caller_cancelled") if actor.id == call.caller_user_id else ("declined", "declined")
    else:
        to, reason = "ended", f"ended_by_{actor.role}"
    done = await transition(db, call_id, OPEN_STATES, to, end_reason=reason, ended_at=await now(db), assist_status="off")
    if done is None:
        await db.rollback()
        return await call_out(db, await db.get(Call, call_id))
    await emit_call(db, done)
    await audit(db, actor.id, "call.end", "call", call_id, entity_version=done.version)
    await db.commit()
    spawn(_delete_room(done.room_name, done.id))
    return await call_out(db, done)


@router.post("/calls/{call_id}/media-token", response_model=S.MediaTokenOut)
async def media_token(call_id: uuid.UUID, response: Response, actor: Actor = Depends(current_actor),
                      db: AsyncSession = Depends(get_db)):
    """Issue separate credentials for the Kiro socket and, when selected, the LiveKit room."""
    s = get_settings()
    call = await _participant_call(db, actor, call_id, lock=s.call_media_provider == "webrtc")
    if not can_join(call, actor.id):
        raise conflict("call_not_joinable", f"Call is {call.status}.")
    livekit = None
    ttl_s = s.media_token_ttl_s
    if call.room_name.startswith(LIVEKIT_PREFIX) != (s.call_media_provider == "livekit"):
        raise AppError(503, "media_unavailable", "The audio provider changed. Please start a new call.")
    if s.call_media_provider == "livekit":
        from ..livekit_media import credentials, ensure_room

        await db.commit()
        await ensure_room(call.room_name)
        call = await _participant_call(db, actor, call_id, lock=True)
        if not can_join(call, actor.id):
            raise conflict("call_not_joinable", f"Call is {call.status}.")
        ttl_s = min(ttl_s, s.livekit_token_ttl_s)
        livekit = credentials(call.room_name, actor.id == call.caller_user_id, ttl_s)
    identity = f"user:{actor.id}"
    token = mint_media_token(
        room=call.room_name,
        identity=identity,
        name="",
        metadata={"role": actor.role, "call_id": str(call.id), "session_id": str(actor.session.id)},
        ttl_s=ttl_s,
    )
    await audit(db, actor.id, "call.media_token", "call", call.id)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return S.MediaTokenOut(url=s.ws_public_url, token=token, room=call.room_name, identity=identity,
                           expires_in_s=ttl_s, provider=s.call_media_provider, livekit=livekit,
                           ice_servers=ice_servers(s) if s.call_media_provider == "webrtc" else [])


@router.post("/calls/{call_id}/transcription-consent", response_model=S.CallOut)
async def consent(call_id: uuid.UUID, req: S.ConsentRequest, actor: Actor = Depends(current_actor),
                  db: AsyncSession = Depends(get_db)):
    call = await _participant_call(db, actor, call_id, lock=True)
    if is_terminal(call.status):
        raise conflict("call_ended", "This call has ended.")
    if req.consent and caption_route(get_settings(), call.patient_language) == "unavailable":
        raise conflict("language_unavailable", "Captions are not available for this call. You can keep talking.")
    if actor.role == "patient":
        call.patient_consent = req.consent
    else:
        call.staff_consent = req.consent
    if not req.consent:
        await stop_pending_batches(db, call)
    call.version += 1
    await emit_call(db, call)
    await audit(db, actor.id, "call.consent", "call", call.id, entity_version=call.version,
                outcome="granted" if req.consent else "withdrawn")
    await db.commit()
    if not req.consent:
        await rtc_hub.silence(call.id)
    return await call_out(db, call)


@router.post("/calls/{call_id}/interpreter", response_model=S.CallOut)
async def interpreter(call_id: uuid.UUID, req: S.InterpreterRequest, actor: Actor = Depends(current_actor),
                      db: AsyncSession = Depends(get_db)):
    """Amendment B: a participant turns Kiro's interpreter voice on/off for THEIR OWN ear. Idempotent.

    Does not bump `call.version` (like presence), so a ringing call's expected_version for accept stays valid.
    Interpreting only runs for listeners in `interpreter_active_for` (active call + both caption consents)."""
    call = await _participant_call(db, actor, call_id, lock=True)
    if call.status not in OPEN_STATES:
        raise conflict("call_ended", "This call has ended.")
    me = str(actor.id)
    current = list(call.interpreter_listeners or [])
    wanted = [u for u in current if u != me] + ([me] if req.enabled else [])
    if sorted(wanted) != sorted(current):
        call.interpreter_listeners = wanted
        await db.flush()
        await emit_call(db, call)
        await audit(db, actor.id, "call.interpreter", "call", call.id, outcome="on" if req.enabled else "off")
        await db.commit()
        if not req.enabled:
            await rtc_hub.silence(call.id, actor.id)
    return await call_out(db, call)


@router.get("/calls/{call_id}/transcript", response_model=S.TranscriptOut)
async def transcript(call_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    call = await _viewable_call(db, actor, call_id)
    target = text_language(call.patient_language) if actor.role == "patient" else call.staff_language
    segs = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.call_id == call.id)
                             .order_by(TranscriptSegment.utterance_seq))).scalars().all()
    staff = actor.role != "patient"
    rbs = (await db.execute(select(Readback).where(Readback.call_id == call.id).order_by(Readback.created_at))).scalars().all()
    return S.TranscriptOut(call=await call_out(db, call),
                           segments=[await segment_out(db, s, target, staff_view=staff) for s in segs],
                           readbacks=[readback_out(r) for r in rbs])


# ---------------------------------------------------------------- turn-taking aids (read-back, shown receipts, cues)

_LIVE = ("accepted", "active", "reconnecting")
_last_cue: dict[uuid.UUID, float] = {}


@router.post("/readbacks/{readback_id}/respond", response_model=S.ReadbackOut)
async def respond_readback(readback_id: uuid.UUID, req: S.ReadbackRespondRequest, actor: Actor = Depends(current_actor),
                           db: AsyncSession = Depends(get_db)):
    """Only the listener answers. "unclear" tells the speaker to rephrase; nothing is auto-corrected."""
    rb = (await db.execute(select(Readback).where(Readback.id == readback_id).with_for_update())).scalar_one_or_none()
    if rb is None or rb.listener_user_id != actor.id:
        raise not_found("readback")
    await authorized_conversation(db, actor, rb.conversation_id)
    if rb.status != "pending":
        if rb.status == req.response:
            return readback_out(rb)  # idempotent retry
        raise conflict("readback_closed", "This caption was already answered or has changed.")
    rb.status, rb.responded_at = req.response, await now(db)
    await db.flush()
    await append_event(db, rb.conversation_id, "readback.updated", {"readback": readback_out(rb).model_dump(mode="json")})
    await audit(db, actor.id, f"readback.{req.response}", "readback", rb.id)
    await db.commit()
    return readback_out(rb)


@router.post("/calls/{call_id}/captions-shown")
async def captions_shown(call_id: uuid.UUID, req: S.CaptionsShownRequest, actor: Actor = Depends(current_actor),
                         db: AsyncSession = Depends(get_db)):
    """Display receipt: the other person's final captions were rendered on this participant's visible screen.
    It proves display, not reading or understanding (the read-back handles understanding)."""
    call = await _participant_call(db, actor, call_id)
    rows = (await db.execute(select(TranscriptSegment).where(
        TranscriptSegment.call_id == call.id, TranscriptSegment.id.in_(req.segment_ids),
        TranscriptSegment.speaker_user_id != actor.id, TranscriptSegment.state.in_(("final", "corrected")),
        TranscriptSegment.shown_to_listener_at.is_(None)).with_for_update())).scalars().all()
    if rows:
        at = await now(db)
        for seg in rows:
            seg.shown_to_listener_at = at
        await append_event(db, call.conversation_id, "captions.shown",
                           {"call_id": str(call.id), "segment_ids": [str(x.id) for x in rows], "viewer_id": str(actor.id)})
        await db.commit()
    return {"marked": len(rows)}


@router.post("/calls/{call_id}/cues")
async def send_cue(call_id: uuid.UUID, req: S.CallCueRequest, actor: Actor = Depends(current_actor),
                   db: AsyncSession = Depends(get_db)):
    """One-tap conversational cue to the other person: "please repeat", "slower please", "one moment"."""
    import time as _time

    call = await _participant_call(db, actor, call_id)
    if call.status not in _LIVE:
        raise conflict("call_not_live", "The call is not connected.")
    last = _last_cue.get(actor.id, 0.0)
    if _time.monotonic() - last < 2.0:
        raise AppError(429, "too_many_cues", "Please wait a moment before sending another cue.")
    _last_cue[actor.id] = _time.monotonic()
    await append_event(db, call.conversation_id, "call.cue", {
        "call_id": str(call.id), "kind": req.kind, "from_user_id": str(actor.id), "from_role": actor.role,
        "at": (await now(db)).isoformat()})
    await db.commit()
    return {"ok": True}


@router.patch("/transcript-segments/{segment_id}", response_model=S.TranscriptSegmentOut)
async def correct_segment(segment_id: uuid.UUID, req: S.SegmentCorrectionRequest, actor: Actor = Depends(staff_actor),
                          db: AsyncSession = Depends(get_db)):
    """Staff correction. The original machine text is preserved; dependent unsent drafts become stale."""
    seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one_or_none()
    if seg is None:
        raise not_found("segment")
    await authorized_conversation(db, actor, seg.conversation_id)
    if seg.state not in ("final", "corrected"):
        raise conflict("segment_not_final", "Only finalized captions can be corrected.")
    if seg.revision != req.expected_revision:
        raise conflict("revision_conflict", "This caption changed.", {"current_revision": seg.revision})
    changed_text = req.text is not None and req.text.strip() != seg.text
    if changed_text:
        seg.machine_text = seg.machine_text or seg.text
        seg.text = req.text.strip()
        seg.state = "corrected"
        seg.corrected_by = actor.id
    if req.flagged is not None:
        seg.flagged = req.flagged
    seg.correction_reason = req.reason
    seg.revision += 1
    await db.flush()
    if changed_text:
        await mark_dependents_stale(db, "segment", seg.id, "transcript_corrected")
        from ..domain.transcripts import supersede_readbacks
        await supersede_readbacks(db, seg.id)
    conv = await db.get(Conversation, seg.conversation_id)
    # Patient-safe version for everyone, then the full staff version (same revision, later sequence).
    patient_view = await segment_out(db, seg, None, staff_view=False)
    await append_event(db, conv.id, "transcript.segment.updated", {"segment": patient_view.model_dump(mode="json")})
    out = await segment_out(db, seg, "en")
    await append_event(db, conv.id, "transcript.segment.updated", {"segment": out.model_dump(mode="json")},
                       audience="staff")
    await audit(db, actor.id, "segment.correct", "segment", seg.id, entity_version=seg.revision)
    await db.commit()
    if changed_text:
        from kiro_api.domain.transcripts import translate_segment
        spawn(translate_segment(seg.id))
    return out
