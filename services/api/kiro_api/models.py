"""Canonical persistence schema for Kiro.

Conventions: UUID primary keys, timezone-aware UTC timestamps, explicit timezone fields where local time
matters, integer `version` columns for optimistic concurrency, and database constraints for invariants.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

J = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def uid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    type_annotation_map = {uuid.UUID: UUID(as_uuid=True), datetime: DateTime(timezone=True)}


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uid)


def created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


# ---------------------------------------------------------------- identity & access


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Singapore")


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(200))
    preferred_language: Mapped[str] = mapped_column(String(16))  # 'zh' | 'en' | 'yue' | 'nan'
    script: Mapped[str] = mapped_column(String(16), default="Hans")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Singapore")
    reminders_opt_out: Mapped[bool] = mapped_column(Boolean, default=False)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(16))  # patient | nurse | doctor | caregiver
    password_hash: Mapped[str] = mapped_column(String(300))
    patient_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patients.id"), unique=True)
    ui_language: Mapped[str] = mapped_column(String(16), default="en")
    last_seen_at: Mapped[datetime | None] = mapped_column()
    # Which interpreter voice speaks this person's words to the other side of a call ('female' | 'male' | None).
    voice_gender: Mapped[str | None] = mapped_column(String(8))
    # Optional Gemini Voice Replication ID (`voice_...`) cloned by this user with spoken consent for live translation.
    replicated_voice_id: Mapped[str | None] = mapped_column(String(200))
    __table_args__ = (
        CheckConstraint("role in ('patient','nurse','doctor','caregiver')", name="ck_user_role"),
        CheckConstraint("role = 'caregiver' or org_id is not null", name="ck_user_org"),
        CheckConstraint("voice_gender in ('female','male')", name="ck_user_voice_gender"),
        CheckConstraint("(role = 'patient') = (patient_id is not null)", name="ck_user_patient_link"),
    )


class FamilyInvitation(Base):
    __tablename__ = "family_invitations"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column()
    consumed_at: Mapped[datetime | None] = mapped_column()
    cancelled_at: Mapped[datetime | None] = mapped_column()


class FamilyLink(Base):
    __tablename__ = "family_links"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    caregiver_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(8), default="pending")
    grants: Mapped[dict] = mapped_column(J, default=dict)
    grant_epochs: Mapped[dict] = mapped_column(J, default=dict)
    grant_since: Mapped[dict] = mapped_column(J, default=dict)
    version: Mapped[int] = mapped_column(default=1)
    __table_args__ = (
        CheckConstraint("status in ('pending','active','revoked')", name="ck_family_link_status"),
        Index("uq_family_open_link", "patient_id", "caregiver_id", unique=True, postgresql_where=text("status != 'revoked'")),
        UniqueConstraint("id", "patient_id", "caregiver_id", name="uq_family_link_binding"),
        UniqueConstraint("id", "caregiver_id", name="uq_family_link_owner"),
    )


class FamilyAgent(Base):
    __tablename__ = "family_agents"
    id: Mapped[uuid.UUID] = pk()
    link_id: Mapped[uuid.UUID] = mapped_column()
    caregiver_id: Mapped[uuid.UUID] = mapped_column()
    name: Mapped[str] = mapped_column(String(80))
    enabled: Mapped[bool] = mapped_column(default=True)
    patient_voice_consent: Mapped[bool] = mapped_column(default=False)
    voice_status: Mapped[str] = mapped_column(String(12), default="none")
    provider_voice_id: Mapped[str | None] = mapped_column(String(300))
    enrollment_key: Mapped[str | None] = mapped_column(String(100))
    voice_consented_at: Mapped[datetime | None] = mapped_column()
    voice_previewed_at: Mapped[datetime | None] = mapped_column()
    voice_previously_enabled: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    voice_version: Mapped[int] = mapped_column(default=1)
    deleted_at: Mapped[datetime | None] = mapped_column()
    version: Mapped[int] = mapped_column(default=1)
    __table_args__ = (
        ForeignKeyConstraint(
            ["link_id", "caregiver_id"],
            ["family_links.id", "family_links.caregiver_id"],
            name="fk_family_agent_owner",
        ),
        UniqueConstraint("id", "link_id", "caregiver_id", name="uq_family_agent_binding"),
        Index("uq_family_current_agent", "link_id", unique=True, postgresql_where=text("deleted_at is null")),
        CheckConstraint("voice_status in ('none','enrolling','ready','paused','deleting','deleted')", name="ck_family_voice_status"),
    )


class FamilyVoiceDeletion(Base):
    __tablename__ = "family_voice_deletions"
    id: Mapped[uuid.UUID] = pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("family_agents.id"))
    provider_voice_id: Mapped[str | None] = mapped_column(String(300))
    enrollment_key: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[str] = mapped_column(String(8), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(default=_utcnow)
    __table_args__ = (CheckConstraint("status in ('pending','done')", name="ck_family_deletion_status"),)


class StaffAssignment(Base):
    """Staff may only access patients they are explicitly assigned to (no self-selected privileges)."""

    __tablename__ = "staff_assignments"
    id: Mapped[uuid.UUID] = pk()
    staff_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    __table_args__ = (UniqueConstraint("staff_user_id", "patient_id"),)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = pk()
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column()
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- conversations & events


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    assigned_staff_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    clinic_name: Mapped[str] = mapped_column(String(200))
    last_sequence: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = created()


class Event(Base):
    """Durable, per-conversation ordered event log used for WebSocket fan-out and replay."""

    __tablename__ = "events"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    sequence: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(64))
    audience: Mapped[str] = mapped_column(String(8))  # 'all' | 'staff'
    payload: Mapped[dict] = mapped_column(J)
    occurred_at: Mapped[datetime] = created()
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence"),
        CheckConstraint("audience in ('all','staff')", name="ck_event_audience"),
    )


class ChatMessage(Base):
    """A patient-visible, sent chat item. Immutable after insert (enforced by trigger)."""

    __tablename__ = "chat_messages"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    sender_role: Mapped[str] = mapped_column(String(16))  # patient | nurse | doctor | system
    # human | approved_reply | approved_summary | action_result | reminder | call_event
    origin: Mapped[str] = mapped_column(String(24))
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16))
    # For approved AI content: the reviewed counterpart (e.g. English source of a Mandarin reply)
    approved_counterpart_text: Mapped[str | None] = mapped_column(Text)
    approved_counterpart_language: Mapped[str | None] = mapped_column(String(16))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    reviewer_name: Mapped[str | None] = mapped_column(String(200))
    reviewer_role: Mapped[str | None] = mapped_column(String(16))
    card: Mapped[dict | None] = mapped_column(J)  # structured appointment/summary/reminder card
    delivery_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id"))
    created_at: Mapped[datetime] = created()


class Translation(Base):
    """Machine translation of a transcript segment revision or a human chat message (labelled provisional)."""

    __tablename__ = "translations"
    id: Mapped[uuid.UUID] = pk()
    source_kind: Mapped[str] = mapped_column(String(16))  # segment | message
    source_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_revision: Mapped[int] = mapped_column(Integer)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    source_language: Mapped[str] = mapped_column(String(16))
    target_language: Mapped[str] = mapped_column(String(16))
    text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))  # ready | failed | unavailable
    provider: Mapped[str] = mapped_column(String(64))
    glossary_version: Mapped[str | None] = mapped_column(String(32))
    uncertain_spans: Mapped[list] = mapped_column(J, default=list)
    critical_entities: Mapped[list] = mapped_column(J, default=list)
    clarification_needed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("source_kind", "source_id", "target_language"),)


# ---------------------------------------------------------------- calls & transcripts

CALL_STATES = ("ringing", "accepted", "active", "reconnecting", "ended", "declined", "missed", "cancelled", "failed")
CALL_TERMINAL = ("ended", "declined", "missed", "cancelled", "failed")


class Call(Base):
    __tablename__ = "calls"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    caller_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    callee_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    room_name: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="ringing")
    end_reason: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, default=1)
    patient_language: Mapped[str] = mapped_column(String(16))
    staff_language: Mapped[str] = mapped_column(String(16), default="en")
    patient_consent: Mapped[bool | None] = mapped_column(Boolean)
    staff_consent: Mapped[bool | None] = mapped_column(Boolean)
    caller_in_room: Mapped[bool] = mapped_column(Boolean, default=False)
    callee_in_room: Mapped[bool] = mapped_column(Boolean, default=False)
    assist_status: Mapped[str] = mapped_column(String(24), default="off")  # off|starting|live|mock|degraded|unavailable
    next_utterance_seq: Mapped[int] = mapped_column(Integer, default=1)
    # Amendment B: participants (user-id strings) who asked to HEAR Kiro's interpreter voice in their own ear.
    interpreter_listeners: Mapped[list] = mapped_column(J, default=list, server_default=text("'[]'"))
    created_at: Mapped[datetime] = created()
    accepted_at: Mapped[datetime | None] = mapped_column()
    active_at: Mapped[datetime | None] = mapped_column()
    ended_at: Mapped[datetime | None] = mapped_column()
    state_changed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    __table_args__ = (
        CheckConstraint(f"status in {CALL_STATES}", name="ck_call_status"),
        # At most one non-terminal call per conversation.
        Index(
            "uq_call_open_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status in ('ringing','accepted','active','reconnecting')"),
        ),
    )


class TranscriptSegment(Base):
    """One utterance by one authenticated speaker. Revisions are monotonic; the original machine text is kept."""

    __tablename__ = "transcript_segments"
    id: Mapped[uuid.UUID] = pk()
    call_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calls.id"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    speaker_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    speaker_role: Mapped[str] = mapped_column(String(16))  # patient | nurse | doctor | system (gap marker)
    track_sid: Mapped[str | None] = mapped_column(String(64))
    utterance_seq: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(16))  # partial | final | corrected | gap | failed
    text: Mapped[str] = mapped_column(Text, default="")  # current displayed text
    machine_text: Mapped[str | None] = mapped_column(Text)  # original machine final, preserved after correction
    language: Mapped[str] = mapped_column(String(16))
    timing_kind: Mapped[str] = mapped_column(String(24), default="app_arrival")
    started_at: Mapped[datetime] = mapped_column()
    ended_at: Mapped[datetime | None] = mapped_column()
    provider: Mapped[str] = mapped_column(String(64))
    provider_item_id: Mapped[str | None] = mapped_column(String(100))
    provider_confidence: Mapped[float | None] = mapped_column(Float)  # stays null unless provider supplies it
    uncertainty_reasons: Mapped[list] = mapped_column(J, default=list)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    corrected_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    correction_reason: Mapped[str | None] = mapped_column(Text)
    # When the final caption was rendered on the OTHER participant's visible screen (display receipt, not proof of
    # reading).
    shown_to_listener_at: Mapped[datetime | None] = mapped_column()
    __table_args__ = (UniqueConstraint("call_id", "utterance_seq"),)


# ---------------------------------------------------------------- records, drafts, approvals


class PatientRecordFact(Base):
    __tablename__ = "patient_record_facts"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    fact_key: Mapped[str] = mapped_column(String(64))  # stable logical id across versions
    fact_type: Mapped[str] = mapped_column(String(32))  # medication_instruction | allergy | condition | note
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    content_patient_language: Mapped[str | None] = mapped_column(Text)  # clinician-approved rendering
    structured: Mapped[dict] = mapped_column(J, default=dict)  # e.g. {"times": ["08:00","20:00"]}
    source: Mapped[str] = mapped_column(String(200))
    provenance: Mapped[str] = mapped_column(String(24))  # clinician_recorded | patient_reported
    version: Mapped[int] = mapped_column(Integer, default=1)
    effective_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | superseded
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (
        Index("uq_fact_active_key", "patient_id", "fact_key", unique=True, postgresql_where=text("status = 'active'")),
    )


DRAFT_STATES = ("generating", "needs_review", "approved", "queued", "sent", "rejected", "stale", "failed")


class Draft(Base):
    """Staff-only AI draft (reply or summary). Never sent over patient channels until approved."""

    __tablename__ = "drafts"
    id: Mapped[uuid.UUID] = pk()
    kind: Mapped[str] = mapped_column(String(16))  # reply | summary
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"))
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id"))
    question_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id"))
    status: Mapped[str] = mapped_column(String(16), default="generating")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    staff_language: Mapped[str] = mapped_column(String(16), default="en")
    patient_language: Mapped[str] = mapped_column(String(16))
    staff_text: Mapped[str] = mapped_column(Text, default="")
    patient_text: Mapped[str] = mapped_column(Text, default="")
    back_translation: Mapped[str | None] = mapped_column(Text)
    consistency: Mapped[str] = mapped_column(String(24), default="unchecked")  # unchecked|generated_pair|back_translated|manual
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    evidence: Mapped[list] = mapped_column(J, default=list)  # [{kind,id,version,label,quote}]
    missing_information: Mapped[list] = mapped_column(J, default=list)
    review_flags: Mapped[list] = mapped_column(J, default=list)
    structured: Mapped[dict] = mapped_column(J, default=dict)  # summary sections / proposed action
    generator: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    failure_reason: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow, onupdate=_utcnow)
    __table_args__ = (CheckConstraint(f"status in {DRAFT_STATES}", name="ck_draft_status"),)


class Approval(Base):
    """Immutable audit record: a reviewer approved an exact payload (by hash)."""

    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = pk()
    kind: Mapped[str] = mapped_column(String(16))  # draft | action | reminder
    entity_id: Mapped[uuid.UUID] = mapped_column(index=True)
    entity_revision: Mapped[int] = mapped_column(Integer)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    reviewer_role: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(J)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("kind", "entity_id", "entity_revision"),)


# ---------------------------------------------------------------- scheduling (mock healthcare gateway data)


class AppointmentSlot(Base):
    __tablename__ = "appointment_slots"
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    starts_at: Mapped[datetime] = mapped_column()
    ends_at: Mapped[datetime] = mapped_column()
    clinician: Mapped[str] = mapped_column(String(200))
    location: Mapped[str] = mapped_column(String(200))
    reserved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointments.id", use_alter=True))
    version: Mapped[int] = mapped_column(Integer, default=1)


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    slot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointment_slots.id"))
    kind: Mapped[str] = mapped_column(String(100))
    starts_at: Mapped[datetime] = mapped_column()
    ends_at: Mapped[datetime] = mapped_column()
    timezone: Mapped[str] = mapped_column(String(64))
    clinician: Mapped[str] = mapped_column(String(200))
    location: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="booked")  # booked | cancelled
    version: Mapped[int] = mapped_column(Integer, default=1)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True)


class GatewayOperation(Base):
    """Mock healthcare gateway's own idempotency ledger (enables reconciliation after timeouts)."""

    __tablename__ = "gateway_operations"
    idempotency_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    operation: Mapped[str] = mapped_column(String(32))
    result: Mapped[dict] = mapped_column(J)
    created_at: Mapped[datetime] = created()


class ActionProposal(Base):
    __tablename__ = "action_proposals"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"))
    tool: Mapped[str] = mapped_column(String(32))  # book | reschedule | cancel
    arguments: Mapped[dict] = mapped_column(J)
    entity_versions: Mapped[dict] = mapped_column(J)
    patient_confirmation_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id"))
    staff_attestation: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    result: Mapped[dict | None] = mapped_column(J)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(
            "status in ('proposed','approved','executing','succeeded','failed','unknown','rejected')",
            name="ck_action_status",
        ),
    )


# ---------------------------------------------------------------- reminders & delivery


class ReminderSchedule(Base):
    __tablename__ = "reminder_schedules"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"))
    source_kind: Mapped[str] = mapped_column(String(32))  # medication_instruction | appointment
    source_id: Mapped[uuid.UUID] = mapped_column()
    source_version: Mapped[int] = mapped_column(Integer)
    staff_text: Mapped[str] = mapped_column(Text)
    patient_text: Mapped[str] = mapped_column(Text)
    patient_language: Mapped[str] = mapped_column(String(16))
    timezone: Mapped[str] = mapped_column(String(64))
    local_times: Mapped[list] = mapped_column(J)  # ["08:00","20:00"]
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String(16), default="in_app")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    status_reason: Mapped[str | None] = mapped_column(String(200))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    next_due_at: Mapped[datetime | None] = mapped_column(index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(
            "status in ('draft','approved','cancelled','invalidated','stopped','completed')", name="ck_reminder_status"
        ),
        CheckConstraint("end_date >= start_date", name="ck_reminder_finite"),
    )


class ReminderOccurrence(Base):
    __tablename__ = "reminder_occurrences"
    id: Mapped[uuid.UUID] = pk()
    schedule_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reminder_schedules.id"), index=True)
    due_at: Mapped[datetime] = mapped_column()
    status: Mapped[str] = mapped_column(String(16))  # queued | delivered | delayed | missed | skipped
    message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id"))
    processed_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("schedule_id", "due_at"),)


class OutboxItem(Base):
    __tablename__ = "outbox"
    id: Mapped[uuid.UUID] = pk()
    logical_key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(24))  # draft | reminder
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    payload: Mapped[dict] = mapped_column(J)  # immutable approved payload
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|sent|failed|cancelled|blocked
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(server_default=func.now())
    result: Mapped[dict | None] = mapped_column(J)
    created_at: Mapped[datetime] = created()


class CallbackRequest(Base):
    __tablename__ = "callback_requests"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id"))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | done
    created_at: Mapped[datetime] = created()


class AuditEvent(Base):
    """Generic audit trail. Never stores transcript or medical text."""

    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = pk()
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[uuid.UUID | None] = mapped_column()
    entity_version: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(32))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = created()


class AppState(Base):
    """Small key/value store: demo clock offset, provider status."""

    __tablename__ = "app_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(J)


# ---------------------------------------------------------------- call robustness (read-back handshake)


class Readback(Base):
    """Closed-loop confirmation of a critical caption (numbers, dates, times, medicines, negation).

    The LISTENER confirms they understood the machine-translated caption ("confirmed") or asks for it again
    ("unclear"). Bound to the exact segment revision: a corrected caption needs a fresh read-back.
    """

    __tablename__ = "readbacks"
    id: Mapped[uuid.UUID] = pk()
    call_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calls.id"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    segment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transcript_segments.id"), index=True)
    segment_revision: Mapped[int] = mapped_column(Integer)
    speaker_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    listener_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    items: Mapped[list] = mapped_column(J, default=list)  # critical items as shown to the listener
    shown_text: Mapped[str] = mapped_column(Text)  # what the listener read (translation, or original if same language)
    shown_language: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | confirmed | unclear | superseded
    responded_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        UniqueConstraint("segment_id", "segment_revision"),
        CheckConstraint("status in ('pending','confirmed','unclear','superseded')", name="ck_readback_status"),
    )


# ---------------------------------------------------------------- Kiro Companion (AI companion, separate channel)


class CompanionProfile(Base):
    """Patient opt-in for the AI companion. Off until the patient turns it on and acknowledges what it is."""

    __tablename__ = "companion_profiles"
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    checkin_time: Mapped[str] = mapped_column(String(5), default="09:30")  # local HH:MM for the daily nudge
    nudges_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    memory_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    consented_at: Mapped[datetime | None] = mapped_column()
    version: Mapped[int] = mapped_column(Integer, default=1)


class CompanionSession(Base):
    __tablename__ = "companion_sessions"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    family_link_id: Mapped[uuid.UUID | None] = mapped_column()
    family_agent_id: Mapped[uuid.UUID | None] = mapped_column()
    caregiver_id: Mapped[uuid.UUID | None] = mapped_column()
    family_grants: Mapped[dict] = mapped_column(J, default=dict, server_default=text("'{}'"))
    family_voice_version: Mapped[int | None] = mapped_column()
    mode: Mapped[str] = mapped_column(String(8))  # voice | text
    status: Mapped[str] = mapped_column(String(8), default="active")  # active | ended
    room_name: Mapped[str] = mapped_column(String(100), unique=True)
    language: Mapped[str] = mapped_column(String(16))
    voice_status: Mapped[str] = mapped_column(String(16), default="off")  # off|starting|live|mock|degraded|unavailable
    activity: Mapped[str] = mapped_column(String(16), default="idle")  # idle|listening|thinking|speaking
    next_seq: Mapped[int] = mapped_column(Integer, default=1)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    suggest_nurse: Mapped[bool] = mapped_column(Boolean, default=False)
    end_reason: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(default=_utcnow)
    last_activity_at: Mapped[datetime] = mapped_column(default=_utcnow)
    ended_at: Mapped[datetime | None] = mapped_column()
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        ForeignKeyConstraint(
            ["family_link_id", "patient_id", "caregiver_id"],
            ["family_links.id", "family_links.patient_id", "family_links.caregiver_id"],
            name="fk_family_session_link",
        ),
        ForeignKeyConstraint(
            ["family_agent_id", "family_link_id", "caregiver_id"],
            ["family_agents.id", "family_agents.link_id", "family_agents.caregiver_id"],
            name="fk_family_session_agent",
        ),
        CheckConstraint(
            "(family_link_id is null and family_agent_id is null and caregiver_id is null "
            "and family_voice_version is null) or "
            "(family_link_id is not null and family_agent_id is not null and caregiver_id is not null)",
            name="ck_family_session_binding",
        ),
        CheckConstraint("mode in ('voice','text')", name="ck_companion_mode"),
        CheckConstraint("status in ('active','ended')", name="ck_companion_status"),
        Index("uq_companion_active_per_patient", "patient_id", unique=True, postgresql_where=text("status = 'active'")),
    )


class FamilySessionShare(Base):
    __tablename__ = "family_session_shares"
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companion_sessions.id"), primary_key=True)
    recap_text: Mapped[str | None] = mapped_column(Text)
    recap_shared_at: Mapped[datetime | None] = mapped_column()
    transcript_shared_at: Mapped[datetime | None] = mapped_column()


class CompanionTurn(Base):
    __tablename__ = "companion_turns"
    id: Mapped[uuid.UUID] = pk()
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companion_sessions.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(8))  # patient | kiro
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(8))  # voice | text | system
    # chat | opener | safety (fixed app-authored text) | guarded (model text replaced by app text) | closing
    kind: Mapped[str] = mapped_column(String(12), default="chat")
    generator: Mapped[str | None] = mapped_column(String(64))
    risk_level: Mapped[str] = mapped_column(String(8), default="none")  # none | review | urgent
    risk_category: Mapped[str | None] = mapped_column(String(32))
    suggest_nurse: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)
    __table_args__ = (UniqueConstraint("session_id", "seq"),)


class CheckIn(Base):
    """One daily wellbeing check-in. Values are patient-REPORTED (machine-extracted from conversation until the
    patient confirms them on screen). Not a clinical assessment."""

    __tablename__ = "checkins"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    local_date: Mapped[date] = mapped_column(Date)
    mood: Mapped[int | None] = mapped_column(Integer)  # 1 (very low) .. 5 (very good)
    sleep: Mapped[str | None] = mapped_column(String(8))  # good | ok | poor
    appetite: Mapped[str | None] = mapped_column(String(8))  # normal | reduced | poor
    pain: Mapped[str | None] = mapped_column(String(8))  # none | mild | severe
    medication: Mapped[str | None] = mapped_column(String(12))  # taken | not_taken | unsure
    highlights: Mapped[list] = mapped_column(J, default=list)  # short staff-language notes (machine, labelled)
    status: Mapped[str] = mapped_column(String(12), default="in_progress")  # in_progress | confirmed
    source_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companion_sessions.id"))
    confirmed_values: Mapped[dict | None] = mapped_column(J)
    confirmed_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow, onupdate=_utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("patient_id", "local_date"),
        CheckConstraint("mood is null or (mood between 1 and 5)", name="ck_checkin_mood"),
    )


class CompanionAlert(Base):
    """Staff-only escalation raised by deterministic safety rules, the companion model, or trend rules."""

    __tablename__ = "companion_alerts"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companion_sessions.id"))
    turn_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companion_turns.id"))
    kind: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(8))  # urgent | review
    source: Mapped[str] = mapped_column(String(12))  # rule | model | trend | patient
    detail: Mapped[str] = mapped_column(Text)  # staff-facing, English
    status: Mapped[str] = mapped_column(String(14), default="open")  # open | acknowledged | resolved
    dedup_key: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column()
    resolved_at: Mapped[datetime | None] = mapped_column()
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        CheckConstraint("severity in ('urgent','review')", name="ck_alert_severity"),
        CheckConstraint("status in ('open','acknowledged','resolved')", name="ck_alert_status"),
    )


class Nudge(Base):
    """In-app invitation to chat with Kiro. App-authored text; the companion never calls or messages first."""

    __tablename__ = "nudges"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # daily_checkin
    local_date: Mapped[date] = mapped_column(Date)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)
    opened_at: Mapped[datetime | None] = mapped_column()
    dismissed_at: Mapped[datetime | None] = mapped_column()
    __table_args__ = (UniqueConstraint("patient_id", "kind", "local_date"),)


class CompanionMemory(Base):
    """Personal details the patient chose to let Kiro remember (opt-in). Patient can list and delete them."""

    __tablename__ = "companion_memories"
    id: Mapped[uuid.UUID] = pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    source_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companion_sessions.id"))
    created_at: Mapped[datetime] = mapped_column(default=_utcnow)


# ---------------------------------------------------------------- Amendment B: insights + proactive suggestions


class ConversationInsight(Base):
    """Staff-only rolling working notes Kiro keeps per conversation. Never sent to the patient; no approval needed."""

    __tablename__ = "conversation_insights"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), unique=True)
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id"))  # most recent call included
    summary: Mapped[str] = mapped_column(Text, default="")
    key_points: Mapped[list] = mapped_column(J, default=list)
    follow_ups: Mapped[list] = mapped_column(J, default=list)
    concerns: Mapped[list] = mapped_column(J, default=list)
    source_counts: Mapped[dict] = mapped_column(J, default=dict)  # {"messages": n, "segments": n, "companion_turns": n}
    status: Mapped[str] = mapped_column(String(12), default="ready")  # ready | failed
    generator: Mapped[str] = mapped_column(String(64), default="")
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow)


SUGGESTION_STATES = ("pending", "offered", "accepted", "booked", "declined", "failed", "dismissed", "expired")
SUGGESTION_OPEN = ("pending", "offered", "accepted")


class Suggestion(Base):
    """Proactive, staff-only appointment suggestion. One staff tap ("send") is the approval and turns it into a
    patient-visible offer; the patient's Accept is the patient confirmation; only then does the gateway execute."""

    __tablename__ = "suggestions"
    id: Mapped[uuid.UUID] = pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"))
    kind: Mapped[str] = mapped_column(String(16), default="appointment")
    status: Mapped[str] = mapped_column(String(12), default="pending")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    tool: Mapped[str] = mapped_column(String(16))  # book | reschedule | cancel
    appointment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointments.id"))
    appointment_version: Mapped[int | None] = mapped_column(Integer)
    slot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("appointment_slots.id"))
    slot_version: Mapped[int | None] = mapped_column(Integer)
    starts_at: Mapped[datetime | None] = mapped_column()
    ends_at: Mapped[datetime | None] = mapped_column()
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Singapore")
    clinician: Mapped[str | None] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    previous_starts_at: Mapped[datetime | None] = mapped_column()
    preference: Mapped[dict] = mapped_column(J, default=dict)  # extracted preferred window
    matches_preference: Mapped[bool] = mapped_column(Boolean, default=True)
    rationale: Mapped[str] = mapped_column(Text, default="")  # staff-facing English
    trigger_quote: Mapped[str | None] = mapped_column(Text)
    trigger_source: Mapped[str] = mapped_column(String(16))  # chat | call | companion | family_companion | staff
    trigger_ref_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[str] = mapped_column(String(16))  # patient | staff
    evidence: Mapped[list] = mapped_column(J, default=list)
    fingerprint: Mapped[str] = mapped_column(String(200), default="")
    generator: Mapped[str] = mapped_column(String(64), default="")
    newer_request: Mapped[dict | None] = mapped_column(J)  # evidence that arrived after the offer was sent
    offer_text: Mapped[str | None] = mapped_column(Text)
    offer_text_en: Mapped[str | None] = mapped_column(Text)
    offer_hash: Mapped[str | None] = mapped_column(String(64))
    offer_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id"))
    reminder_plan: Mapped[list] = mapped_column(J, default=list)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approvals.id"))
    action_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("action_proposals.id"))
    response_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chat_messages.id"))
    response_key: Mapped[str | None] = mapped_column(String(120))
    reminder_ids: Mapped[list] = mapped_column(J, default=list)
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suggestions.id"))
    sent_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime | None] = mapped_column()
    responded_at: Mapped[datetime | None] = mapped_column()
    closed_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(default=_utcnow)
    __table_args__ = (
        CheckConstraint(f"status in {SUGGESTION_STATES}", name="ck_suggestion_status"),
        CheckConstraint("tool in ('book','reschedule','cancel')", name="ck_suggestion_tool"),
        Index("uq_suggestion_open_per_conversation", "conversation_id", "kind", unique=True,
              postgresql_where=text("status in ('pending','offered','accepted')")),
    )
