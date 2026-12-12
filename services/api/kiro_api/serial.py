"""ORM -> contract serializers. The only place patient-visible payload shapes are built."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import schemas as S
from .config import get_settings
from .languages import text_language
from .models import (
    ActionProposal,
    Call,
    ChatMessage,
    Draft,
    ReminderOccurrence,
    ReminderSchedule,
    TranscriptSegment,
    Translation,
    User,
)

_SPEAKABLE = ("approved_reply", "approved_summary", "action_result", "reminder", "offer")


async def person(db: AsyncSession, user_id: uuid.UUID | None) -> S.PersonRef | None:
    if user_id is None:
        return None
    u = await db.get(User, user_id)
    return S.PersonRef(id=u.id, display_name=u.display_name, role=u.role) if u else None


def translation_out(t: Translation | None) -> S.MachineTranslation | None:
    if t is None:
        return None
    return S.MachineTranslation(
        target_language=t.target_language,
        text=t.text,
        status=t.status,  # type: ignore[arg-type]
        provider=t.provider,
        source_revision=t.source_revision,
        clarification_needed=t.clarification_needed,
        uncertain_spans=t.uncertain_spans or [],
        critical_entities=t.critical_entities or [],
    )


async def translation_for(db: AsyncSession, kind: str, source_id: uuid.UUID, target: str) -> Translation | None:
    return (
        await db.execute(
            select(Translation).where(
                Translation.source_kind == kind, Translation.source_id == source_id, Translation.target_language == target
            )
        )
    ).scalar_one_or_none()


async def message_out(db: AsyncSession, m: ChatMessage, viewer_language: str | None = None) -> S.MessageOut:
    tr = None
    if viewer_language and m.origin == "human" and m.language != viewer_language:
        tr = translation_out(await translation_for(db, "message", m.id, viewer_language))
    settings = get_settings()
    return S.MessageOut(
        id=m.id,
        conversation_id=m.conversation_id,
        sender=await person(db, m.sender_user_id),
        sender_role=m.sender_role,
        origin=m.origin,  # type: ignore[arg-type]
        text=m.text,
        language=m.language,
        approved_counterpart_text=m.approved_counterpart_text,
        approved_counterpart_language=m.approved_counterpart_language,
        reviewer_name=m.reviewer_name,
        reviewer_role=m.reviewer_role,
        card=m.card,
        call_id=m.call_id,
        created_at=m.created_at,
        translation=tr,
        speech_available=settings.tts_enabled and settings.live_ai_configured and m.origin in _SPEAKABLE,
        offer=await offer_for_message(db, m),
    )


async def offer_for_message(db: AsyncSession, m: ChatMessage) -> S.OfferOut | None:
    card = m.card or {}
    if card.get("type") != "offer" or not card.get("offer_id"):
        return None
    from .models import Suggestion

    sg = await db.get(Suggestion, uuid.UUID(card["offer_id"]))
    return await offer_out(db, sg) if sg is not None and sg.offer_message_id is not None else None


_OFFER_STATUS = {"offered": "offered", "accepted": "accepted", "booked": "booked", "declined": "declined",
                 "failed": "failed", "dismissed": "withdrawn", "expired": "expired"}


async def offer_out(db: AsyncSession, sg) -> S.OfferOut:
    """Patient-visible view of a SENT suggestion. Never call this for a suggestion that was not sent."""
    from .models import Appointment, Patient

    kind = "Follow-up review"
    if sg.appointment_id:
        query = select(Appointment.kind).where(Appointment.id == sg.appointment_id, Appointment.patient_id == sg.patient_id)
        if get_settings().app_env == "production":
            query = query.where(Appointment.synthetic.is_(False))
        kind = await db.scalar(query)
    patient = await db.get(Patient, sg.patient_id)
    return S.OfferOut(
        id=sg.id, conversation_id=sg.conversation_id, status=_OFFER_STATUS.get(sg.status, "expired"),  # type: ignore[arg-type]
        tool=sg.tool, appointment_kind=kind, starts_at=sg.starts_at,
        ends_at=sg.ends_at, timezone=sg.timezone, clinician=sg.clinician, location=sg.location,
        previous_starts_at=sg.previous_starts_at, text=sg.offer_text or "", language=text_language(patient.preferred_language),
        responded_at=sg.responded_at, message_id=sg.offer_message_id,
    )


async def call_out(db: AsyncSession, c: Call) -> S.CallOut:
    return S.CallOut(
        id=c.id,
        conversation_id=c.conversation_id,
        caller=await person(db, c.caller_user_id),
        callee=await person(db, c.callee_user_id),
        status=c.status,  # type: ignore[arg-type]
        end_reason=c.end_reason,
        version=c.version,
        patient_language=c.patient_language,
        staff_language=c.staff_language,
        patient_consent=c.patient_consent,
        staff_consent=c.staff_consent,
        caller_in_room=c.caller_in_room,
        callee_in_room=c.callee_in_room,
        assist_status=c.assist_status,
        created_at=c.created_at,
        accepted_at=c.accepted_at,
        active_at=c.active_at,
        ended_at=c.ended_at,
        ring_timeout_s=get_settings().call_ring_timeout_s,
        interpreter_listeners=list(c.interpreter_listeners or []),
        interpreter_active_for=interpreter_active_for(c),
    )


def interpreter_active_for(c: Call) -> list[str]:
    """Who actually hears Kiro's interpreter voice now: listeners who opted in, only while the call is active and
    BOTH humans consented to captions (interpreting speaks the final translated caption, so it needs captions)."""
    if c.status != "active" or c.patient_consent is not True or c.staff_consent is not True:
        return []
    members = {str(c.caller_user_id), str(c.callee_user_id)}
    return [u for u in (c.interpreter_listeners or []) if u in members]


async def segment_out(db: AsyncSession, seg: TranscriptSegment, target: str | None,
                      staff_view: bool = True) -> S.TranscriptSegmentOut:
    tr = None
    if target and target != seg.language and seg.state in ("final", "corrected"):
        t = await translation_for(db, "segment", seg.id, target)
        # Never show a translation of an older revision as current.
        if t is not None and t.source_revision == seg.revision:
            tr = translation_out(t)
    return S.TranscriptSegmentOut(
        id=seg.id,
        call_id=seg.call_id,
        speaker_role=seg.speaker_role,
        speaker=await person(db, seg.speaker_user_id),
        utterance_seq=seg.utterance_seq,
        revision=seg.revision,
        state=seg.state,  # type: ignore[arg-type]
        text=seg.text,
        machine_text=seg.machine_text,
        language=seg.language,
        timing_kind=seg.timing_kind,
        started_at=seg.started_at,
        ended_at=seg.ended_at,
        provider=seg.provider,
        provider_confidence=seg.provider_confidence,
        uncertainty_reasons=seg.uncertainty_reasons or [],
        # Staff-only annotations are never sent to patients.
        flagged=seg.flagged if staff_view else False,
        correction_reason=seg.correction_reason if staff_view else None,
        translation=tr,
        shown_to_listener_at=seg.shown_to_listener_at,
    )


def readback_out(r) -> S.ReadbackOut:
    return S.ReadbackOut.model_validate(r)


def session_out(x) -> S.CompanionSessionOut:
    return S.CompanionSessionOut.model_validate(x)


def turn_out(t) -> S.CompanionTurnOut:
    return S.CompanionTurnOut.model_validate(t)


def checkin_out(c, staff_view: bool = False) -> S.CheckInOut:
    out = S.CheckInOut.model_validate(c)
    if not staff_view:
        out.highlights = []  # machine notes for the care team are staff-only
    return out


def nudge_out(n) -> S.NudgeOut:
    return S.NudgeOut.model_validate(n)


def alert_out(a, quote: str | None = None) -> S.CompanionAlertOut:
    out = S.CompanionAlertOut.model_validate(a)
    out.quote = quote
    return out


def draft_out(d: Draft) -> S.DraftOut:
    return S.DraftOut.model_validate(d)


def action_out(a: ActionProposal) -> S.ActionOut:
    return S.ActionOut.model_validate(a)


async def reminder_out(db: AsyncSession, r: ReminderSchedule, with_occurrences: bool = True) -> S.ReminderOut:
    occ: list[dict] = []
    if with_occurrences:
        rows = (
            await db.execute(
                select(ReminderOccurrence)
                .where(ReminderOccurrence.schedule_id == r.id)
                .order_by(ReminderOccurrence.due_at.desc())
                .limit(10)
            )
        ).scalars()
        occ = [{"due_at": o.due_at.isoformat(), "status": o.status, "message_id": str(o.message_id) if o.message_id else None}
               for o in rows]
    out = S.ReminderOut.model_validate(r)
    out.occurrences = occ
    return out
