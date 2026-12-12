"""Per-visitor sandboxes. These accounts have no password login or access to a real clinic."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..config import get_settings
from ..core import AppError, conflict, not_found, sha256
from ..models import (
    Appointment,
    AppointmentSlot,
    Call,
    ChatMessage,
    Conversation,
    Organization,
    Patient,
    PracticeWorkspace,
    StaffAssignment,
    User,
)
from .calls import OPEN_STATES

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
WELCOME = {
    "en": "Hi Alex! Your next appointment is on the calendar. Would you like a different time?",
    "zh": "小安，您好！下次预约已在日历中。您想更改时间吗？",
    "ms": "Hai Alex! Janji temu anda sudah ada dalam kalendar. Mahu tukar masa?",
}


def require_practice() -> None:
    if get_settings().app_env != "practice":
        raise not_found()


def active_workspace(owner: type[Patient | Conversation], owner_id):
    """In practice, only schedule work for an unexpired, explicitly registered organization."""
    if get_settings().app_env != "practice":
        return true()
    return owner_id.in_(
        select(owner.id).join(PracticeWorkspace, PracticeWorkspace.org_id == owner.org_id)
        .where(PracticeWorkspace.expires_at > datetime.now(UTC))
    )


async def create(db: AsyncSession, req: S.PracticeStart) -> tuple[PracticeWorkspace, User]:
    require_practice()
    settings = get_settings()
    await db.execute(select(func.pg_advisory_xact_lock(723884024)))
    moment = datetime.now(UTC)
    active = await db.scalar(select(func.count()).select_from(PracticeWorkspace).where(
        PracticeWorkspace.expires_at > moment
    ))
    if active >= settings.practice_max_active:
        raise AppError(503, "practice_busy", "All practice clinics are in use. Please try again later.")
    clinic = Organization(name="Practice Clinic", timezone=settings.app_timezone)
    db.add(clinic)
    await db.flush()
    patient = Patient(
        org_id=clinic.id, display_name="小安" if req.language == "zh" else "Alex Tan",
        preferred_language=req.language, script="Hans" if req.language == "zh" else "Latn",
        timezone=clinic.timezone, synthetic=True,
    )
    db.add(patient)
    await db.flush()
    visitor = User(
        org_id=clinic.id, role="patient", patient_id=patient.id, display_name=patient.display_name,
        ui_language=req.language, email=f"patient-{clinic.id.hex}@practice.invalid", password_hash="!",
    )
    nurse = User(
        org_id=clinic.id, role="nurse", display_name="Nurse Maya", ui_language="en",
        email=f"nurse-{clinic.id.hex}@practice.invalid", password_hash="!",
    )
    db.add_all([visitor, nurse])
    await db.flush()
    workspace = PracticeWorkspace(
        org_id=clinic.id, patient_user_id=visitor.id, staff_user_id=nurse.id,
        expires_at=moment + timedelta(minutes=settings.practice_ttl_minutes),
    )
    conversation = Conversation(
        org_id=clinic.id, patient_id=patient.id, assigned_staff_id=nurse.id, clinic_name=clinic.name,
    )
    db.add_all([workspace, conversation, StaffAssignment(staff_user_id=nurse.id, patient_id=patient.id)])
    timezone = ZoneInfo(clinic.timezone)
    today = moment.astimezone(timezone).date()
    slots = []
    for days, hour in ((3, 10), (4, 15), (5, 9), (7, 14), (8, 11)):
        starts = datetime.combine(today + timedelta(days=days), time(hour), tzinfo=timezone)
        slots.append(AppointmentSlot(
            org_id=clinic.id, starts_at=starts, ends_at=starts + timedelta(minutes=30),
            clinician="Dr Lee", location="Practice Clinic • Room 2",
        ))
    db.add_all(slots)
    await db.flush()
    first = slots[0]
    appointment = Appointment(
        patient_id=patient.id, slot_id=first.id, kind="Follow-up visit", starts_at=first.starts_at,
        ends_at=first.ends_at, timezone=clinic.timezone, clinician=first.clinician, location=first.location,
    )
    db.add_all([appointment, ChatMessage(
        conversation_id=conversation.id, sender_user_id=nurse.id, sender_role="nurse", origin="human",
        text=WELCOME[req.language], language=req.language,
    )])
    await db.flush()
    first.reserved_by = appointment.id
    return workspace, visitor if req.role == "patient" else nurse


async def current(db: AsyncSession, user: User) -> PracticeWorkspace:
    require_practice()
    workspace = await db.get(PracticeWorkspace, user.org_id, with_for_update=True)
    if not workspace or user.id not in (workspace.patient_user_id, workspace.staff_user_id):
        raise not_found()
    if workspace.expires_at <= datetime.now(UTC):
        raise AppError(401, "practice_expired", "This practice session has ended.")
    return workspace


def _clear_code(workspace: PracticeWorkspace) -> None:
    workspace.code_hash = workspace.code_expires_at = workspace.code_role = None


async def _account(db: AsyncSession, workspace: PracticeWorkspace, role: str) -> User:
    account_id = workspace.staff_user_id if role == "nurse" else workspace.patient_user_id
    user = await db.get(User, account_id)
    if not user or user.org_id != workspace.org_id or user.role != role or not user.email.endswith("@practice.invalid"):
        raise not_found()
    return user


async def switch(db: AsyncSession, user: User) -> tuple[PracticeWorkspace, User]:
    workspace = await current(db, user)
    active_call = await db.scalar(select(Call.id).where(
        Call.caller_user_id.in_([workspace.patient_user_id, workspace.staff_user_id]), Call.status.in_(OPEN_STATES),
    ).limit(1))
    if active_call:
        raise conflict("call_active", "End the call before switching roles.")
    _clear_code(workspace)
    return workspace, await _account(db, workspace, "nurse" if user.role == "patient" else "patient")


async def pair(db: AsyncSession, user: User) -> S.PracticePair:
    workspace = await current(db, user)
    code = "".join(secrets.choice(ALPHABET) for _ in range(10))
    workspace.code_hash = sha256(code)
    workspace.code_expires_at = min(workspace.expires_at, datetime.now(UTC) + timedelta(minutes=5))
    workspace.code_role = "nurse" if user.role == "patient" else "patient"
    return S.PracticePair(code=code, role=workspace.code_role, expires_at=workspace.code_expires_at)


async def join(db: AsyncSession, code: str) -> tuple[PracticeWorkspace, User]:
    require_practice()
    normalized = code.strip().replace("-", "").replace(" ", "").upper()
    workspace = await db.scalar(select(PracticeWorkspace).where(
        PracticeWorkspace.code_hash == sha256(normalized),
    ).with_for_update())
    if not workspace or not workspace.code_expires_at or min(
        workspace.code_expires_at, workspace.expires_at
    ) <= datetime.now(UTC):
        raise AppError(400, "invalid_code", "That pairing code is incorrect, expired or already used.")
    user = await _account(db, workspace, workspace.code_role)
    _clear_code(workspace)
    return workspace, user
