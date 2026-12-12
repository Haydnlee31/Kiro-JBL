"""Proactive appointment suggestions (Amendment B3): detect → staff one-tap send → patient accepts → booked + reminders.

Rules enforced here (not in the UI):
* A suggestion is staff-only until a staff member taps Send. That tap is the approval: an immutable
  `Approval(kind="suggestion")` binds tool, arguments, entity versions, the exact offer text hash and the reminder plan.
* The offer text, the patient's response text and the confirmation are fixed application templates (no model text).
* The patient's Accept is the patient confirmation (a patient-authored chat message); only then does the scheduling
  gateway execute, with the bound idempotency key and entity versions. Failure preserves the original booking and
  Kiro re-proposes the next slot to staff.
* Reminders bound by the tap are created and activated only after an authoritative successful booking.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai.intents import DAY_NAMES, Intent, Preference, extract_intent
from ..auth import Actor, authorized_conversation
from ..config import get_settings
from ..core import append_event, audit, canonical_hash, conflict, invalid, not_found, now
from ..db import session_scope
from ..languages import text_language
from ..models import (
    SUGGESTION_OPEN,
    ActionProposal,
    Appointment,
    AppointmentSlot,
    Approval,
    ChatMessage,
    Conversation,
    ReminderSchedule,
    Suggestion,
    User,
)
from ..serial import action_out, message_out, offer_out, person
from .scheduling import appointments_for, calendar_patient, execute_local, require_scheduling, slot_details

log = logging.getLogger("kiro.suggestions")
_locks: dict[uuid.UUID, asyncio.Lock] = {}

# ---------------------------------------------------------------- serialization & events


def _pref(sg: Suggestion) -> Preference:
    d = sg.preference or {}
    return Preference(date_from=date.fromisoformat(d["date_from"]) if d.get("date_from") else None,
                      date_to=date.fromisoformat(d["date_to"]) if d.get("date_to") else None,
                      weekdays=list(d.get("weekdays") or []), part_of_day=d.get("part_of_day"), time=d.get("time"),
                      text=d.get("text") or "")


async def suggestion_out(db: AsyncSession, sg: Suggestion, alternatives: bool = True) -> S.SuggestionOut:
    appt = await db.scalar(appointments_for(sg.patient_id).where(Appointment.id == sg.appointment_id)) if sg.appointment_id else None
    alts: list[S.SlotOut] = []
    if alternatives and sg.status == "pending" and sg.tool != "cancel":
        conv = await db.get(Conversation, sg.conversation_id)
        slots, _ = await candidate_slots(db, conv.org_id, sg.timezone, _pref(sg), await now(db),
                                         exclude={sg.slot_id} if sg.slot_id else set(),
                                         avoid_start=appt.starts_at if appt and sg.tool == "reschedule" else None, n=3)
        alts = [S.SlotOut(id=x.id, starts_at=x.starts_at, ends_at=x.ends_at, clinician=x.clinician, location=x.location,
                          available=True, version=x.version) for x in slots]
    return S.SuggestionOut(
        id=sg.id, conversation_id=sg.conversation_id, kind="appointment", status=sg.status,  # type: ignore[arg-type]
        revision=sg.revision, tool=sg.tool,  # type: ignore[arg-type]
        appointment_id=sg.appointment_id, appointment_kind=appt.kind if appt else None,
        appointment_version=sg.appointment_version, slot_id=sg.slot_id, starts_at=sg.starts_at, ends_at=sg.ends_at,
        timezone=sg.timezone, clinician=sg.clinician, location=sg.location, previous_starts_at=sg.previous_starts_at,
        preference=S.SuggestionPreference(**(sg.preference or {})), matches_preference=sg.matches_preference,
        rationale=sg.rationale, trigger_quote=sg.trigger_quote, trigger_source=sg.trigger_source,  # type: ignore[arg-type]
        requested_by=sg.requested_by, evidence=sg.evidence or [], newer_request=sg.newer_request,  # type: ignore[arg-type]
        offer_text=sg.offer_text, offer_text_en=sg.offer_text_en,
        reminder_plan=[S.ReminderPlanItem(**r) for r in (sg.reminder_plan or [])], failure_reason=sg.failure_reason,
        supersedes_id=sg.supersedes_id, action_id=sg.action_id, offer_message_id=sg.offer_message_id,
        sent_by=await person(db, sg.sent_by), sent_at=sg.sent_at, responded_at=sg.responded_at,
        closed_at=sg.closed_at, generator=sg.generator, created_at=sg.created_at, updated_at=sg.updated_at,
        alternatives=alts,
    )


async def emit_suggestion(db: AsyncSession, sg: Suggestion) -> None:
    await db.flush()
    await db.refresh(sg)
    out = await suggestion_out(db, sg)
    await append_event(db, sg.conversation_id, "suggestion.updated", {"suggestion": out.model_dump(mode="json")},
                       audience="staff")


async def emit_offer(db: AsyncSession, sg: Suggestion) -> None:
    """Patient-visible. Only for suggestions that were SENT by staff."""
    if sg.offer_message_id is None:
        return
    await append_event(db, sg.conversation_id, "offer.updated", {"offer": (await offer_out(db, sg)).model_dump(mode="json")})


# ---------------------------------------------------------------- slots


def _matches(local: datetime, pref: Preference) -> bool:
    if pref.date_from and local.date() < pref.date_from:
        return False
    if pref.date_to and local.date() > pref.date_to:
        return False
    if pref.weekdays and local.weekday() not in pref.weekdays:
        return False
    if pref.time:
        hh, mm = map(int, pref.time.split(":"))
        if abs((local.hour * 60 + local.minute) - (hh * 60 + mm)) > 60:
            return False
    elif pref.part_of_day:
        part = "morning" if local.hour < 12 else ("afternoon" if local.hour < 17 else "evening")
        if part != pref.part_of_day:
            return False
    return True


async def candidate_slots(db: AsyncSession, org_id: uuid.UUID, tz: str, pref: Preference, t: datetime,
                          exclude: set = frozenset(), avoid_start: datetime | None = None,
                          n: int = 1) -> tuple[list[AppointmentSlot], bool]:
    """Earliest free slots matching the preferred window (same org, ≥1 h ahead, within the horizon).
    Returns (slots, matched). If nothing matches, the earliest free slots overall with matched=False."""
    if get_settings().effective_scheduling == "disabled":
        return [], False
    horizon = t + timedelta(days=get_settings().suggestion_horizon_days)
    if pref.date_to:
        horizon = max(horizon, datetime.combine(pref.date_to + timedelta(days=1), time(0), tzinfo=ZoneInfo(tz)))
    rows = (await db.execute(select(AppointmentSlot).where(
        AppointmentSlot.org_id == org_id, AppointmentSlot.reserved_by.is_(None), AppointmentSlot.ends_at > AppointmentSlot.starts_at,
        AppointmentSlot.starts_at > t + timedelta(hours=1), AppointmentSlot.starts_at < horizon)
        .order_by(AppointmentSlot.starts_at, AppointmentSlot.id))).scalars().all()
    rows = [r for r in rows if r.id not in exclude and (avoid_start is None or r.starts_at != avoid_start)]
    zone = ZoneInfo(tz)
    hit = [r for r in rows if _matches(r.starts_at.astimezone(zone), pref)]
    return (hit[:n], True) if hit else (rows[:n], False)


def _when(dt: datetime | None, tz: str, lang: str) -> str:
    from .scheduling import fmt_local

    return fmt_local(dt.isoformat(), tz, lang) if dt else ""


# ---------------------------------------------------------------- detection


def _evidence(trigger: dict, at: datetime) -> dict:
    return {"source": trigger.get("source"), "id": trigger.get("id"), "role": trigger.get("role"),
            "quote": (trigger.get("text") or "")[:200], "english": (trigger.get("english") or None),
            "at": at.isoformat()}


async def detect(conversation_id: uuid.UUID, trigger: dict) -> Suggestion | None:
    """Background task: run the extractor on the recent window and create/update the open suggestion."""
    lock = _locks.setdefault(conversation_id, asyncio.Lock())
    async with lock:
        try:
            return await _detect(conversation_id, trigger)
        except Exception:
            log.exception("suggestion detection failed")
            return None


async def _detect(conversation_id: uuid.UUID, trigger: dict) -> Suggestion | None:
    from .watch import recent_turns

    s = get_settings()
    if s.effective_scheduling == "disabled":
        return None
    async with session_scope() as db:
        conv = await db.get(Conversation, conversation_id)
        if conv is None:
            return None
        patient = await calendar_patient(db, conv, conv.patient_id)
        t = await now(db)
        tz = patient.timezone
        turns = await recent_turns(db, conversation_id, limit=s.suggestion_window_turns)
        if trigger.get("id") and not any(x["id"] == trigger["id"] for x in turns):
            turns.append({k: trigger.get(k) for k in ("id", "source", "role", "text", "language", "english")})
        appts = (await db.execute(appointments_for(patient.id).where(
            Appointment.status == "booked", Appointment.starts_at > t)
            .order_by(Appointment.starts_at))).scalars().all()
        local_today = t.astimezone(ZoneInfo(tz)).date()
        ctx = {
            "today": local_today.isoformat(), "weekday": DAY_NAMES[local_today.weekday()], "timezone": tz,
            "appointments": [{"id": str(a.id), "kind": a.kind, "starts_at_local": _when(a.starts_at, tz, "en"),
                              "clinician": a.clinician, "location": a.location} for a in appts],
            "turns": [{k: v for k, v in x.items() if k not in ("id",)} for x in turns],
            "trigger": {k: trigger.get(k) for k in ("source", "role", "text", "language", "english")},
        }
    intent = await extract_intent(ctx)
    if intent.intent not in ("book", "reschedule", "cancel"):
        return None
    return await _upsert(conversation_id, trigger, intent)


async def _upsert(conversation_id: uuid.UUID, trigger: dict, intent: Intent) -> Suggestion | None:
    if get_settings().effective_scheduling == "disabled":
        return None
    async with session_scope() as db:
        # Serialize per conversation across processes (API + worker both detect).
        conv = (await db.execute(select(Conversation).where(Conversation.id == conversation_id)
                                 .with_for_update())).scalar_one()
        patient = await calendar_patient(db, conv, conv.patient_id)
        t = await now(db)
        tz = patient.timezone
        await expire_stale(db, conversation_id)
        appts = (await db.execute(appointments_for(patient.id).where(
            Appointment.status == "booked", Appointment.starts_at > t)
            .order_by(Appointment.starts_at))).scalars().all()
        by_id = {str(a.id): a for a in appts}
        tool, pref = intent.intent, intent.preference
        appt = by_id.get(intent.appointment_id or "") if tool in ("reschedule", "cancel") else None
        if tool in ("reschedule", "cancel") and appt is None:
            if appts:
                appt = appts[0]  # the extractor's id was missing/invalid: the soonest booking (staff will see it)
            elif tool == "reschedule":
                tool = "book"
            else:
                return None
        if tool == "reschedule" and appt is not None and _matches(appt.starts_at.astimezone(ZoneInfo(tz)), pref) \
                and (pref.weekdays or pref.part_of_day or pref.time or pref.date_from):
            return None  # the booking already satisfies what was asked (e.g. "see you Thursday afternoon")
        slot, matched = None, True
        if tool != "cancel":
            slots, matched = await candidate_slots(db, conv.org_id, tz, pref, t,
                                                   avoid_start=appt.starts_at if appt else None)
            slot = slots[0] if slots else None
        fp = f"{tool}|{appt.id if appt else '-'}|{pref.key()}"
        ev = _evidence(trigger, t)
        open_sg = (await db.execute(select(Suggestion).where(
            Suggestion.conversation_id == conversation_id, Suggestion.kind == "appointment",
            Suggestion.status.in_(SUGGESTION_OPEN)).with_for_update())).scalar_one_or_none()
        if open_sg is not None:
            if open_sg.status != "pending":
                if open_sg.fingerprint != fp:
                    open_sg.newer_request = {"tool": tool, "preference": pref.as_dict(), "quote": intent.quote,
                                             "rationale": intent.rationale, "at": t.isoformat()}
                    open_sg.updated_at = t
                    await emit_suggestion(db, open_sg)
                return open_sg
            if open_sg.fingerprint == fp and open_sg.slot_id == (slot.id if slot else None):
                open_sg.evidence = (list(open_sg.evidence or []) + [ev])[-5:]
                open_sg.updated_at = t
                await emit_suggestion(db, open_sg)
                return open_sg
            _apply_proposal(open_sg, tool, appt, slot, matched, pref, intent, tz, fp)
            open_sg.evidence = (list(open_sg.evidence or []) + [ev])[-5:]
            open_sg.trigger_quote, open_sg.trigger_source = intent.quote or trigger.get("text"), trigger.get("source")
            open_sg.trigger_ref_id = uuid.UUID(trigger["id"]) if trigger.get("id") else None
            open_sg.revision += 1
            open_sg.updated_at = t
            await emit_suggestion(db, open_sg)
            await audit(db, None, "suggestion.update", "suggestion", open_sg.id, entity_version=open_sg.revision)
            return open_sg
        # Not re-raised: a request staff dismissed in this conversation, or one just completed/declined.
        recent = (await db.execute(select(Suggestion).where(
            Suggestion.conversation_id == conversation_id, Suggestion.fingerprint == fp,
            Suggestion.status.in_(("dismissed", "booked", "declined"))))).scalars().all()
        if any(r.status == "dismissed" or (r.closed_at and r.closed_at > t - timedelta(hours=24)) for r in recent):
            return None
        sg = Suggestion(id=uuid.uuid4(), conversation_id=conversation_id, patient_id=patient.id, kind="appointment",
                        status="pending", revision=1, trigger_source=trigger.get("source") or "chat",
                        trigger_ref_id=uuid.UUID(trigger["id"]) if trigger.get("id") else None,
                        trigger_quote=intent.quote or trigger.get("text"), requested_by=intent.requested_by,
                        evidence=[ev], timezone=tz, created_at=t, updated_at=t, tool=tool)
        _apply_proposal(sg, tool, appt, slot, matched, pref, intent, tz, fp)
        db.add(sg)
        await emit_suggestion(db, sg)
        await audit(db, None, "suggestion.create", "suggestion", sg.id, entity_version=sg.revision)
        return sg


def _apply_proposal(sg: Suggestion, tool: str, appt: Appointment | None, slot: AppointmentSlot | None, matched: bool,
                    pref: Preference, intent: Intent, tz: str, fp: str) -> None:
    sg.tool, sg.fingerprint, sg.generator = tool, fp, intent.generator
    sg.preference = pref.as_dict()
    sg.appointment_id = appt.id if appt else None
    sg.appointment_version = appt.version if appt else None
    sg.previous_starts_at = appt.starts_at if appt and tool == "reschedule" else None
    _set_slot(sg, slot, appt, tool)
    note = intent.rationale or ""
    if tool != "cancel":
        if slot is None:
            sg.matches_preference = False
            note += " No free slot was found in the next few weeks; pick one manually."
        elif not matched and (pref.weekdays or pref.part_of_day or pref.time or pref.date_from):
            sg.matches_preference = False
            note += (f" Nothing free matched \"{pref.text}\"; proposing the earliest free slot "
                     f"({_when(slot.starts_at, tz, 'en')}).")
        else:
            sg.matches_preference = True
    else:
        sg.matches_preference = True
    sg.rationale = note.strip()[:1000]


def _set_slot(sg: Suggestion, slot: AppointmentSlot | None, appt: Appointment | None, tool: str) -> None:
    if tool == "cancel":
        sg.slot_id = sg.slot_version = None
        sg.starts_at, sg.ends_at = (appt.starts_at, appt.ends_at) if appt else (None, None)
        sg.clinician, sg.location = (appt.clinician, appt.location) if appt else (None, None)
        return
    sg.slot_id = slot.id if slot else None
    sg.slot_version = slot.version if slot else None
    sg.starts_at = slot.starts_at if slot else None
    sg.ends_at = slot.ends_at if slot else None
    sg.clinician = slot.clinician if slot else None
    sg.location = slot.location if slot else None


async def expire_stale(db: AsyncSession, conversation_id: uuid.UUID) -> None:
    """Lazy expiry: an open suggestion whose time has passed can no longer be offered or accepted."""
    t = await now(db)
    rows = (await db.execute(select(Suggestion).where(
        Suggestion.conversation_id == conversation_id, Suggestion.status.in_(("pending", "offered")),
        Suggestion.starts_at.is_not(None), Suggestion.starts_at <= t + timedelta(minutes=30)).with_for_update())).scalars().all()
    for sg in rows:
        sg.status, sg.closed_at, sg.updated_at = "expired", t, t
        await emit_suggestion(db, sg)
        await emit_offer(db, sg)


# ---------------------------------------------------------------- manual create (staff)


async def create_manual(db: AsyncSession, actor: Actor, conv: Conversation, tool: str,
                        appointment_id: uuid.UUID | None, slot_id: uuid.UUID | None) -> Suggestion:
    require_scheduling()
    patient = await calendar_patient(db, conv, conv.patient_id)
    t = await now(db)
    await expire_stale(db, conv.id)
    if (await db.execute(select(Suggestion.id).where(Suggestion.conversation_id == conv.id,
                                                     Suggestion.status.in_(SUGGESTION_OPEN)))).first():
        raise conflict("suggestion_open", "There is already an open suggestion for this conversation.")
    appt = None
    if tool in ("reschedule", "cancel"):
        appt = await db.scalar(appointments_for(patient.id).where(Appointment.id == appointment_id))
        if appt is None:
            raise invalid("invalid_appointment", "Choose one of this patient's appointments.")
        if appt.status != "booked" or appt.starts_at <= t + timedelta(minutes=30):
            raise conflict("appointment_not_booked", "That appointment is not currently booked.")
    slot = None
    if tool != "cancel":
        if slot_id:
            slot = await db.scalar(select(AppointmentSlot).where(
                AppointmentSlot.id == slot_id, AppointmentSlot.org_id == patient.org_id))
        else:  # no slot chosen: propose the earliest free one (after the current booking, for a reschedule)
            found, _ = await candidate_slots(db, patient.org_id, patient.timezone, Preference(), t,
                                             avoid_start=appt.starts_at if appt else None)
            slot = found[0] if found else None
        if slot is None:
            raise invalid("invalid_slot", "Choose an available slot.")
        if slot.reserved_by is not None or slot.starts_at <= t + timedelta(minutes=30) or slot.ends_at <= slot.starts_at:
            raise conflict("slot_taken", "That slot is no longer available.")
    sg = Suggestion(id=uuid.uuid4(), conversation_id=conv.id, patient_id=patient.id, kind="appointment",
                    status="pending", revision=1, trigger_source="staff", requested_by="staff", evidence=[],
                    timezone=patient.timezone, created_at=t, updated_at=t, tool=tool)
    _apply_proposal(sg, tool, appt, slot, True, Preference(), Intent(intent=tool, rationale="Created by staff.",
                                                                     generator="staff"),
                    patient.timezone, f"{tool}|{appt.id if appt else '-'}|manual:{uuid.uuid4().hex[:6]}")
    db.add(sg)
    await emit_suggestion(db, sg)
    await audit(db, actor.id, "suggestion.create", "suggestion", sg.id, entity_version=sg.revision)
    return sg


# ---------------------------------------------------------------- send (the staff tap = approval)


_KIND_ZH = {"follow-up review": "复诊", "medication review": "药物复查", "blood pressure review": "血压复查",
            "consultation": "门诊"}


def kind_zh(kind: str) -> str:
    """Fixed glossary for appointment kinds in Chinese templates (never model-translated)."""
    return _KIND_ZH.get((kind or "").strip().lower(), kind)


def offer_texts(tool: str, kind: str, starts_at, prev, clinician: str | None, location: str | None, tz: str,
                lang: str) -> tuple[str, str]:
    """Fixed, application-authored offer templates. Returns (patient_text, english)."""
    kz = kind_zh(kind)
    en_when, zh_when = _when(starts_at, tz, "en"), _when(starts_at, tz, "zh")
    en_prev, zh_prev = _when(prev, tz, "en"), _when(prev, tz, "zh")
    if tool == "reschedule":
        en = (f"Your care team can move your {kind} appointment from {en_prev} to {en_when} with {clinician} at "
              f"{location}. Would you like this new time?")
        zh = f"护士可以把您的{kz}预约从 {zh_prev} 改到 {zh_when}（{clinician}，地点：{location}）。您要这个新时间吗？"
    elif tool == "book":
        en = (f"Your care team can book a {kind} appointment for you on {en_when} with {clinician} at {location}. "
              "Would you like this time?")
        zh = f"护士可以为您预约{kz}：{zh_when}（{clinician}，地点：{location}）。您要这个时间吗？"
    else:
        en = f"Your care team can cancel your {kind} appointment on {en_when}. Would you like to cancel it?"
        zh = f"护士可以为您取消 {zh_when} 的{kz}预约。您要取消吗？"
    if lang == "ms":
        when = _when(starts_at, tz, "ms")
        if tool == "cancel":
            return f"Adakah anda mahu membatalkan janji temu {kind} pada {when}?", en
        if tool == "reschedule":
            return (f"Adakah anda mahu menukar janji temu {kind} dari {_when(prev, tz, 'ms')} ke {when} "
                    f"dengan {clinician} di {location}?"), en
        return f"Adakah anda mahu janji temu {kind} pada {when} dengan {clinician} di {location}?", en
    return (zh if lang in ("zh", "yue") else en), en


def response_text(tool: str, response: str, lang: str) -> str:
    if lang == "ms":
        if tool == "cancel":
            return "Ya, sila batalkan." if response == "accept" else "Saya mahu kekalkan janji temu itu."
        return "Ya, waktu itu sesuai." if response == "accept" else "Waktu itu tidak sesuai untuk saya."
    zh = lang in ("zh", "yue")
    if response == "accept":
        if tool == "cancel":
            return "好的，请帮我取消。" if zh else "Yes, please cancel it."
        return "好的，这个时间可以。" if zh else "Yes, that time works for me."
    if tool == "cancel":
        return "先不用取消，谢谢。" if zh else "Please keep it, thank you."
    return "这个时间不方便，谢谢。" if zh else "That time doesn't work for me, thank you."


def reminder_plan(starts_at: datetime, tz: str, kind: str, location: str, lang: str, t: datetime) -> list[dict]:
    """Default follow-up reminders: the day before at 10:00 and the morning of the appointment (08:00, or two hours
    before an appointment that starts before 10:00). Past times are left out."""
    zone = ZoneInfo(tz)
    local = starts_at.astimezone(zone)
    staff = f"Appointment reminder: {kind} on {_when(starts_at, tz, 'en')} at {location}."
    zh = f"预约提醒：您在 {_when(starts_at, tz, 'zh')} 有{kind_zh(kind)}预约，地点：{location}。"
    patient = zh if lang in ("zh", "yue") else staff
    if lang == "ms":
        patient = f"Peringatan janji temu: {kind}, {_when(starts_at, tz, 'ms')} di {location}."
    morning = time(8, 0)
    if local.hour < 10:
        two = local - timedelta(hours=2)
        morning = time(two.hour, 0 if two.minute < 30 else 30)
    items = [(local.date() - timedelta(days=1), time(10, 0)), (local.date(), morning)]
    out = []
    for d, hm in items:
        at = datetime.combine(d, hm, tzinfo=zone)
        if t < at < starts_at:
            out.append({"local_date": d.isoformat(), "local_time": hm.strftime("%H:%M"), "timezone": tz,
                        "staff_text": staff, "patient_text": patient, "patient_language": lang})
    return out


async def send(db: AsyncSession, actor: Actor, suggestion_id: uuid.UUID, expected_revision: int,
               slot_id: uuid.UUID | None) -> Suggestion:
    provider = require_scheduling()
    sg = await db.get(Suggestion, suggestion_id, with_for_update=True, populate_existing=True)
    await expire_stale(db, sg.conversation_id)
    if sg.status != "pending":
        raise conflict("suggestion_not_pending", f"This suggestion is {sg.status}.", {"status": sg.status})
    if sg.revision != expected_revision:
        raise conflict("revision_conflict", "Kiro updated this suggestion. Review it again.",
                       {"current_revision": sg.revision})
    conv = await db.get(Conversation, sg.conversation_id)
    patient = await calendar_patient(db, conv, sg.patient_id)
    t = await now(db)
    appt = None
    if sg.tool in ("cancel", "reschedule"):
        appt = await db.scalar(appointments_for(patient.id).where(Appointment.id == sg.appointment_id))
        if (appt is None or appt.status != "booked" or appt.version != sg.appointment_version
                or appt.starts_at <= t or appt.starts_at != (sg.starts_at if sg.tool == "cancel" else sg.previous_starts_at)):
            raise conflict("appointment_changed", "The appointment changed since Kiro suggested this. Refresh.")
    if sg.tool != "cancel":
        chosen_id = slot_id or sg.slot_id
        if chosen_id is None:
            raise invalid("slot_required", "Choose a time to offer.")
        slot = await db.scalar(select(AppointmentSlot).where(
            AppointmentSlot.id == chosen_id, AppointmentSlot.org_id == conv.org_id))
        if slot is None:
            raise invalid("invalid_slot", "Choose an available slot.")
        if slot.reserved_by is not None or slot.starts_at <= t + timedelta(minutes=30) or slot.ends_at <= slot.starts_at:
            raise conflict("slot_taken", "That slot is no longer available.")
        if slot.id != sg.slot_id:
            _set_slot(sg, slot, appt, sg.tool)
            sg.matches_preference = _matches(slot.starts_at.astimezone(ZoneInfo(sg.timezone)), _pref(sg))
            sg.rationale = (sg.rationale + f" Staff chose {_when(slot.starts_at, sg.timezone, 'en')} instead.")[:1000]
        elif (sg.slot_version != slot.version or sg.starts_at != slot.starts_at or sg.ends_at != slot.ends_at
              or sg.clinician != slot.clinician or sg.location != slot.location):
            raise conflict("slot_changed", "That slot changed. Choose another time.")
    kind = appt.kind if appt else "Follow-up review"
    language = text_language(patient.preferred_language)
    ptext, en = offer_texts(sg.tool, kind, sg.starts_at, sg.previous_starts_at, sg.clinician, sg.location,
                            sg.timezone, language)
    plan = reminder_plan(sg.starts_at, sg.timezone, kind, sg.location or "", language, t) \
        if sg.tool != "cancel" and sg.starts_at else []
    args: dict = {"patient_id": str(patient.id), "kind": kind, "provider": provider}
    versions: dict = {}
    if appt is not None:
        args["appointment_id"] = str(appt.id)
        versions["appointment"] = appt.version
    if sg.tool != "cancel":
        args.update(slot_details(slot))
        versions["slot"] = sg.slot_version
    offer_hash = canonical_hash({"patient_text": ptext, "english": en, "language": language})
    payload = {"suggestion_id": str(sg.id), "revision": sg.revision, "conversation_id": str(sg.conversation_id),
               "patient_id": str(patient.id), "tool": sg.tool, "arguments": args, "entity_versions": versions,
               "offer_text": ptext, "offer_text_en": en, "offer_hash": offer_hash,
               "patient_language": language, "reminder_plan": plan,
               "idempotency_key": f"suggestion:{sg.id}:{sg.revision}", "reviewer_name": actor.user.display_name}
    ap = Approval(kind="suggestion", entity_id=sg.id, entity_revision=sg.revision, reviewer_id=actor.id,
                  reviewer_role=actor.role, payload=payload, payload_hash=canonical_hash(payload))
    db.add(ap)
    await db.flush()
    m = ChatMessage(
        conversation_id=sg.conversation_id, sender_user_id=actor.id, sender_role=actor.role, origin="offer",
        text=ptext, language=language,
        approved_counterpart_text=en if language != "en" else None,
        approved_counterpart_language="en" if language != "en" else None,
        approval_id=ap.id, reviewer_name=actor.user.display_name, reviewer_role=actor.role,
        card={"type": "offer", "offer_id": str(sg.id)}, delivery_key=f"offer:{sg.id}:{sg.revision}",
    )
    db.add(m)
    await db.flush()
    sg.status, sg.approval_id, sg.offer_message_id = "offered", ap.id, m.id
    sg.offer_text, sg.offer_text_en, sg.offer_hash, sg.reminder_plan = ptext, en, offer_hash, plan
    sg.sent_by, sg.sent_at, sg.updated_at = actor.id, t, t
    await db.flush()
    await db.refresh(m)
    await append_event(db, sg.conversation_id, "message.created", {"message": (await message_out(db, m)).model_dump(mode="json")})
    await emit_offer(db, sg)
    await emit_suggestion(db, sg)
    await audit(db, actor.id, "suggestion.send", "suggestion", sg.id, entity_version=sg.revision)
    return sg


async def dismiss(db: AsyncSession, actor: Actor, suggestion_id: uuid.UUID, expected_revision: int | None) -> Suggestion:
    sg = await db.get(Suggestion, suggestion_id, with_for_update=True, populate_existing=True)
    if sg.status == "dismissed":
        return sg
    if sg.status not in ("pending", "offered"):
        raise conflict("suggestion_closed", f"This suggestion is {sg.status}.", {"status": sg.status})
    if expected_revision is not None and sg.revision != expected_revision:
        raise conflict("revision_conflict", "Kiro updated this suggestion. Review it again.",
                       {"current_revision": sg.revision})
    t = await now(db)
    sg.status, sg.closed_at, sg.updated_at = "dismissed", t, t
    await emit_suggestion(db, sg)
    await emit_offer(db, sg)  # a sent offer shows as withdrawn to the patient
    await audit(db, actor.id, "suggestion.dismiss", "suggestion", sg.id, entity_version=sg.revision)
    return sg


# ---------------------------------------------------------------- patient response


async def respond(actor: Actor, offer_id: uuid.UUID, response: str, key: str) -> tuple[Suggestion, bool]:
    """Patient accepts or declines a sent offer. Idempotent by `key`."""
    from .scheduling import GatewayTimeout, _record_result, gateway

    async with session_scope() as db:
        sg = (await db.execute(select(Suggestion).where(Suggestion.id == offer_id).with_for_update())).scalar_one_or_none()
        if sg is None or sg.offer_message_id is None or actor.user.patient_id != sg.patient_id:
            raise not_found("offer")
        if sg.response_key is not None and sg.response_key == f"{actor.id}:{key}":
            return sg, True
        if response == "accept":
            provider = require_scheduling()
        t = await now(db)
        if sg.status == "offered" and sg.starts_at is not None and sg.starts_at <= t + timedelta(minutes=30):
            sg.status, sg.closed_at, sg.updated_at = "expired", t, t
            await emit_suggestion(db, sg)
            await emit_offer(db, sg)
            expired = True
        else:
            expired = False
        if not expired and sg.status != "offered":
            raise conflict("offer_closed", "This offer is no longer open.", {"status": sg.status})
        if expired:
            pass
        else:
            conv = await authorized_conversation(db, actor, sg.conversation_id)
            patient = await calendar_patient(db, conv, sg.patient_id)
            language = text_language(patient.preferred_language)
            m = ChatMessage(conversation_id=sg.conversation_id, sender_user_id=actor.id, sender_role="patient",
                            origin="human", text=response_text(sg.tool, response, language),
                            language=language,
                            card={"type": "offer_response", "offer_id": str(sg.id), "response": response},
                            delivery_key=f"offer-response:{sg.id}:{sg.revision}")
            db.add(m)
            await db.flush()
            await db.refresh(m)
            await append_event(db, sg.conversation_id, "message.created",
                               {"message": (await message_out(db, m)).model_dump(mode="json")})
            sg.response_message_id, sg.response_key, sg.responded_at, sg.updated_at = m.id, f"{actor.id}:{key}", t, t
            if response == "decline":
                sg.status, sg.closed_at = "declined", t
                await emit_offer(db, sg)
                await emit_suggestion(db, sg)
                await audit(db, actor.id, "offer.decline", "suggestion", sg.id, entity_version=sg.revision)
                return sg, False
            approval = await db.get(Approval, sg.approval_id)
            if approval is None:
                raise conflict("offer_changed", "This offer can no longer be confirmed. Contact your care team.")
            p = approval.payload
            if (approval.kind != "suggestion" or approval.entity_id != sg.id or approval.entity_revision != sg.revision
                    or approval.payload_hash != canonical_hash(p) or p.get("patient_id") != str(patient.id)
                    or p.get("conversation_id") != str(conv.id) or p.get("tool") != sg.tool
                    or p.get("offer_hash") != sg.offer_hash or p.get("idempotency_key") != f"suggestion:{sg.id}:{sg.revision}"
                    or p.get("offer_text") != sg.offer_text or p.get("offer_text_en") != sg.offer_text_en
                    or p["arguments"].get("appointment_id") != (str(sg.appointment_id) if sg.appointment_id else None)
                    or p["arguments"].get("slot_id") != (str(sg.slot_id) if sg.slot_id else None)
                    or p["entity_versions"].get("slot") != sg.slot_version
                    or p["entity_versions"].get("appointment") != sg.appointment_version
                    or p["arguments"].get("patient_id") != str(patient.id) or p["arguments"].get("provider", "mock") != provider):
                raise conflict("offer_changed", "This offer can no longer be confirmed. Contact your care team.")
            aid = uuid.uuid4()
            a = ActionProposal(id=aid, conversation_id=sg.conversation_id, patient_id=sg.patient_id, tool=p["tool"],
                               arguments=p["arguments"], entity_versions=p["entity_versions"],
                               patient_confirmation_message_id=m.id, status="executing", approval_id=approval.id,
                               idempotency_key=p["idempotency_key"], created_by=approval.reviewer_id, version=2)
            db.add(a)
            await db.flush()
            sg.status, sg.action_id = "accepted", aid
            await append_event(db, a.conversation_id, "action.updated", {"action": action_out(a).model_dump(mode="json")},
                               audience="staff")
            await emit_offer(db, sg)
            await emit_suggestion(db, sg)
            await audit(db, actor.id, "offer.accept", "suggestion", sg.id, entity_version=sg.revision)
            if provider == "local":
                await execute_local(db, a)
                return await finish_after_action(sg.id, a.result, db), False
            key_, tool, args, versions = a.idempotency_key, a.tool, a.arguments, a.entity_versions
    if expired:
        raise conflict("offer_expired", "This time has passed. Your care team will suggest another.")
    try:
        result = await gateway.execute(key_, tool, args, versions)
    except GatewayTimeout:
        await _record_result(aid, None, "unknown")
        return await _mark_unknown(sg.id), False
    except Exception:
        log.exception("gateway error")
        await _record_result(aid, None, "unknown")
        return await _mark_unknown(sg.id), False
    await _record_result(aid, result, "succeeded" if result.get("ok") else "failed")
    return await finish_after_action(sg.id, result), False


async def _mark_unknown(sg_id: uuid.UUID) -> Suggestion:
    async with session_scope() as db:
        sg = (await db.execute(select(Suggestion).where(Suggestion.id == sg_id).with_for_update())).scalar_one()
        sg.failure_reason = "The scheduling system did not confirm in time; reconcile the action."
        sg.updated_at = await now(db)
        await emit_suggestion(db, sg)
        return sg


async def on_action_result(action_id: uuid.UUID) -> None:
    """Called after an `unknown` action is reconciled: complete the suggestion that started it."""
    async with session_scope() as db:
        sg = (await db.execute(select(Suggestion).where(Suggestion.action_id == action_id))).scalar_one_or_none()
        a = await db.get(ActionProposal, action_id)
        if sg is None or sg.status != "accepted" or a.status not in ("succeeded", "failed"):
            return
        result = a.result or {}
    await finish_after_action(sg.id, result)


async def finish_after_action(sg_id: uuid.UUID, result: dict, transaction: AsyncSession | None = None) -> Suggestion:
    from .reminders import emit_reminder, next_due, reminder_hash

    async with (nullcontext(transaction) if transaction is not None else session_scope()) as db:
        sg = (await db.execute(select(Suggestion).where(Suggestion.id == sg_id).with_for_update())).scalar_one()
        if sg.status != "accepted":
            return sg
        t = await now(db)
        if result.get("ok"):
            approval = await db.get(Approval, sg.approval_id)
            ids = []
            if result.get("code") in ("booked", "rescheduled"):
                for item in approval.payload.get("reminder_plan") or []:
                    r = ReminderSchedule(
                        id=uuid.uuid4(), conversation_id=sg.conversation_id, patient_id=sg.patient_id,
                        source_kind="appointment", source_id=uuid.UUID(result["appointment_id"]),
                        source_version=int(result["appointment_version"]), staff_text=item["staff_text"],
                        patient_text=item["patient_text"], patient_language=item["patient_language"],
                        timezone=item["timezone"], local_times=[item["local_time"]],
                        start_date=date.fromisoformat(item["local_date"]), end_date=date.fromisoformat(item["local_date"]),
                        channel="in_app", status="approved", status_reason="approved_with_offer",
                        approval_id=approval.id, created_by=approval.reviewer_id, revision=1, content_hash="")
                    r.content_hash = reminder_hash(r)
                    r.next_due_at = next_due(r, t)
                    if r.next_due_at is None:
                        continue  # that time already passed
                    db.add(r)
                    await db.flush()
                    await emit_reminder(db, r)
                    ids.append(str(r.id))
            if result.get("appointment_id") and sg.appointment_id is None:
                sg.appointment_id = uuid.UUID(result["appointment_id"])
            sg.status, sg.closed_at, sg.updated_at, sg.reminder_ids = "booked", t, t, ids
            sg.failure_reason = None
            await emit_offer(db, sg)
            await emit_suggestion(db, sg)
            await audit(db, None, "suggestion.booked", "suggestion", sg.id, entity_version=sg.revision)
            return sg
        sg.status, sg.closed_at, sg.updated_at = "failed", t, t
        sg.failure_reason = (result.get("description") or result.get("code") or "The booking did not go through.")[:300]
        await emit_offer(db, sg)
        await emit_suggestion(db, sg)
        await audit(db, None, "suggestion.failed", "suggestion", sg.id, outcome=result.get("code") or "failed")
        await db.flush()
        if sg.tool != "cancel":
            await _repropose(db, sg, t)
        return sg


async def _repropose(db: AsyncSession, failed: Suggestion, t: datetime) -> Suggestion | None:
    """Slot taken (or similar) at accept time: Kiro immediately proposes the next slot to staff as a new suggestion."""
    conv = await db.get(Conversation, failed.conversation_id)
    appt = None
    if failed.appointment_id:
        appt = await db.scalar(appointments_for(failed.patient_id).where(Appointment.id == failed.appointment_id))
        if appt is None or appt.status != "booked" or appt.starts_at <= t:
            return None
    if (await db.execute(select(Suggestion.id).where(Suggestion.conversation_id == conv.id,
                                                     Suggestion.status.in_(SUGGESTION_OPEN)))).first():
        return None
    pref = _pref(failed)
    slots, matched = await candidate_slots(db, conv.org_id, failed.timezone, pref, t,
                                           exclude={failed.slot_id} if failed.slot_id else set(),
                                           avoid_start=appt.starts_at if appt and failed.tool == "reschedule" else None)
    slot = slots[0] if slots else None
    sg = Suggestion(id=uuid.uuid4(), conversation_id=conv.id, patient_id=failed.patient_id, kind="appointment",
                    status="pending", revision=1, trigger_source=failed.trigger_source,
                    trigger_ref_id=failed.trigger_ref_id, trigger_quote=failed.trigger_quote,
                    requested_by=failed.requested_by, evidence=list(failed.evidence or []), timezone=failed.timezone,
                    supersedes_id=failed.id, created_at=t, updated_at=t, tool=failed.tool)
    why = (f"The offered time ({_when(failed.starts_at, failed.timezone, 'en')}) could not be booked: "
           f"{failed.failure_reason}")
    _apply_proposal(sg, failed.tool, appt, slot, matched, pref,
                    Intent(intent=failed.tool, rationale=why, generator=failed.generator), failed.timezone,
                    failed.fingerprint)
    db.add(sg)
    await emit_suggestion(db, sg)
    await audit(db, None, "suggestion.repropose", "suggestion", sg.id)
    return sg


async def open_counts(db: AsyncSession, conversation_id: uuid.UUID) -> int:
    from sqlalchemy import func

    if get_settings().effective_scheduling == "disabled":
        return 0
    return (await db.execute(select(func.count()).select_from(Suggestion).where(
        Suggestion.conversation_id == conversation_id, Suggestion.status == "pending"))).scalar_one()


_ = User
