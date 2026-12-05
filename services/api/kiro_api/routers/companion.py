"""Kiro Companion endpoints. Patients use their own companion; staff read wellbeing for assigned patients only."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, authorized_patient_for_staff, current_actor, staff_actor
from ..config import get_settings
from ..core import AppError, audit, conflict, not_found, now
from ..db import get_db
from ..domain import companion as C
from ..models import CheckIn, CompanionAlert, CompanionMemory, CompanionSession, CompanionTurn, Nudge, Patient
from ..serial import alert_out, checkin_out, nudge_out, session_out, turn_out
from ..tasks import spawn

router = APIRouter(prefix="/v1", tags=["companion"])


def _patient_only(actor: Actor) -> uuid.UUID:
    if actor.role != "patient":
        raise not_found()
    return actor.user.patient_id


async def _media_token(db: AsyncSession, sess: CompanionSession, actor: Actor) -> S.MediaTokenOut | None:
    from ..rtc import mint_media_token

    s = get_settings()
    if sess.mode != "voice" or not s.media_configured:
        return None
    if actor.role != "patient" or sess.user_id != actor.id or sess.patient_id != actor.user.patient_id:
        raise not_found()
    family = sess.family_agent_id is not None
    if family:
        from ..ai.inworld import family_voice
        agent = await C.family.active_agent(db, sess.id, voice=True)
        if agent is None:
            raise conflict("family_voice_withdrawn", "This family voice is no longer available.")
        if not s.live_ai_configured or family_voice(agent.provider_voice_id, s) is None:
            return None
    identity = f"user:{actor.id}"
    ttl = min(s.media_token_ttl_s, 60) if family else s.media_token_ttl_s
    token = mint_media_token(
        room=sess.room_name,
        identity=identity,
        name=actor.user.display_name,
        metadata={"role": actor.role, "companion_session_id": str(sess.id)},
        ttl_s=ttl,
    )
    return S.MediaTokenOut(url=s.ws_public_url, token=token, room=sess.room_name, identity=identity,
                           expires_in_s=ttl)


async def _own_session(db: AsyncSession, actor: Actor, session_id: uuid.UUID, lock: bool = False) -> CompanionSession:
    q = select(CompanionSession).where(CompanionSession.id == session_id)
    if lock:
        q = q.with_for_update()
    sess = (await db.execute(q)).scalar_one_or_none()
    if sess is None:
        raise not_found()
    if actor.role == "patient":
        if sess.patient_id != actor.user.patient_id or (sess.family_agent_id and sess.user_id != actor.id):
            raise not_found()
    elif actor.is_staff:
        await authorized_patient_for_staff(db, actor, sess.patient_id)
    else:
        raise not_found()
    return sess


async def _turns(db: AsyncSession, session_id: uuid.UUID) -> list[S.CompanionTurnOut]:
    rows = (await db.execute(select(CompanionTurn).where(CompanionTurn.session_id == session_id)
                             .order_by(CompanionTurn.seq))).scalars().all()
    return [turn_out(t) for t in rows]


# ---------------------------------------------------------------- patient


@router.get("/companion", response_model=S.CompanionHomeOut)
async def home(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    pid = _patient_only(actor)
    s = get_settings()
    patient = await db.get(Patient, pid)
    profile = await C.get_profile(db, pid)
    await db.commit()
    today = await C.today_checkin(db, patient)
    active = (await db.execute(select(CompanionSession).where(CompanionSession.patient_id == pid,
                                                              CompanionSession.status == "active"))).scalar_one_or_none()
    nudges = (await db.execute(select(Nudge).where(Nudge.patient_id == pid, Nudge.opened_at.is_(None),
                                                   Nudge.dismissed_at.is_(None))
                               .order_by(Nudge.created_at.desc()).limit(3))).scalars().all()
    return S.CompanionHomeOut(
        available=s.companion_enabled, ai_mode=s.ai_mode, voice=C.standard_voice_info(patient.preferred_language, s),
        profile=S.CompanionProfileOut.model_validate(profile), today=checkin_out(today) if today else None,
        streak_days=await C.streak_days(db, patient), active_session=session_out(active) if active else None,
        nudges=[nudge_out(n) for n in nudges], emergency_number=s.emergency_number, crisis_line=s.crisis_line,
        crisis_line_name=s.crisis_line_name,
    )


@router.patch("/companion/profile", response_model=S.CompanionProfileOut)
async def update_profile(req: S.CompanionProfileUpdate, actor: Actor = Depends(current_actor),
                         db: AsyncSession = Depends(get_db)):
    pid = _patient_only(actor)
    p = await C.get_profile(db, pid, lock=True)
    if req.enabled is True and not p.enabled:
        if not req.acknowledge_ai:
            raise AppError(422, "acknowledgement_required",
                           "Please confirm you understand Kiro is an AI companion, not a nurse.")
        p.consented_at = await now(db)
    if req.enabled is not None:
        p.enabled = req.enabled
    if req.checkin_time is not None:
        p.checkin_time = req.checkin_time
    if req.nudges_enabled is not None:
        p.nudges_enabled = req.nudges_enabled
    if req.memory_enabled is not None:
        p.memory_enabled = req.memory_enabled
        if not req.memory_enabled:  # turning memory off forgets everything
            for m in (await db.execute(select(CompanionMemory).where(CompanionMemory.patient_id == pid))).scalars():
                await db.delete(m)
    p.version += 1
    if req.enabled is False:
        active = (await db.execute(select(CompanionSession).where(CompanionSession.patient_id == pid,
                                                                  CompanionSession.family_agent_id.is_(None),
                                                                  CompanionSession.status == "active")
                                   .with_for_update())).scalar_one_or_none()
        if active:
            await C.end_session(db, active, "companion_disabled")
    await audit(db, actor.id, "companion.profile", "companion_profile", pid, entity_version=p.version)
    await db.commit()
    return S.CompanionProfileOut.model_validate(p)


@router.post("/companion/sessions", response_model=S.CompanionSessionDetail)
async def start(req: S.StartCompanionRequest, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    sess, _ = await C.start_session(db, actor, **req.model_dump())
    media = await _media_token(db, sess, actor)
    await db.commit()
    return S.CompanionSessionDetail(session=session_out(sess), turns=await _turns(db, sess.id), media=media)


@router.get("/companion/sessions/{session_id}", response_model=S.CompanionSessionDetail)
async def get_session(session_id: uuid.UUID, response: Response, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    sess = await _own_session(db, actor, session_id)
    response.headers["Cache-Control"] = "private, no-store"
    return S.CompanionSessionDetail(session=session_out(sess), turns=await _turns(db, sess.id))


@router.post("/companion/sessions/{session_id}/media-token", response_model=S.MediaTokenOut)
async def media_token(session_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    _patient_only(actor)
    sess = await _own_session(db, actor, session_id)
    if sess.status != "active":
        raise conflict("session_ended", "This conversation has ended.")
    tok = await _media_token(db, sess, actor)
    if tok is None:
        raise AppError(503, "media_unavailable", "Voice is not available. You can type to Kiro instead.")
    return tok


@router.post("/companion/sessions/{session_id}/messages", response_model=S.CompanionTurnResult)
async def say(session_id: uuid.UUID, req: S.CompanionMessageRequest, actor: Actor = Depends(current_actor),
              db: AsyncSession = Depends(get_db)):
    _patient_only(actor)
    sess = await _own_session(db, actor, session_id)
    if sess.status != "active":
        raise conflict("session_ended", "This conversation has ended. Start a new one any time.")
    await db.rollback()
    out = await C.patient_says(session_id, req.text, "text")
    if out is None:
        raise conflict("session_ended", "This conversation has ended. Start a new one any time.")
    pturn, kturn, sess2, checkin = out
    return S.CompanionTurnResult(patient_turn=turn_out(pturn), kiro_turn=turn_out(kturn), session=session_out(sess2),
                                 checkin=checkin_out(checkin) if checkin else None)


@router.post("/companion/sessions/{session_id}/end", response_model=S.CompanionSessionOut)
async def end(session_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    _patient_only(actor)
    sess = await _own_session(db, actor, session_id, lock=True)
    sess = await C.end_session(db, sess, "ended_by_patient")
    await db.commit()
    if not sess.family_agent_id:  # family rooms are retired on commit by the domain
        spawn(_delete_room(sess.room_name))
    return session_out(sess)


async def _delete_room(room: str) -> None:
    from .calls import _delete_room as delete

    await delete(room, grace_s=1.0)


@router.post("/checkins/{checkin_id}/confirm", response_model=S.CheckInOut)
async def confirm(checkin_id: uuid.UUID, req: S.CheckInConfirmRequest, actor: Actor = Depends(current_actor),
                  db: AsyncSession = Depends(get_db)):
    c = await C.confirm_checkin(db, actor, checkin_id, req.model_dump(exclude={"expected_version"}), req.expected_version)
    await db.commit()
    return checkin_out(c)


@router.post("/checkins/today", response_model=S.CheckInOut)
async def start_today(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Create (or return) today's check-in so a patient can fill it in by tapping, without chatting."""
    pid = _patient_only(actor)
    patient = await db.get(Patient, pid)
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    d = await C.checkin_date(db, patient)
    await db.execute(pg_insert(CheckIn).values(id=uuid.uuid4(), patient_id=pid, local_date=d, highlights=[],
                                               status="in_progress", version=1, updated_at=await now(db))
                     .on_conflict_do_nothing(index_elements=["patient_id", "local_date"]))
    c = await C.today_checkin(db, patient)
    await db.commit()
    return checkin_out(c)


@router.post("/nudges/{nudge_id}/{action}", response_model=S.NudgeOut)
async def nudge_action(nudge_id: uuid.UUID, action: str, actor: Actor = Depends(current_actor),
                       db: AsyncSession = Depends(get_db)):
    pid = _patient_only(actor)
    n = await db.get(Nudge, nudge_id)
    if n is None or n.patient_id != pid or action not in ("open", "dismiss"):
        raise not_found()
    if action == "open" and n.opened_at is None:
        n.opened_at = await now(db)
    if action == "dismiss" and n.dismissed_at is None:
        n.dismissed_at = await now(db)
    await db.commit()
    return nudge_out(n)


@router.get("/companion/memories", response_model=list[S.CompanionMemoryOut])
async def memories(actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    pid = _patient_only(actor)
    rows = (await db.execute(select(CompanionMemory).where(CompanionMemory.patient_id == pid)
                             .order_by(CompanionMemory.created_at.desc()))).scalars().all()
    return [S.CompanionMemoryOut.model_validate(m) for m in rows]


@router.delete("/companion/memories/{memory_id}")
async def forget(memory_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    pid = _patient_only(actor)
    m = await db.get(CompanionMemory, memory_id)
    if m is None or m.patient_id != pid:
        raise not_found()
    await db.delete(m)
    await audit(db, actor.id, "companion.forget", "companion_memory", memory_id)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- staff


@router.get("/patients/{patient_id}/wellbeing", response_model=S.WellbeingOut)
async def wellbeing(patient_id: uuid.UUID, response: Response, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    p = await authorized_patient_for_staff(db, actor, patient_id)
    response.headers["Cache-Control"] = "private, no-store"
    profile = await C.get_profile(db, p.id)
    await db.commit()
    today = await C.checkin_date(db, p)
    checkins = (await db.execute(select(CheckIn).where(CheckIn.patient_id == p.id,
                                                       CheckIn.local_date > today - timedelta(days=14))
                                 .order_by(CheckIn.local_date.desc()))).scalars().all()
    alerts = (await db.execute(select(CompanionAlert).where(CompanionAlert.patient_id == p.id)
                               .order_by(CompanionAlert.created_at.desc()).limit(30))).scalars().all()
    sessions = (await db.execute(select(CompanionSession).where(CompanionSession.patient_id == p.id)
                                 .order_by(CompanionSession.started_at.desc()).limit(10))).scalars().all()
    alert_list = []
    for a in alerts:
        quote = (await db.get(CompanionTurn, a.turn_id)).text if a.turn_id else None
        alert_list.append(alert_out(a, quote))
    return S.WellbeingOut(patient_id=p.id, profile=S.CompanionProfileOut.model_validate(profile),
                          streak_days=await C.streak_days(db, p),
                          checkins=[checkin_out(c, staff_view=True) for c in checkins], alerts=alert_list,
                          sessions=[session_out(x) for x in sessions])


@router.post("/companion-alerts/{alert_id}/{action}", response_model=S.CompanionAlertOut)
async def alert_action(alert_id: uuid.UUID, action: str, req: S.AlertTransitionRequest,
                       actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    a = (await db.execute(select(CompanionAlert).where(CompanionAlert.id == alert_id).with_for_update())).scalar_one_or_none()
    if a is None or action not in ("acknowledge", "resolve"):
        raise not_found()
    await authorized_patient_for_staff(db, actor, a.patient_id)
    if a.version != req.expected_version:
        raise conflict("version_conflict", "This alert changed. Refresh and try again.", {"current_version": a.version})
    if action == "acknowledge":
        if a.status != "open":
            raise conflict("alert_not_open", "This alert was already handled.")
        a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", actor.id, await now(db)
    else:
        if a.status == "resolved":
            raise conflict("alert_resolved", "This alert is already resolved.")
        a.status, a.resolved_at = "resolved", await now(db)
        a.acknowledged_by = a.acknowledged_by or actor.id
        a.acknowledged_at = a.acknowledged_at or a.resolved_at
    a.version += 1
    await db.flush()
    await C.emit_alert(db, a)
    await audit(db, actor.id, f"companion_alert.{action}", "companion_alert", a.id, entity_version=a.version)
    await db.commit()
    quote = (await db.get(CompanionTurn, a.turn_id)).text if a.turn_id else None
    return alert_out(a, quote)
