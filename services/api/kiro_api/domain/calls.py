"""Call state machine. Every transition is a compare-and-swap on (status, version).

ringing -> accepted -> active -> ended, with declined/missed/cancelled/failed branches and an explicit
reconnecting condition. The AI worker joining never makes a call active: only both human participants do.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..auth import STAFF_ROLES
from ..config import get_settings
from ..core import append_event, audit, conflict, not_found, now
from ..models import CALL_TERMINAL, Call, ChatMessage, Conversation, Patient, StaffAssignment, User
from ..serial import call_out

OPEN_STATES = ("ringing", "accepted", "active", "reconnecting")
LIVEKIT_PREFIX = "kiro-lk-"


async def emit_call(db: AsyncSession, call: Call, type_: str = "call.state.changed") -> None:
    await append_event(db, call.conversation_id, type_, {"call": (await call_out(db, call)).model_dump(mode="json")})
    if call.status == "ended" and call.active_at is not None:
        from .insights import refresh_now  # Amendment B: refresh staff notes once at call end

        refresh_now(call.conversation_id)


async def transition(
    db: AsyncSession,
    call_id: uuid.UUID,
    allowed_from: tuple[str, ...],
    to: str,
    expected_version: int | None = None,
    **fields,
) -> Call | None:
    conds = [Call.id == call_id, Call.status.in_(allowed_from)]
    if expected_version is not None:
        conds.append(Call.version == expected_version)
    res = await db.execute(
        update(Call)
        .where(*conds)
        .values(status=to, version=Call.version + 1, state_changed_at=await now(db), **fields)
        .returning(Call.id)
    )
    if res.first() is None:
        return None
    call = await db.get(Call, call_id)
    await db.refresh(call)
    return call


async def staff_online(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Presence from WebSocket heartbeats (any role)."""
    last_seen = await db.scalar(select(User.last_seen_at).where(User.id == user_id, User.disabled_at.is_(None)))
    if last_seen is None:
        return False
    return (await now(db)) - last_seen < timedelta(seconds=get_settings().staff_offline_after_s)


async def call_event_message(db: AsyncSession, call: Call, text_en: str, kind: str) -> None:
    """Small factual chat marker (e.g. missed call) so the persistent chat shows what happened."""
    m = ChatMessage(
        conversation_id=call.conversation_id,
        sender_user_id=None,
        sender_role="system",
        origin="call_event",
        text=text_en,
        language="en",
        card={"type": "call", "status": call.status, "end_reason": call.end_reason, "kind": kind,
              "call_id": str(call.id)},
        call_id=call.id,
        delivery_key=f"call:{call.id}:{kind}",
    )
    db.add(m)
    await db.flush()
    from ..serial import message_out

    await append_event(db, call.conversation_id, "message.created",
                       {"message": (await message_out(db, m)).model_dump(mode="json")})


async def start_call(db: AsyncSession, conv: Conversation, caller: User, patient_language: str) -> Call:
    """Ring the other human: patient -> assigned nurse, or nurse -> patient (callback).

    Busy/offline produce an accurate terminal state, never a fake connection or an AI answer."""
    await db.execute(select(Patient.id).where(Patient.id == conv.patient_id).with_for_update())
    staff = (
        select(User.id)
        .join(StaffAssignment, StaffAssignment.staff_user_id == User.id)
        .where(StaffAssignment.patient_id == conv.patient_id, User.org_id == conv.org_id,
               User.role.in_(STAFF_ROLES), User.disabled_at.is_(None))
        .with_for_update(read=True, of=User)
    )
    if caller.role == "patient":
        primary = select(Conversation.assigned_staff_id).where(Conversation.id == conv.id).scalar_subquery()
        callee_id = await db.scalar(staff.where(User.id == primary))
        if callee_id is None:
            raise conflict("staff_unavailable", "No assigned staff member is available for this call.")
    else:
        if await db.scalar(staff.where(User.id == caller.id)) is None:
            raise not_found("conversation")
        callee_id = await db.scalar(select(User.id).where(
            User.patient_id == conv.patient_id, User.role == "patient", User.org_id == conv.org_id,
            User.disabled_at.is_(None),
        ))
        if callee_id is None:
            raise not_found("patient")
    open_here = (
        await db.execute(select(Call).where(Call.conversation_id == conv.id, Call.status.in_(OPEN_STATES)))
    ).scalar_one_or_none()
    if open_here is not None:
        raise conflict("call_already_open", "A call is already in progress for this conversation.",
                       {"call_id": str(open_here.id)})
    if caller.role == "patient":
        from .companion import handoff_to_human
        await handoff_to_human(db, conv.patient_id)
    busy = (
        await db.execute(
            select(Call.id).where(
                (Call.callee_user_id == callee_id) | (Call.caller_user_id == callee_id),
                Call.status.in_(OPEN_STATES),
            )
        )
    ).first()
    online = await staff_online(db, callee_id)
    prefix = LIVEKIT_PREFIX if get_settings().call_media_provider == "livekit" else "kiro-"
    call = Call(
        conversation_id=conv.id,
        caller_user_id=caller.id,
        callee_user_id=callee_id,
        room_name=f"{prefix}{secrets.token_hex(16)}",
        status="ringing",
        patient_language=patient_language,
        staff_language="en",
    )
    t = await now(db)
    if busy or not online:
        call.status = "missed"
        call.end_reason = ("staff_busy" if busy else "staff_offline") if caller.role == "patient" else (
            "patient_busy" if busy else "patient_offline")
        call.ended_at = t
    db.add(call)
    await db.flush()
    await db.refresh(call)
    await audit(db, caller.id, "call.start", "call", call.id, outcome=call.status)
    if call.status == "ringing":
        await emit_call(db, call, "call.ringing")
    else:
        await emit_call(db, call)
        who = "nurse" if caller.role == "patient" else "patient"
        await call_event_message(db, call, f"Missed call: the {who} was not available.", "missed")
    return call


async def expire_ringing(db: AsyncSession) -> int:
    """Mark ringing calls past the timeout as missed (idempotent, CAS)."""
    t = await now(db)
    cutoff = t - timedelta(seconds=get_settings().call_ring_timeout_s)
    ids = list((await db.execute(select(Call.id).where(Call.status == "ringing", Call.created_at < cutoff))).scalars())
    n = 0
    for cid in ids:
        call = await transition(db, cid, ("ringing",), "missed", end_reason="no_answer", ended_at=t)
        if call:
            n += 1
            await emit_call(db, call)
            await call_event_message(db, call, "Missed call: the nurse did not answer.", "missed")
    return n


async def expire_abandoned(db: AsyncSession) -> int:
    """End calls whose media never connected, whose humans did not return within the reconnect grace period,
    or which exceed the configured maximum length."""
    t = await now(db)
    s = get_settings()
    patient_user = aliased(User)
    participants = (Call.caller_user_id, Call.callee_user_id)
    authorized = (
        select(Conversation.id)
        .join(Patient, Patient.id == Conversation.patient_id)
        .join(StaffAssignment, StaffAssignment.patient_id == Patient.id)
        .join(User, User.id == StaffAssignment.staff_user_id)
        .join(patient_user, patient_user.patient_id == Patient.id)
        .where(Conversation.id == Call.conversation_id, Conversation.org_id == Patient.org_id,
               User.id.in_(participants), User.org_id == Patient.org_id, User.role.in_(STAFF_ROLES),
               User.disabled_at.is_(None), patient_user.id.in_(participants), patient_user.role == "patient",
               patient_user.org_id == Patient.org_id, patient_user.disabled_at.is_(None))
        .exists()
    )
    rows = (await db.execute(select(Call, authorized).where(Call.status.in_(OPEN_STATES)))).all()
    n = 0
    for c, permitted in rows:
        reason = None
        if not permitted:
            reason = "access_revoked"
        elif c.status == "accepted" and c.state_changed_at < t - timedelta(seconds=90):
            reason = "media_never_connected"
        elif c.status == "reconnecting" and c.state_changed_at < t - timedelta(seconds=s.reconnect_grace_s):
            reason = "participant_left"
        elif c.active_at and c.active_at < t - timedelta(minutes=s.call_max_minutes):
            reason = "max_length"
        if reason:
            done = await transition(db, c.id, (c.status,), "ended", c.version, end_reason=reason, ended_at=t,
                                    assist_status="off")
            if done:
                n += 1
                await emit_call(db, done)
    return n


def is_terminal(status: str) -> bool:
    return status in CALL_TERMINAL


def can_join(call: Call, user_id: uuid.UUID) -> bool:
    return call.status in OPEN_STATES and (
        user_id == call.caller_user_id or (user_id == call.callee_user_id and call.status != "ringing")
    )


async def on_participant(db: AsyncSession, room: str, identity: str, joined: bool) -> None:
    """Only direct calls trust local signaling. LiveKit presence comes from RoomService."""
    if room.startswith(LIVEKIT_PREFIX) or not identity.startswith("user:"):
        return
    call = (await db.execute(select(Call).where(Call.room_name == room).with_for_update())).scalar_one_or_none()
    if call is None or is_terminal(call.status):
        return
    uid = identity.split(":", 1)[1]
    if str(call.caller_user_id) == uid:
        await set_presence(db, call, joined, call.callee_in_room)
    elif str(call.callee_user_id) == uid:
        await set_presence(db, call, call.caller_in_room, joined)


async def set_presence(db: AsyncSession, call: Call, caller: bool, callee: bool) -> None:
    """Apply one coherent presence snapshot under the call row lock."""
    if is_terminal(call.status) or (caller, callee) == (call.caller_in_room, call.callee_in_room):
        return
    call.caller_in_room, call.callee_in_room = caller, callee
    t = await now(db)
    both = call.caller_in_room and call.callee_in_room
    before = call.status
    if call.status in ("accepted", "reconnecting") and both:
        call.status = "active"
        call.active_at = call.active_at or t
        call.state_changed_at = t
    elif call.status == "active" and not both:
        call.status = "reconnecting"
        call.state_changed_at = t
    # Presence alone does not bump the version: only status transitions do (so a ringing call's
    # expected_version is not invalidated when the caller's media joins early).
    if call.status != before:
        call.version += 1
    await db.flush()
    await emit_call(db, call)
