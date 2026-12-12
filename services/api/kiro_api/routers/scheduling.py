from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, authorized_conversation, current_actor, staff_actor
from ..config import get_settings
from ..core import not_found, now
from ..db import get_db
from ..domain import reminders as R
from ..domain import scheduling as SCH
from ..models import ActionProposal, Appointment, AppointmentSlot, Conversation, Patient, ReminderSchedule
from ..serial import action_out, reminder_out

router = APIRouter(prefix="/v1", tags=["scheduling"])


@router.get("/appointments/availability", response_model=list[S.SlotOut])
async def availability(conversation_id: uuid.UUID, days: int = Query(21, ge=1, le=90), actor: Actor = Depends(staff_actor),
                       db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    if get_settings().effective_scheduling == "disabled":
        return []
    await SCH.calendar_patient(db, conv, conv.patient_id)
    t = await now(db)
    rows = (await db.execute(select(AppointmentSlot).where(
        AppointmentSlot.org_id == conv.org_id, AppointmentSlot.starts_at > t + timedelta(minutes=30),
        AppointmentSlot.ends_at > AppointmentSlot.starts_at,
        AppointmentSlot.starts_at < t + timedelta(days=days)).order_by(AppointmentSlot.starts_at))).scalars().all()
    return [S.SlotOut(id=r.id, starts_at=r.starts_at, ends_at=r.ends_at, clinician=r.clinician, location=r.location,
                      available=r.reserved_by is None, version=r.version) for r in rows]


@router.get("/conversations/{conversation_id}/appointments", response_model=list[S.PatientAppointmentOut])
async def my_appointments(conversation_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Patient-safe view: confirmed appointments plus 'requested' changes that are not yet confirmed."""
    conv = await authorized_conversation(db, actor, conversation_id)
    appts = (await db.execute(SCH.appointments_for(conv.patient_id)
                              .order_by(Appointment.starts_at))).scalars().all()
    pending = (await db.execute(select(ActionProposal).where(
        ActionProposal.conversation_id == conv.id, ActionProposal.patient_id == conv.patient_id,
        ActionProposal.status.in_(("proposed", "approved", "executing", "unknown"))))).scalars().all()
    pend_by_appt = {p.arguments.get("appointment_id"): p for p in pending}
    out = []
    for a in appts:
        p = pend_by_appt.get(str(a.id))
        out.append({
            "id": str(a.id), "kind": a.kind, "starts_at": a.starts_at.isoformat(), "ends_at": a.ends_at.isoformat(),
            "timezone": a.timezone, "clinician": a.clinician, "location": a.location,
            "status": "cancelled" if a.status == "cancelled" else "confirmed",
            "change_requested": bool(p), "requested_starts_at": p.arguments.get("slot_starts_at") if p else None,
            "synthetic": a.synthetic,
        })
    return out


@router.get("/conversations/{conversation_id}/action-proposals", response_model=list[S.ActionOut])
async def list_actions(conversation_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    rows = (await db.execute(select(ActionProposal).where(ActionProposal.conversation_id == conv.id,
                                                          ActionProposal.patient_id == conv.patient_id)
                             .order_by(ActionProposal.created_at.desc()).limit(20))).scalars().all()
    return [action_out(a) for a in rows]


@router.post("/action-proposals", response_model=S.ActionOut)
async def create_action(req: S.CreateActionRequest, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, req.conversation_id)
    a = await SCH.create_action(db, actor, conv, req.tool, req.appointment_id, req.slot_id,
                                req.patient_confirmation_message_id, req.staff_attestation)
    await db.commit()
    return action_out(a)


async def _authorized_action(db: AsyncSession, actor: Actor, action_id: uuid.UUID) -> ActionProposal:
    a = await db.get(ActionProposal, action_id)
    if a is None:
        raise not_found("action")
    conv = await authorized_conversation(db, actor, a.conversation_id)
    if conv.patient_id != a.patient_id:
        raise not_found("action")
    return a


@router.post("/action-proposals/{action_id}/approve-and-execute", response_model=S.ActionOut)
async def approve_execute(action_id: uuid.UUID, req: S.ApproveActionRequest, actor: Actor = Depends(staff_actor),
                          db: AsyncSession = Depends(get_db)):
    await _authorized_action(db, actor, action_id)
    await db.close()
    return action_out(await SCH.approve_and_execute(actor, action_id, req.expected_version))


@router.post("/action-proposals/{action_id}/reconcile", response_model=S.ActionOut)
async def reconcile(action_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    await _authorized_action(db, actor, action_id)
    SCH.require_scheduling()
    await db.close()
    return action_out(await SCH.reconcile(action_id))


@router.post("/action-proposals/{action_id}/reject", response_model=S.ActionOut)
async def reject_action(action_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    await _authorized_action(db, actor, action_id)
    a = await db.get(ActionProposal, action_id, with_for_update=True, populate_existing=True)
    if a.status == "proposed":
        a.status = "rejected"
        a.version += 1
        from ..core import append_event
        await append_event(db, a.conversation_id, "action.updated", {"action": action_out(a).model_dump(mode="json")}, audience="staff")
    await db.commit()
    return action_out(a)


# ---------------------------------------------------------------- reminders


async def _authorized_reminder(db: AsyncSession, actor: Actor, rid: uuid.UUID) -> ReminderSchedule:
    r = await db.get(ReminderSchedule, rid)
    if r is None:
        raise not_found("reminder")
    await authorized_conversation(db, actor, r.conversation_id)
    if actor.role == "patient" and r.approval_id is None:
        raise not_found("reminder")
    return r


@router.get("/conversations/{conversation_id}/reminder-schedules", response_model=list[S.ReminderOut])
async def list_reminders(conversation_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    q = select(ReminderSchedule).where(ReminderSchedule.conversation_id == conv.id)
    if actor.role == "patient":
        q = q.where(ReminderSchedule.approval_id.is_not(None))
    rows = (await db.execute(q.order_by(ReminderSchedule.created_at.desc()).limit(30))).scalars().all()
    return [await reminder_out(db, r) for r in rows]


@router.post("/reminder-schedules", response_model=S.ReminderOut)
async def create_reminder(req: S.CreateReminderRequest, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, req.conversation_id)
    r = await R.create_schedule(db, actor, conv, req.source_kind, req.source_id, req.local_times, req.start_date, req.end_date)
    await db.commit()
    return await reminder_out(db, r)


@router.patch("/reminder-schedules/{reminder_id}", response_model=S.ReminderOut)
async def edit_reminder(reminder_id: uuid.UUID, req: S.EditReminderRequest, actor: Actor = Depends(staff_actor),
                        db: AsyncSession = Depends(get_db)):
    await _authorized_reminder(db, actor, reminder_id)
    r = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.id == reminder_id).with_for_update())).scalar_one()
    r = await R.edit_schedule(db, actor, r, req)
    await db.commit()
    return await reminder_out(db, r)


@router.post("/reminder-schedules/{reminder_id}/approve", response_model=S.ReminderOut)
async def approve_reminder(reminder_id: uuid.UUID, req: S.ApproveReminderRequest, actor: Actor = Depends(staff_actor),
                           db: AsyncSession = Depends(get_db)):
    await _authorized_reminder(db, actor, reminder_id)
    r = await R.approve_schedule(db, actor, reminder_id, req.expected_revision, req.content_hash)
    await db.commit()
    return await reminder_out(db, r)


@router.post("/reminder-schedules/{reminder_id}/cancel", response_model=S.ReminderOut)
async def cancel_reminder(reminder_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    await _authorized_reminder(db, actor, reminder_id)
    r = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.id == reminder_id).with_for_update())).scalar_one()
    r = await R.stop_schedule(db, r, "cancelled", f"cancelled_by_{actor.role}")
    await db.commit()
    return await reminder_out(db, r)


@router.post("/reminder-schedules/{reminder_id}/stop", response_model=S.ReminderOut)
async def stop_reminder(reminder_id: uuid.UUID, actor: Actor = Depends(current_actor), db: AsyncSession = Depends(get_db)):
    """Patients can always stop reminders."""
    await _authorized_reminder(db, actor, reminder_id)
    r = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.id == reminder_id).with_for_update())).scalar_one()
    r = await R.stop_schedule(db, r, "stopped", f"stopped_by_{actor.role}")
    await db.commit()
    return await reminder_out(db, r)


@router.post("/conversations/{conversation_id}/reminders-opt-out", response_model=dict)
async def opt_out(conversation_id: uuid.UUID, opt_out: bool = True, actor: Actor = Depends(current_actor),
                  db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    if actor.role != "patient":
        raise not_found()
    p = (await db.execute(select(Patient).where(Patient.id == conv.patient_id).with_for_update())).scalar_one()
    p.reminders_opt_out = opt_out
    await db.commit()
    return {"reminders_opt_out": opt_out}


_ = Conversation
