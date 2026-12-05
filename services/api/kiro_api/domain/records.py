"""Synthetic patient record facts with explicit versions. Superseding a fact invalidates dependents."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Actor
from ..core import audit, conflict
from ..models import PatientRecordFact
from .drafts import mark_dependents_stale
from .family import notify_shared_category
from .reminders import invalidate_for_source


async def supersede_fact(db: AsyncSession, actor: Actor, fact_id, expected_version: int, content: str,
                         content_patient_language: str | None, structured: dict | None, today: date) -> PatientRecordFact:
    # LOCK ORDER: source fact first, then dependents (drafts, schedules, outbox).
    old = (await db.execute(select(PatientRecordFact).where(PatientRecordFact.id == fact_id).with_for_update())).scalar_one()
    if old.status != "active":
        raise conflict("fact_superseded", "This record entry has already been superseded.")
    if old.version != expected_version:
        raise conflict("version_conflict", "This record changed.", {"current_version": old.version})
    old.status = "superseded"
    await db.flush()
    new = PatientRecordFact(
        patient_id=old.patient_id, fact_key=old.fact_key, fact_type=old.fact_type, title=old.title, content=content,
        content_patient_language=content_patient_language, structured=structured if structured is not None else old.structured,
        source=f"Updated by {actor.user.display_name} (synthetic demo)", provenance="clinician_recorded",
        version=old.version + 1, effective_date=today, status="active",
    )
    db.add(new)
    await db.flush()
    await mark_dependents_stale(db, "record_fact", old.id, "source_record_updated")
    await invalidate_for_source(db, "record_fact", old.id, "medication_instruction_changed")
    if new.fact_type == "medication_instruction":
        await notify_shared_category(db, new.patient_id, "instructions")
    await audit(db, actor.id, "record.supersede", "record_fact", old.id, entity_version=new.version)
    return new
