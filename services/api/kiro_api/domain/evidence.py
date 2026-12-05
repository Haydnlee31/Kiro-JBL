"""Evidence currency checks shared by approval, dispatch and reminders.

LOCK ORDER (deadlock avoidance, used everywhere): sources first (record facts, appointments, segments, actions,
sorted by id) -> then the dependent draft / reminder schedule -> then outbox rows.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ActionProposal, Appointment, ChatMessage, PatientRecordFact, TranscriptSegment

_MODELS = {
    "record_fact": PatientRecordFact,
    "appointment": Appointment,
    "segment": TranscriptSegment,
    "action": ActionProposal,
    "message": ChatMessage,
}


def _ver(kind: str, row) -> int:
    if kind == "segment":
        return row.revision
    if kind == "message":
        return 1
    return row.version


def _current(kind: str, row) -> bool:
    if kind == "record_fact":
        return row.status == "active"
    if kind == "appointment":
        return True  # cancelled appointments can still be cited as cancelled; version captures changes
    if kind == "segment":
        return row.state in ("final", "corrected", "gap")
    if kind == "action":
        return True
    return True


async def lock_and_check(
    db: AsyncSession, evidence: list[dict], patient_id: uuid.UUID, conversation_id: uuid.UUID, lock: bool = True
) -> list[dict]:
    """Lock evidence rows FOR SHARE (sorted) and return the refs that are stale/invalid."""
    stale: list[dict] = []
    for ref in sorted(evidence, key=lambda r: (r["kind"], str(r["id"]))):
        model = _MODELS.get(ref["kind"])
        if model is None:
            stale.append(ref)
            continue
        q = select(model).where(model.id == uuid.UUID(str(ref["id"])))
        if lock:
            q = q.with_for_update(read=True)
        row = (await db.execute(q)).scalar_one_or_none()
        if row is None or _ver(ref["kind"], row) != int(ref["version"]) or not _current(ref["kind"], row):
            stale.append(ref)
            continue
        owner = getattr(row, "patient_id", None)
        conv = getattr(row, "conversation_id", None)
        if (owner is not None and owner != patient_id) or (conv is not None and conv != conversation_id):
            stale.append(ref)  # cross-patient reference: never acceptable
    return stale
