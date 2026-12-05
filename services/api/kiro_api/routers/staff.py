"""Staff-only endpoints. Every route depends on `staff_actor` + per-patient assignment checks.
Patients receive 404 (not 403) so the existence of staff resources is not revealed."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, authorized_conversation, authorized_patient_for_staff, staff_actor
from ..core import AppError, conflict, not_found, now
from ..db import get_db
from ..domain import drafts as D
from ..domain.records import supersede_fact
from ..models import Appointment, Call, ChatMessage, Draft, FamilyLink, PatientRecordFact, User
from ..serial import draft_out
from ..tasks import spawn

router = APIRouter(prefix="/v1", tags=["staff"])


@router.get("/patients/{patient_id}/context", response_model=S.PatientContextOut)
async def patient_context(patient_id: uuid.UUID, response: Response, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    p = await authorized_patient_for_staff(db, actor, patient_id)
    response.headers["Cache-Control"] = "private, no-store"
    facts = (await db.execute(select(PatientRecordFact).where(PatientRecordFact.patient_id == p.id)
                              .order_by(PatientRecordFact.fact_key, PatientRecordFact.version.desc()))).scalars().all()
    appts = (await db.execute(select(Appointment).where(Appointment.patient_id == p.id)
                              .order_by(Appointment.starts_at))).scalars().all()
    caregivers = await db.execute(
        select(User.display_name, FamilyLink.grants)
        .join(FamilyLink, FamilyLink.caregiver_id == User.id)
        .where(FamilyLink.patient_id == p.id, FamilyLink.status == "active", User.org_id == p.org_id)
        .order_by(User.display_name, FamilyLink.id)
    )
    return S.PatientContextOut(
        patient_id=p.id, display_name=p.display_name, preferred_language=p.preferred_language, timezone=p.timezone,
        reminders_opt_out=p.reminders_opt_out, facts=[S.RecordFactOut.model_validate(f) for f in facts],
        appointments=[S.AppointmentOut.model_validate(a) for a in appts],
        family_caregivers=[
            S.ClinicFamilyCaregiverOut(display_name=name, grants=S.FamilyGrants.model_validate(grants))
            for name, grants in caregivers
        ],
    )


@router.post("/record-facts/{fact_id}/supersede", response_model=S.RecordFactOut)
async def update_fact(fact_id: uuid.UUID, req: S.RecordFactUpdateRequest, actor: Actor = Depends(staff_actor),
                      db: AsyncSession = Depends(get_db)):
    """Demo path for a clinician updating a synthetic instruction (to exercise stale-draft / reminder invalidation)."""
    f = await db.get(PatientRecordFact, fact_id)
    if f is None:
        raise not_found("record")
    await authorized_patient_for_staff(db, actor, f.patient_id)
    if actor.role not in ("nurse", "doctor"):
        raise not_found("record")
    new = await supersede_fact(db, actor, fact_id, req.expected_version, req.content, req.content_patient_language,
                               req.structured, (await now(db)).date())
    await db.commit()
    return S.RecordFactOut.model_validate(new)


async def _authorized_draft(db: AsyncSession, actor: Actor, draft_id: uuid.UUID) -> Draft:
    d = await db.get(Draft, draft_id)
    if d is None:
        raise not_found("draft")
    await authorized_conversation(db, actor, d.conversation_id)
    return d


@router.get("/conversations/{conversation_id}/drafts", response_model=list[S.DraftOut])
async def list_drafts(conversation_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    rows = (await db.execute(select(Draft).where(Draft.conversation_id == conv.id).order_by(Draft.created_at.desc()).limit(30))).scalars().all()
    return [draft_out(d) for d in rows]


@router.post("/conversations/{conversation_id}/drafts", response_model=S.DraftOut)
async def create_draft(conversation_id: uuid.UUID, req: S.CreateReplyDraftRequest, actor: Actor = Depends(staff_actor),
                       db: AsyncSession = Depends(get_db)):
    conv = await authorized_conversation(db, actor, conversation_id)
    qid = req.question_message_id
    if qid is None:
        last = (await db.execute(select(ChatMessage).where(ChatMessage.conversation_id == conv.id,
                                                           ChatMessage.sender_role == "patient")
                                 .order_by(ChatMessage.created_at.desc()).limit(1))).scalar_one_or_none()
        qid = last.id if last else None
    d = await D.create_reply_draft(db, actor, conv, qid)
    await db.commit()
    spawn(D.generate_reply(d.id, req.instruction))
    return draft_out(d)


@router.post("/calls/{call_id}/summary-drafts", response_model=S.DraftOut)
async def create_summary(call_id: uuid.UUID, req: S.CreateSummaryDraftRequest, actor: Actor = Depends(staff_actor),
                         db: AsyncSession = Depends(get_db)):
    call = await db.get(Call, call_id)
    if call is None:
        raise not_found("call")
    await authorized_conversation(db, actor, call.conversation_id)
    if not req.interim and call.status not in ("ended",):
        raise conflict("call_not_ended", "Final summaries are available after the call ends. Request an interim summary instead.")
    if call.status in ("ringing", "declined", "missed", "cancelled"):
        raise conflict("call_not_connected", "This call was never connected.")
    d = await D.create_summary_draft(db, actor, call, req.interim)
    await db.commit()
    spawn(D.generate_summary(d.id))
    return draft_out(d)


@router.get("/drafts/{draft_id}", response_model=S.DraftOut)
async def get_draft(draft_id: uuid.UUID, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    return draft_out(await _authorized_draft(db, actor, draft_id))


@router.patch("/drafts/{draft_id}", response_model=S.DraftOut)
async def edit_draft(draft_id: uuid.UUID, req: S.DraftEditRequest, actor: Actor = Depends(staff_actor),
                     db: AsyncSession = Depends(get_db)):
    await _authorized_draft(db, actor, draft_id)
    d = (await db.execute(select(Draft).where(Draft.id == draft_id).with_for_update())).scalar_one()
    d = await D.edit_draft(db, actor, d, req.expected_revision, req.staff_text, req.patient_text, req.retranslate)
    await db.commit()
    return draft_out(d)


@router.post("/drafts/{draft_id}/reject", response_model=S.DraftOut)
async def reject(draft_id: uuid.UUID, req: S.RejectRequest, actor: Actor = Depends(staff_actor), db: AsyncSession = Depends(get_db)):
    await _authorized_draft(db, actor, draft_id)
    d = (await db.execute(select(Draft).where(Draft.id == draft_id).with_for_update())).scalar_one()
    d = await D.reject_draft(db, actor, d, req.expected_revision)
    await db.commit()
    return draft_out(d)


@router.post("/drafts/{draft_id}/approve-and-send", response_model=S.ApproveResult)
async def approve_and_send(draft_id: uuid.UUID, req: S.ApproveAndSendRequest, actor: Actor = Depends(staff_actor),
                           db: AsyncSession = Depends(get_db)):
    await _authorized_draft(db, actor, draft_id)
    try:
        d, approval, dup = await D.approve_and_send(db, actor, draft_id, req.expected_revision, req.content_hash)
    except D.StaleSource as e:
        await db.commit()  # persist the 'stale' status so every reviewer sees it
        raise AppError(409, "stale_source", "A record this draft relies on has changed. Regenerate or re-review.",
                       {"stale": [{"kind": r["kind"], "id": str(r["id"])} for r in e.stale]})
    await db.commit()
    if not dup:
        from ..domain.delivery import dispatch_pending
        spawn(dispatch_pending())
    return S.ApproveResult(draft=draft_out(d), approval=S.ApprovalOut.model_validate(approval), duplicate=dup)
