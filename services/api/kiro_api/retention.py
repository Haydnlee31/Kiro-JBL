"""Purge expired call and companion text, including durable replay copies.

Run: uv run python -m kiro_api.retention [--days N] [--dry-run]
The worker also runs this once per hour. Sent chat messages and approvals remain clinic audit records.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import String, and_, any_, bindparam, cast, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from .ai.routing import provider_key
from .config import get_settings
from .core import now
from .db import session_scope, validate_database
from .domain.practice import require_practice
from .models import (
    ActionProposal,
    Appointment,
    AppointmentSlot,
    Approval,
    AppState,
    AuditEvent,
    AuthSession,
    Call,
    CallbackRequest,
    ChatMessage,
    CheckIn,
    CompanionAlert,
    CompanionMemory,
    CompanionProfile,
    CompanionSession,
    CompanionTurn,
    Conversation,
    ConversationInsight,
    Draft,
    Event,
    FamilyAgent,
    FamilyInvitation,
    FamilyLink,
    FamilySessionShare,
    GatewayOperation,
    Nudge,
    Organization,
    OutboxItem,
    Patient,
    PatientRecordFact,
    PracticeWorkspace,
    Readback,
    ReminderOccurrence,
    ReminderSchedule,
    StaffAssignment,
    Suggestion,
    TranscriptSegment,
    Translation,
    User,
)


async def _purge_derivatives(db: AsyncSession, sources, *, from_call: bool) -> None:
    """Only invalidate notes when source rows or previously orphaned replay copies still exist."""
    rows = sources.subquery()
    affected = await db.stream(select(rows.c.conversation_id, func.array_agg(rows.c.source_id))
                               .group_by(rows.c.conversation_id).order_by(rows.c.conversation_id))
    async for conversation_id, keys in affected:
        expired = set(keys) - {None}
        await db.execute(update(ConversationInsight).where(
            ConversationInsight.conversation_id == conversation_id, ConversationInsight.status != "empty",
        ).values(summary="", key_points=[], follow_ups=[], concerns=[], source_counts={}, status="empty",
                 generator="", call_id=None, revision=ConversationInsight.revision + 1, updated_at=await now(db)))
        await db.execute(delete(Event).where(Event.conversation_id == conversation_id, Event.type == "insights.updated"))

        if from_call:
            drafts = await db.scalars(select(Draft).where(
                Draft.conversation_id == conversation_id, Draft.call_id.is_not(None),
            ).with_for_update())
            for draft in drafts:
                draft.evidence = [
                    {**ref, "quote": None} if ref.get("kind") == "segment" and ref.get("id") in expired else ref
                    for ref in draft.evidence
                ]
        suggestions = await db.scalars(select(Suggestion).where(
            Suggestion.conversation_id == conversation_id,
        ).with_for_update())
        changed = []
        for suggestion in suggestions:
            evidence = [ref for ref in suggestion.evidence if ref.get("id") not in expired]
            trigger_expired = str(suggestion.trigger_ref_id) in expired
            if trigger_expired or evidence != suggestion.evidence:
                if trigger_expired:
                    suggestion.trigger_quote = suggestion.trigger_ref_id = None
                suggestion.evidence = evidence
                changed.append(str(suggestion.id))
        for kind in (("suggestion", "draft") if from_call else ("suggestion",)):
            payload = Event.payload[kind]
            refs = func.jsonb_array_elements(payload["evidence"]).table_valued("value")
            contains_expired = select(1).select_from(refs).where(
                refs.c.value.op("->>")("id") == any_(bindparam("keys", list(expired), type_=ARRAY(String))),
            ).exists()
            await db.execute(delete(Event).where(
                Event.conversation_id == conversation_id, Event.type == f"{kind}.updated",
                or_(contains_expired, payload["id"].as_string().in_(changed) if kind == "suggestion" else False),
            ).execution_options(synchronize_session=False))


async def _purge_calls(db: AsyncSession, cutoff: datetime, dry_run: bool) -> int:
    calls = select(Call.id).where(Call.ended_at < cutoff)
    segments = select(TranscriptSegment.id).where(TranscriptSegment.call_id.in_(calls))
    count_query = segments if dry_run else segments.with_for_update()
    count = (await db.execute(select(func.count()).select_from(count_query.subquery()))).scalar_one()
    if dry_run:
        return count

    await db.execute(delete(Translation).where(
        Translation.source_kind == "segment", Translation.source_id.in_(segments),
    ))
    await db.execute(delete(Readback).where(Readback.segment_id.in_(segments)))
    call_keys = select(cast(Call.id, String)).where(Call.ended_at < cutoff)
    segment_event = and_(
        Event.type == "transcript.segment.updated",
        Event.payload["segment"]["call_id"].as_string().in_(call_keys),
    )
    readback_event = and_(
        Event.type == "readback.updated",
        Event.payload["readback"]["call_id"].as_string().in_(call_keys),
    )
    sources = select(TranscriptSegment.conversation_id, cast(TranscriptSegment.id, String).label("source_id")).where(
        TranscriptSegment.call_id.in_(calls),
    ).union(
        select(Event.conversation_id, Event.payload["segment"]["id"].as_string()).where(segment_event),
        select(Event.conversation_id, Event.payload["readback"]["segment_id"].as_string()).where(readback_event),
    )
    await _purge_derivatives(db, sources, from_call=True)
    segment_keys = select(sources.subquery().c.source_id)
    translation_event = and_(
        Event.type == "translation.updated", Event.payload["source_kind"].as_string() == "segment",
        Event.payload["source_id"].as_string().in_(segment_keys),
    )
    await db.execute(delete(Event).where(or_(segment_event, readback_event, translation_event))
                     .execution_options(synchronize_session=False))
    await db.execute(delete(TranscriptSegment).where(TranscriptSegment.call_id.in_(calls)))
    return count


async def _purge_companion(db: AsyncSession, cutoff: datetime, dry_run: bool) -> int:
    sessions = select(CompanionSession.id).where(CompanionSession.ended_at < cutoff)
    turns = select(CompanionTurn.id).where(CompanionTurn.session_id.in_(sessions))
    count_query = turns if dry_run else turns.with_for_update()
    count = (await db.execute(select(func.count()).select_from(count_query.subquery()))).scalar_one()
    if dry_run:
        return count

    await db.execute(delete(FamilySessionShare).where(FamilySessionShare.session_id.in_(sessions)))
    await db.execute(update(CompanionAlert).where(CompanionAlert.turn_id.in_(turns)).values(turn_id=None))
    session_keys = select(cast(CompanionSession.id, String)).where(CompanionSession.ended_at < cutoff)
    alert = Event.payload["alert"]
    await db.execute(update(Event).where(
        Event.type == "companion.alert.updated",
        alert["session_id"].as_string().in_(session_keys),
        or_(alert["quote"].as_string().is_not(None), alert["turn_id"].as_string().is_not(None)),
    ).values(payload=func.jsonb_set(
        func.jsonb_set(Event.payload, text("'{alert,quote}'"), text("'null'::jsonb")),
        text("'{alert,turn_id}'"), text("'null'::jsonb")),
    ).execution_options(synchronize_session=False))
    turn_event = and_(
        Event.type == "companion.turn", Event.payload["turn"]["session_id"].as_string().in_(session_keys),
    )
    sources = select(CompanionSession.conversation_id, cast(CompanionTurn.id, String).label("source_id")).join(
        CompanionSession, CompanionSession.id == CompanionTurn.session_id,
    ).where(CompanionSession.ended_at < cutoff).union(
        select(Event.conversation_id, Event.payload["turn"]["id"].as_string()).where(turn_event),
    )
    await _purge_derivatives(db, sources, from_call=False)
    await db.execute(delete(Event).where(turn_event).execution_options(synchronize_session=False))
    await db.execute(delete(CompanionTurn).where(CompanionTurn.session_id.in_(sessions)))
    return count


async def _purge_suggestion_quotes(db: AsyncSession, cutoff: datetime) -> None:
    expired = Suggestion.closed_at < cutoff
    await db.execute(update(Suggestion).where(expired, or_(
        Suggestion.trigger_quote.is_not(None), func.jsonb_array_length(Suggestion.evidence) > 0,
        cast(Suggestion.newer_request, String) != "null",
    )).values(trigger_quote=None, evidence=[], newer_request=None))
    await db.execute(delete(Event).where(
        Event.type == "suggestion.updated",
        Event.payload["suggestion"]["id"].as_string().in_(select(cast(Suggestion.id, String)).where(expired)),
    ).execution_options(synchronize_session=False))


async def _purge_expired_workspaces(db: AsyncSession, dry_run: bool) -> int:
    """Only the practice provisioner's exact synthetic tenant shape can opt out of immutability."""
    require_practice()
    await validate_database(db)
    visitor, nurse = aliased(User), aliased(User)
    other_patient = aliased(Patient)
    org_id = PracticeWorkspace.org_id
    org_key = func.replace(cast(org_id, String), "-", "")
    eligible = (
        select(org_id)
        .join(Organization, Organization.id == org_id)
        .join(visitor, visitor.id == PracticeWorkspace.patient_user_id)
        .join(nurse, nurse.id == PracticeWorkspace.staff_user_id)
        .join(Patient, Patient.id == visitor.patient_id)
        .where(
            PracticeWorkspace.expires_at <= datetime.now(UTC), Organization.name == "Practice Clinic",
            visitor.org_id == org_id, visitor.role == "patient", visitor.password_hash == "!",
            visitor.email == func.concat("patient-", org_key, "@practice.invalid"),
            nurse.org_id == org_id, nurse.role == "nurse", nurse.password_hash == "!",
            nurse.email == func.concat("nurse-", org_key, "@practice.invalid"),
            Patient.org_id == org_id, Patient.synthetic.is_(True),
            ~select(User.id).where(User.org_id == org_id, User.id != visitor.id, User.id != nurse.id).exists(),
            ~select(other_patient.id).where(other_patient.org_id == org_id, other_patient.id != Patient.id).exists(),
            ~select(Appointment.id).where(Appointment.patient_id == Patient.id, ~Appointment.synthetic).exists(),
            ~select(PatientRecordFact.id).where(
                PatientRecordFact.patient_id == Patient.id, ~PatientRecordFact.synthetic,
            ).exists(),
        )
    )
    ids = list(await db.scalars(eligible if dry_run else eligible.with_for_update(skip_locked=True)))
    if dry_run or not ids:
        return len(ids)

    organizations = any_(bindparam("expired_orgs", value=ids, type_=ARRAY(UUID)))
    users = select(User.id).where(User.org_id == organizations)
    patients = select(User.patient_id).where(User.org_id == organizations, User.role == "patient")
    conversations = select(Conversation.id).where(
        Conversation.org_id == organizations, Conversation.patient_id.in_(patients),
        Conversation.assigned_staff_id.in_(users),
    )
    sessions = select(CompanionSession.id).where(CompanionSession.conversation_id.in_(conversations))
    schedules = select(ReminderSchedule.id).where(ReminderSchedule.conversation_id.in_(conversations))
    links = select(FamilyLink.id).where(FamilyLink.patient_id.in_(patients))

    await db.execute(delete(AuditEvent).where(or_(
        AuditEvent.actor_id.in_(users),
        *(and_(AuditEvent.entity_type == kind, AuditEvent.entity_id.in_(
            select(model.id).where(model.conversation_id.in_(conversations)),
        )) for kind, model in (("action", ActionProposal), ("suggestion", Suggestion), ("draft", Draft))),
    )))
    await db.execute(delete(GatewayOperation).where(GatewayOperation.idempotency_key.in_(
        select(ActionProposal.idempotency_key).where(ActionProposal.conversation_id.in_(conversations)),
    )))
    await db.execute(delete(AppState).where(AppState.key.in_([provider_key(key) for key in ids])))
    await db.execute(delete(AuthSession).where(AuthSession.user_id.in_(users)))
    await db.execute(delete(ReminderOccurrence).where(ReminderOccurrence.schedule_id.in_(schedules)))
    await db.execute(delete(FamilySessionShare).where(FamilySessionShare.session_id.in_(sessions)))
    for model in (CheckIn, Nudge, CompanionMemory, CompanionProfile, FamilyInvitation, PatientRecordFact):
        await db.execute(delete(model).where(model.patient_id.in_(patients)))
    for model in (Event, OutboxItem, Readback, Translation, TranscriptSegment, CallbackRequest,
                  ConversationInsight, Suggestion, ReminderSchedule, ActionProposal, Draft, CompanionAlert):
        await db.execute(delete(model).where(model.conversation_id.in_(conversations)))
    await db.execute(delete(CompanionTurn).where(CompanionTurn.session_id.in_(sessions)))
    await db.execute(delete(CompanionSession).where(CompanionSession.conversation_id.in_(conversations)))
    await db.execute(delete(FamilyAgent).where(FamilyAgent.link_id.in_(links)))
    await db.execute(delete(FamilyLink).where(FamilyLink.patient_id.in_(patients)))

    await db.execute(text("SET LOCAL kiro.allow_reset = 'on'"))
    await db.execute(delete(ChatMessage).where(ChatMessage.conversation_id.in_(conversations)))
    await db.execute(delete(Approval).where(Approval.reviewer_id.in_(users)))
    await db.execute(text("SET LOCAL kiro.allow_reset = 'off'"))

    await db.execute(delete(Call).where(Call.conversation_id.in_(conversations)))
    await db.execute(delete(Conversation).where(Conversation.id.in_(conversations)))
    await db.execute(update(AppointmentSlot).where(AppointmentSlot.org_id == organizations).values(reserved_by=None))
    await db.execute(delete(Appointment).where(Appointment.patient_id.in_(patients)))
    await db.execute(delete(AppointmentSlot).where(AppointmentSlot.org_id == organizations))
    await db.execute(delete(StaffAssignment).where(
        StaffAssignment.patient_id.in_(patients), StaffAssignment.staff_user_id.in_(users),
    ))
    await db.execute(delete(PracticeWorkspace).where(org_id == organizations))
    await db.execute(delete(User).where(User.org_id == organizations))
    await db.execute(delete(Patient).where(Patient.org_id == organizations))
    await db.execute(delete(Organization).where(Organization.id == organizations))
    return len(ids)


async def purge(days: int | None = None, dry_run: bool = False) -> int:
    """Count expired workspaces in practice, or expired segments and turns in a clinic."""
    days = days if days is not None else get_settings().transcript_retention_days
    if days < 1:
        raise ValueError("Retention must be at least one day.")
    async with session_scope() as db:
        if get_settings().app_env == "practice":
            return await _purge_expired_workspaces(db, dry_run)
        cutoff = (await now(db)) - timedelta(days=days)
        segments = await _purge_calls(db, cutoff, dry_run)
        turns = await _purge_companion(db, cutoff, dry_run)
        if not dry_run:
            await db.execute(delete(AuthSession).where(AuthSession.expires_at <= datetime.now(UTC)))
            await _purge_suggestion_quotes(db, cutoff)
        return segments + turns


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if get_settings().app_env == "practice":
        get_settings().validate_runtime()
    unit = "workspaces" if get_settings().app_env == "practice" else "transcript segments and companion turns"
    print(f"{unit} {'to purge' if a.dry_run else 'purged'}: {asyncio.run(purge(a.days, a.dry_run))}")
