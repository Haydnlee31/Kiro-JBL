"""Operator-only clinic account management. Run with python -m kiro_api.provision --help."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import secrets
import sys
import uuid
import warnings
from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from asyncpg import InterfaceError, PostgresError
from pydantic_settings import SettingsError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import STAFF_ROLES
from .config import Settings, use_settings
from .core import audit, hash_password, lock_one, verify_password
from .db import session_scope
from .languages import LANG_LABELS
from .models import AuthSession, Conversation, Organization, Patient, PracticeWorkspace, StaffAssignment, User


class ProvisionError(Exception):
    pass


class OperatorParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid arguments. See --help. Never pass credentials on the command line.\n")


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = OperatorParser(
        description="Provision clinic accounts. Names, emails and passwords are prompted."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    clinic = commands.add_parser("create-clinic", help="Create an empty clinic.")
    clinic.add_argument("--timezone", help="IANA zone; defaults to APP_TIMEZONE.")
    staff = commands.add_parser("create-staff", help="Create a clinic staff account.")
    staff.add_argument("--role", choices=STAFF_ROLES, required=True)
    caregiver = commands.add_parser(
        "create-caregiver", help="Create a verified clinic caregiver login.", allow_abbrev=False
    )
    patient = commands.add_parser("create-patient", help="Create a patient, login and conversation.")
    patient.add_argument("--language", choices=LANG_LABELS, required=True)
    assign = commands.add_parser("assign-staff", help="Grant another staff member access to a patient.")
    unassign = commands.add_parser("unassign-staff", help="Remove a non-primary staff assignment.")
    transfer = commands.add_parser("transfer-primary", help="Route patient calls to another nurse.")
    transfer.add_argument("--from-staff-id", type=uuid.UUID, required=True, help="Expected current primary.")
    disable = commands.add_parser("disable-staff", help="Disable a staff login and remove patient access.")
    rotate = commands.add_parser(
        "rotate-password", help="Replace a clinic login password and revoke sessions.", allow_abbrev=False
    )
    rotate.add_argument("--user-id", type=uuid.UUID, required=True)
    for command in (caregiver, rotate):
        command.add_argument(
            "--verified-email",
            action="store_true",
            required=command is caregiver,
            help="Attest that you verified caregiver email ownership out of band. Required for caregivers.",
        )
    for command in (staff, caregiver, patient, assign, unassign, transfer, disable, rotate):
        command.add_argument("--clinic-id", type=uuid.UUID, required=True)
    for command in (assign, unassign, transfer):
        command.add_argument("--patient-id", type=uuid.UUID, required=True)
    for command in (patient, assign, unassign, transfer, disable):
        label = "New primary nurse's user ID." if command is transfer else "Staff user ID."
        command.add_argument("--staff-id", type=uuid.UUID, required=True, help=label)
    return parser.parse_args(argv)


def _prompt(label: str) -> str:
    print(f"{label}: ", end="", file=sys.stderr, flush=True)
    value = input().strip()
    if not value or len(value) > 200 or not value.isprintable():
        raise ProvisionError(f"{label} must contain 1–200 printable characters.")
    return value


def _email(value: str) -> str:
    email = value.lower().strip()
    local, _, domain = email.partition("@")
    if (
        not re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~.\-]{1,64}", local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain)
    ):
        raise ProvisionError("Enter a valid email address.")
    if ("." + domain).endswith((".demo.kiro", ".practice.invalid")):
        raise ProvisionError("Demo and practice email domains are reserved.")
    return email


def _password() -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("New password: ")
        if len(password.strip()) < 15 or len(password) > 128 or not password.isprintable():
            raise ProvisionError("Use 15–128 printable characters without relying on padding.")
        if password != getpass.getpass("Confirm password: "):
            raise ProvisionError("Passwords do not match.")
    return password


async def _clinic(db: AsyncSession, clinic_id: uuid.UUID) -> Organization:
    clinic = await lock_one(db, Organization, clinic_id)
    if clinic is None:
        raise ProvisionError("Clinic not found.")
    if await db.get(PracticeWorkspace, clinic.id) is not None or await db.scalar(
        select(Patient.id).where(Patient.org_id == clinic.id, Patient.synthetic.is_(True)).limit(1)
    ):
        raise ProvisionError("Cannot provision a practice or synthetic clinic.")
    return clinic


async def _account(
    db: AsyncSession, clinic_id: uuid.UUID, user_id: uuid.UUID, roles: tuple[str, ...]
) -> User:
    user = await db.scalar(
        select(User)
        .where(User.id == user_id, User.org_id == clinic_id, User.role.in_(roles), User.disabled_at.is_(None))
        .with_for_update()
    )
    if user is None:
        raise ProvisionError("No eligible account with that user ID in this clinic.")
    _email(user.email)
    return user


async def _revoke_sessions(db: AsyncSession, user: User) -> None:
    user.last_seen_at = None
    await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))


async def _remove_assignments(
    db: AsyncSession, staff: User, patient_id: uuid.UUID | None
) -> Sequence[StaffAssignment]:
    primary = select(Conversation.id).where(Conversation.assigned_staff_id == staff.id)
    grants = select(StaffAssignment).where(StaffAssignment.staff_user_id == staff.id)
    if patient_id is not None:
        primary = primary.where(Conversation.patient_id == patient_id)
        grants = grants.where(StaffAssignment.patient_id == patient_id)
    if await db.scalar(primary.limit(1)) is not None:
        raise ProvisionError("Transfer primary staff responsibility first with transfer-primary.")
    assignments = (await db.scalars(grants.with_for_update())).all()
    if not assignments:
        if patient_id is not None:
            raise ProvisionError("No such staff assignment.")
        return assignments

    patients = {assignment.patient_id for assignment in assignments}
    covered = await db.scalars(
        select(StaffAssignment.patient_id)
        .join(Patient, Patient.id == StaffAssignment.patient_id)
        .join(User, User.id == StaffAssignment.staff_user_id)
        .where(
            StaffAssignment.patient_id.in_(patients),
            Patient.org_id == staff.org_id,
            User.org_id == staff.org_id,
            User.id != staff.id,
            User.role.in_(STAFF_ROLES),
            User.disabled_at.is_(None),
        )
    )
    if patients.difference(covered):
        raise ProvisionError("Every affected patient must have another active staff member in this clinic.")
    for assignment in assignments:
        await db.delete(assignment)
    return assignments


async def _transfer_primary(
    db: AsyncSession, patient: Patient, previous_id: uuid.UUID, nurse_id: uuid.UUID
) -> Sequence[Conversation]:
    if previous_id == nurse_id:
        raise ProvisionError("Choose a different primary nurse.")
    conversations = (
        await db.scalars(select(Conversation).where(Conversation.patient_id == patient.id).with_for_update())
    ).all()
    if not conversations or any(
        conversation.org_id != patient.org_id or conversation.assigned_staff_id != previous_id
        for conversation in conversations
    ):
        raise ProvisionError("Check the patient's clinic and current primary staff ID.")
    for conversation in conversations:
        conversation.assigned_staff_id = nurse_id
    return conversations


async def _provision(args: argparse.Namespace, settings: Settings, operation_id: str) -> dict[str, uuid.UUID]:
    if args.command == "create-clinic":
        timezone = args.timezone if args.timezone is not None else settings.app_timezone
        try:
            if len(timezone) > 64:
                raise ValueError
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ProvisionError("Enter a valid IANA time zone.") from None
        name = _prompt("Clinic name")
    elif args.command in ("create-staff", "create-caregiver", "create-patient"):
        name = _prompt("Display name")
        email = _email(_prompt("Email"))
        password_hash = hash_password(_password())
    elif args.command == "rotate-password":
        password = _password()

    async with session_scope() as db:

        async def record(action: str, entity: str, entity_id: uuid.UUID) -> None:
            await audit(db, None, f"provision.{action}", entity, entity_id, correlation_id=operation_id)

        if args.command == "create-clinic":
            clinic = Organization(name=name, timezone=timezone)
            db.add(clinic)
            await db.flush()
            await record("create_clinic", "organization", clinic.id)
            return {"clinic_id": clinic.id}

        clinic = await _clinic(db, args.clinic_id)
        if args.command == "rotate-password":
            user = await _account(db, clinic.id, args.user_id, (*STAFF_ROLES, "patient", "caregiver"))
            if user.role == "caregiver" and not args.verified_email:
                raise ProvisionError("Verify caregiver email ownership first, then pass --verified-email.")
            if user.role != "caregiver" and args.verified_email:
                raise ProvisionError("Use --verified-email only for caregivers.")
            if verify_password(password, user.password_hash):
                raise ProvisionError("Choose a different password.")
            if user.role == "caregiver":
                user.caregiver_verified_at = datetime.now(UTC)
                await record("verify_caregiver_email", "user", user.id)
            user.password_hash = hash_password(password)
            await _revoke_sessions(db, user)
            await record("rotate_password", "user", user.id)
            return {"user_id": user.id}

        if args.command in ("create-staff", "create-caregiver"):
            user = User(
                org_id=clinic.id,
                display_name=name,
                email=email,
                password_hash=password_hash,
                role="caregiver" if args.command == "create-caregiver" else args.role,
            )
            if user.role == "caregiver":
                user.caregiver_verified_at = datetime.now(UTC)
            db.add(user)
            await db.flush()
            await record(f"create_{user.role}", "user", user.id)
            if user.role == "caregiver":
                await record("verify_caregiver_email", "user", user.id)
            return {"user_id": user.id}

        if args.command in ("assign-staff", "unassign-staff", "transfer-primary"):
            patient = await db.scalar(
                select(Patient)
                .where(Patient.id == args.patient_id, Patient.org_id == clinic.id)
                .with_for_update()
            )
            if patient is None:
                raise ProvisionError("Patient not found in this clinic.")

        roles = ("nurse",) if args.command == "transfer-primary" else STAFF_ROLES
        staff = await _account(db, clinic.id, args.staff_id, roles)
        if args.command in ("unassign-staff", "disable-staff"):
            target = patient.id if args.command == "unassign-staff" else None
            removed = await _remove_assignments(db, staff, target)
            for assignment in removed:
                await record("unassign_staff", "staff_assignment", assignment.id)
                await record("revoke_patient_access", "patient", assignment.patient_id)
            if target is not None:
                await _revoke_sessions(db, staff)
                await record("revoke_staff_access", "user", staff.id)
                return {"patient_id": target, "staff_id": staff.id, "assignment_id": removed[0].id}

            staff.disabled_at = datetime.now(UTC)
            staff.password_hash = hash_password(secrets.token_urlsafe(32))
            await _revoke_sessions(db, staff)
            await record("disable_staff", "user", staff.id)
            return {"user_id": staff.id}

        if args.command == "create-patient":
            patient = Patient(
                org_id=clinic.id,
                display_name=name,
                preferred_language=args.language,
                synthetic=False,
                timezone=clinic.timezone,
                script="Hans" if args.language == "zh" else "Latn",
            )
            db.add(patient)
            await db.flush()
            user = User(
                org_id=clinic.id,
                display_name=name,
                email=email,
                role="patient",
                password_hash=password_hash,
                patient_id=patient.id,
                ui_language=args.language,
            )
            conversation = Conversation(
                org_id=clinic.id,
                patient_id=patient.id,
                assigned_staff_id=staff.id,
                clinic_name=clinic.name,
            )
            db.add_all([user, conversation])
            await db.flush()
            await record("create_patient", "patient", patient.id)
            await record("create_patient_login", "user", user.id)
            await record("create_conversation", "conversation", conversation.id)
            result = {"patient_id": patient.id, "user_id": user.id, "conversation_id": conversation.id}
        elif args.command == "transfer-primary":
            for conversation in await _transfer_primary(db, patient, args.from_staff_id, staff.id):
                await record("transfer_primary", "conversation", conversation.id)
            await record("transfer_primary_from", "user", args.from_staff_id)
            await record("transfer_primary_to", "user", staff.id)
            result = {"patient_id": patient.id, "staff_id": staff.id, "previous_staff_id": args.from_staff_id}
            existing = await db.scalar(
                select(StaffAssignment.id).where(
                    StaffAssignment.patient_id == patient.id, StaffAssignment.staff_user_id == staff.id
                )
            )
            if existing is not None:
                return {**result, "assignment_id": existing}
        else:
            result = {"patient_id": patient.id}

        assignment = StaffAssignment(patient_id=patient.id, staff_user_id=staff.id)
        db.add(assignment)
        await db.flush()
        await record("assign_staff", "staff_assignment", assignment.id)
        return {**result, "assignment_id": assignment.id}


async def run(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    try:
        if not os.environ.get("APP_ENV") or not os.environ.get("DATABASE_URL"):
            raise ProvisionError("Explicit APP_ENV and DATABASE_URL environment variables are required.")
        if os.environ["APP_ENV"].strip().casefold() == "practice":
            raise ProvisionError("Provisioning is disabled in practice environments.")
        settings = Settings(_env_file=None)
        if settings.app_env != os.environ["APP_ENV"]:
            raise ProvisionError("Conflicting APP_ENV settings.")
        operation_id = str(uuid.uuid4())
        with use_settings(settings):
            result = await _provision(args, settings, operation_id)
    except ProvisionError as error:
        print(error, file=sys.stderr)
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("Input cancelled or a secure terminal is unavailable.", file=sys.stderr)
    except IntegrityError:
        print("Conflict: check for an existing email or staff assignment.", file=sys.stderr)
    except (SQLAlchemyError, PostgresError, InterfaceError, OSError, RuntimeError, ValueError, SettingsError):
        print("Provisioning failed. Check configuration, database access and migrations.", file=sys.stderr)
    else:
        print(json.dumps({"operation_id": operation_id, **result}, default=str))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
