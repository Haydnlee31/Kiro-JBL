"""Finite, approved reminder schedules built only from existing records (never model-generated instructions).

- Approval binds exact bilingual text + recurrence + source version (hash).
- Each due occurrence is unique (schedule_id, due_at) and has a unique outbox key -> at most one delivery.
- Source change (medication superseded / appointment changed) invalidates future occurrences until re-approved.
- Catch-up policy (demo delivery rule, not a clinical rule): deliver up to REMINDER_CATCHUP_MINUTES late labelled
  "delayed"; older occurrences become "missed" for staff visibility. Never sends a burst, never suggests doubling.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai.adapters import AIUnavailable, translate_checked
from ..auth import Actor
from ..config import get_settings
from ..core import append_event, audit, canonical_hash, conflict, invalid, now
from ..db import session_scope
from ..languages import text_language
from ..models import (
    Appointment,
    Approval,
    Conversation,
    OutboxItem,
    Patient,
    PatientRecordFact,
    ReminderOccurrence,
    ReminderSchedule,
)
from ..serial import reminder_out
from .practice import active_workspace
from .scheduling import fmt_local

MAX_DAYS = 92


def reminder_hash(r: ReminderSchedule) -> str:
    return canonical_hash({
        "schedule_id": str(r.id), "revision": r.revision, "patient_id": str(r.patient_id),
        "source": [r.source_kind, str(r.source_id), r.source_version], "staff_text": r.staff_text,
        "patient_text": r.patient_text, "patient_language": r.patient_language, "timezone": r.timezone,
        "local_times": sorted(r.local_times), "start": r.start_date.isoformat(), "end": r.end_date.isoformat(),
        "channel": r.channel,
    })


async def emit_reminder(db: AsyncSession, r: ReminderSchedule) -> None:
    # Patients only ever see schedules that were approved; never-approved drafts stay staff-only in every status.
    audience = "all" if r.approval_id is not None else "staff"
    await append_event(db, r.conversation_id, "reminder.updated",
                       {"reminder": (await reminder_out(db, r)).model_dump(mode="json")}, audience=audience)


def next_due(r: ReminderSchedule, after: datetime) -> datetime | None:
    tz = ZoneInfo(r.timezone)
    times = sorted(time.fromisoformat(t) for t in r.local_times)
    day = max(r.start_date, after.astimezone(tz).date())
    while day <= r.end_date:
        for t in times:
            local = datetime.combine(day, t, tzinfo=tz)
            if local > after:
                return local.astimezone(ZoneInfo("UTC"))
        day += timedelta(days=1)
    return None


async def source_is_current(db: AsyncSession, kind: str, source_id: uuid.UUID, version: int, lock: bool = False) -> bool:
    model = PatientRecordFact if kind == "medication_instruction" else Appointment
    q = select(model).where(model.id == source_id)
    if lock:
        q = q.with_for_update(read=True)
    row = (await db.execute(q)).scalar_one_or_none()
    if row is None or row.version != version:
        return False
    if kind == "medication_instruction":
        return row.status == "active"
    return row.status == "booked"


async def invalidate_for_source(db: AsyncSession, kind: str, source_id: uuid.UUID, reason: str) -> int:
    """Called with the source row already locked. Invalidates draft/approved schedules and cancels pending sends."""
    sk = "medication_instruction" if kind in ("record_fact", "medication_instruction") else "appointment"
    rows = (
        await db.execute(
            select(ReminderSchedule)
            .where(ReminderSchedule.source_kind == sk, ReminderSchedule.source_id == source_id,
                   ReminderSchedule.status.in_(("draft", "approved")))
            .with_for_update()
        )
    ).scalars().all()
    for r in rows:
        r.status, r.status_reason, r.next_due_at = "invalidated", reason, None
        for ob in (
            await db.execute(
                select(OutboxItem).where(OutboxItem.logical_key.like(f"reminder:{r.id}:%"), OutboxItem.status == "pending")
                .with_for_update()
            )
        ).scalars():
            ob.status, ob.result = "cancelled", {"reason": reason}
        await emit_reminder(db, r)
    return len(rows)


async def create_schedule(db: AsyncSession, actor: Actor, conv: Conversation, source_kind: str, source_id: uuid.UUID,
                          local_times: list[str], start: date, end: date) -> ReminderSchedule:
    patient = await db.get(Patient, conv.patient_id)
    language = text_language(patient.preferred_language)
    if end < start or (end - start).days > MAX_DAYS:
        raise invalid("invalid_range", f"Reminders must have a finite range of at most {MAX_DAYS} days.")
    flags: list[str] = []
    if source_kind == "medication_instruction":
        f = await db.get(PatientRecordFact, source_id)
        if (f is None or f.patient_id != conv.patient_id or f.fact_type != "medication_instruction"
                or f.status != "active" or f.provenance != "clinician_recorded"):
            raise invalid("invalid_source", "Choose an active, clinician-recorded medication instruction for this patient.")
        version = f.version
        staff_text = f"Medication reminder: {f.title}. {f.content}"
        if language == "en":
            patient_text = staff_text
        elif f.content_patient_language and language in ("zh", "yue"):
            patient_text = f"用药提醒：{f.content_patient_language}"
        else:
            try:
                patient_text = (await translate_checked(staff_text, "en", language)).text
                flags.append("machine_translated")
            except AIUnavailable:
                patient_text = ""
    else:
        a = await db.get(Appointment, source_id)
        if a is None or a.patient_id != conv.patient_id or a.status != "booked":
            raise invalid("invalid_source", "Choose a booked appointment for this patient.")
        version = a.version
        staff_text = f"Appointment reminder: {a.kind} on {fmt_local(a.starts_at.isoformat(), a.timezone, 'en')} at {a.location}."
        zh = f"预约提醒：您在 {fmt_local(a.starts_at.isoformat(), a.timezone, 'zh')} 有{a.kind}预约，地点：{a.location}。"
        patient_text = zh if language in ("zh", "yue") else staff_text
        if language == "ms":
            when = fmt_local(a.starts_at.isoformat(), a.timezone, "ms")
            patient_text = f"Peringatan janji temu: {a.kind}, {when} di {a.location}."
    for t in local_times:
        time.fromisoformat(t)
    r = ReminderSchedule(
        id=uuid.uuid4(), conversation_id=conv.id, patient_id=conv.patient_id, source_kind=source_kind,
        source_id=source_id, source_version=version, staff_text=staff_text, patient_text=patient_text,
        patient_language=language, timezone=patient.timezone, local_times=sorted(set(local_times)),
        start_date=start, end_date=end, status="draft", status_reason=",".join(flags) or None, created_by=actor.id,
        content_hash="", revision=1, channel="in_app",
    )
    r.content_hash = reminder_hash(r)
    db.add(r)
    await db.flush()
    await emit_reminder(db, r)
    await audit(db, actor.id, "reminder.create", "reminder", r.id, entity_version=r.revision)
    return r


async def edit_schedule(db: AsyncSession, actor: Actor, r: ReminderSchedule, req) -> ReminderSchedule:
    if r.status != "draft":
        raise conflict("reminder_not_editable", "Only draft schedules can be edited. Create a new schedule instead.")
    if r.revision != req.expected_revision:
        raise conflict("revision_conflict", "This schedule changed.", {"current_revision": r.revision})
    for field in ("staff_text", "patient_text", "local_times", "start_date", "end_date"):
        v = getattr(req, field)
        if v is not None:
            setattr(r, field, sorted(set(v)) if field == "local_times" else v)
    if r.end_date < r.start_date or (r.end_date - r.start_date).days > MAX_DAYS:
        raise invalid("invalid_range", "Reminders must have a finite range.")
    r.revision += 1
    r.content_hash = reminder_hash(r)
    await emit_reminder(db, r)
    return r


async def approve_schedule(db: AsyncSession, actor: Actor, schedule_id: uuid.UUID, expected_revision: int,
                           content_hash: str) -> ReminderSchedule:
    peek = await db.get(ReminderSchedule, schedule_id)
    current = await source_is_current(db, peek.source_kind, peek.source_id, peek.source_version, lock=True)
    r = (await db.execute(select(ReminderSchedule).where(ReminderSchedule.id == schedule_id).with_for_update())).scalar_one()
    if r.status != "draft":
        raise conflict("reminder_not_reviewable", f"Schedule is {r.status}.")
    if r.revision != expected_revision or content_hash != r.content_hash or reminder_hash(r) != content_hash:
        raise conflict("hash_mismatch", "The schedule changed after you reviewed it.")
    if not r.patient_text.strip():
        raise invalid("incomplete", "Patient-language reminder text is required.")
    if not current:
        r.status, r.status_reason = "invalidated", "source_changed"
        await emit_reminder(db, r)
        return r
    payload = {"schedule_id": str(r.id), "revision": r.revision, "content_hash": r.content_hash,
               "staff_text": r.staff_text, "patient_text": r.patient_text, "patient_language": r.patient_language,
               "local_times": r.local_times, "timezone": r.timezone, "start": r.start_date.isoformat(),
               "end": r.end_date.isoformat(), "source": [r.source_kind, str(r.source_id), r.source_version],
               "reviewer_name": actor.user.display_name}
    ap = Approval(kind="reminder", entity_id=r.id, entity_revision=r.revision, reviewer_id=actor.id,
                  reviewer_role=actor.role, payload=payload, payload_hash=r.content_hash)
    db.add(ap)
    await db.flush()
    r.approval_id = ap.id
    r.status = "approved"
    r.next_due_at = next_due(r, await now(db))
    if r.next_due_at is None:
        r.status = "completed"
    await emit_reminder(db, r)
    await audit(db, actor.id, "reminder.approve", "reminder", r.id, entity_version=r.revision)
    return r


async def stop_schedule(db: AsyncSession, r: ReminderSchedule, status: str, reason: str) -> ReminderSchedule:
    if r.status not in ("draft", "approved"):
        return r
    r.status, r.status_reason, r.next_due_at = status, reason, None
    for ob in (
        await db.execute(
            select(OutboxItem).where(OutboxItem.logical_key.like(f"reminder:{r.id}:%"), OutboxItem.status == "pending")
            .with_for_update()
        )
    ).scalars():
        ob.status, ob.result = "cancelled", {"reason": reason}
    await emit_reminder(db, r)
    return r


async def tick(limit: int = 50) -> int:
    """Process due occurrences. Safe to run concurrently in several workers and across restarts."""
    processed = 0
    catchup = timedelta(minutes=get_settings().reminder_catchup_minutes)
    async with session_scope() as db:
        t = await now(db)
        ids = list(await db.scalars(select(ReminderSchedule.id).where(
            ReminderSchedule.status == "approved", ReminderSchedule.next_due_at <= t,
            active_workspace(Patient, ReminderSchedule.patient_id),
        ).limit(limit)))
    for sid in ids:
        async with session_scope() as db:
            t = await now(db)
            peek = await db.get(ReminderSchedule, sid)
            if peek is None:
                continue
            current = await source_is_current(db, peek.source_kind, peek.source_id, peek.source_version, lock=True)
            r = await db.scalar(select(ReminderSchedule).where(
                ReminderSchedule.id == sid, ReminderSchedule.status == "approved",
                active_workspace(Patient, ReminderSchedule.patient_id),
            ).with_for_update(skip_locked=True))
            if r is None or r.next_due_at is None or r.next_due_at > t:
                continue
            if not current:
                r.status, r.status_reason, r.next_due_at = "invalidated", "source_changed", None
                await emit_reminder(db, r)
                continue
            patient = await db.get(Patient, r.patient_id)
            due = r.next_due_at
            missed = 0
            while due is not None and due <= t:
                late = t - due
                exists = (await db.execute(select(ReminderOccurrence.id).where(
                    ReminderOccurrence.schedule_id == r.id, ReminderOccurrence.due_at == due))).first()
                if exists:
                    pass  # already handled by another worker/restart: never duplicate
                elif patient.reminders_opt_out:
                    db.add(ReminderOccurrence(schedule_id=r.id, due_at=due, status="skipped"))
                elif late <= catchup:
                    occ = ReminderOccurrence(id=uuid.uuid4(), schedule_id=r.id, due_at=due, status="queued")
                    db.add(occ)
                    await db.flush()
                    approval = await db.get(Approval, r.approval_id)
                    delayed = late > timedelta(seconds=90)
                    db.add(OutboxItem(
                        logical_key=f"reminder:{r.id}:{due.isoformat()}", kind="reminder",
                        conversation_id=r.conversation_id,
                        payload={"schedule_id": str(r.id), "occurrence_id": str(occ.id), "revision": r.revision,
                                 "source_version": r.source_version, "due_at": due.isoformat(), "delayed": delayed,
                                 "staff_text": r.staff_text, "patient_text": r.patient_text,
                                 "patient_language": r.patient_language, "approval_id": str(r.approval_id),
                                 "reviewer_name": approval.payload.get("reviewer_name"),
                                 "reviewer_role": approval.reviewer_role},
                    ))
                else:
                    db.add(ReminderOccurrence(schedule_id=r.id, due_at=due, status="missed"))
                    missed += 1
                processed += 1
                due = next_due(r, due)
            r.next_due_at = due
            if due is None:
                r.status = "completed"
            await emit_reminder(db, r)
    return processed
