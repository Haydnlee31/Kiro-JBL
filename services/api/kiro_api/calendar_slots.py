"""Publish one future Kiro calendar slot from a trusted operator terminal."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from asyncpg import InterfaceError, PostgresError
from pydantic_settings import SettingsError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .auth import STAFF_ROLES
from .config import Settings, use_settings
from .core import audit, lock_one
from .db import session_scope, validate_database
from .models import AppointmentSlot, AuditEvent, Organization, User


class SlotError(Exception):
    pass


def _instant(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::00)?(?:Z|[+-]\d\d:[0-5]\d)", value):
        raise SlotError("Use a date and time with the clinic's UTC offset, e.g. 2030-06-03T14:00+08:00.")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise SlotError("Enter a valid date, time and UTC offset.") from None


def _label(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


async def _publish(clinic_id: uuid.UUID, clinician_id: uuid.UUID, start: datetime, end: datetime,
                   location: str) -> dict:
    async with session_scope() as db:
        clinic = await lock_one(db, Organization, clinic_id)
        if clinic is None:
            raise SlotError("Clinic not found.")
        await validate_database(db)
        zone = ZoneInfo(clinic.timezone)
        if any(instant.astimezone(zone).utcoffset() != instant.utcoffset() for instant in (start, end)):
            raise SlotError("Check the clinic time zone and the UTC offset on each timestamp.")
        if start <= datetime.now(UTC) or end <= start:
            raise SlotError("Choose a future start and a later end.")
        clinician = await db.scalar(select(User).where(
            User.id == clinician_id, User.org_id == clinic.id, User.role.in_(STAFF_ROLES),
            User.disabled_at.is_(None),
        ).with_for_update())
        if clinician is None or not _label(clinician.display_name) or not clinician.display_name.isprintable():
            raise SlotError("Choose an active clinician in this clinic.")
        overlapping = await db.execute(
            select(AppointmentSlot.clinician, AuditEvent.correlation_id)
            .outerjoin(AuditEvent, (AuditEvent.entity_id == AppointmentSlot.id) & (AuditEvent.action == "calendar.publish_slot"))
            .where(AppointmentSlot.org_id == clinic.id, AppointmentSlot.starts_at < end, AppointmentSlot.ends_at > start)
        )
        if any(staff_id == str(clinician.id) or _label(name) == _label(clinician.display_name)
               for name, staff_id in overlapping):
            raise SlotError("An existing slot overlaps this clinician's time.")
        slot = AppointmentSlot(org_id=clinic.id, clinician=clinician.display_name, starts_at=start,
                               ends_at=end, location=location)
        db.add(slot)
        await db.flush()
        await audit(db, None, "calendar.publish_slot", "appointment_slot", slot.id,
                    entity_version=slot.version, correlation_id=str(clinician.id))
        return {"clinic_id": clinic.id, "slot_id": slot.id}


async def run(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--clinic-id", type=uuid.UUID, required=True)
    parser.add_argument("--clinician-id", type=uuid.UUID, required=True, help="Active doctor or nurse user ID.")
    parser.add_argument("--starts-at", required=True, help="Clinic time with UTC offset, e.g. 2030-06-03T14:00+08:00.")
    parser.add_argument("--ends-at", required=True, help="Clinic time with UTC offset.")
    args = parser.parse_args(argv)
    try:
        if (os.getenv("APP_ENV") != "production" or os.getenv("SCHEDULING_PROVIDER") != "local"
                or not os.getenv("DATABASE_URL")):
            raise SlotError("Explicit APP_ENV=production, SCHEDULING_PROVIDER=local and DATABASE_URL are required.")
        settings = Settings(_env_file=None)
        if settings.effective_scheduling != "local":
            raise SlotError("The local calendar is disabled.")
        start, end = _instant(args.starts_at), _instant(args.ends_at)
        print("Patient-visible location: ", end="", file=sys.stderr, flush=True)
        location = input().strip()
        if not location or len(location) > 200 or not location.isprintable():
            raise SlotError("Use 1–200 printable characters for the location.")
        with use_settings(settings):
            result = await _publish(args.clinic_id, args.clinician_id, start, end, location)
    except SlotError as error:
        print(error, file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("Input cancelled.", file=sys.stderr)
    except (SQLAlchemyError, PostgresError, InterfaceError, OSError, RuntimeError, ValueError,
            SettingsError, ZoneInfoNotFoundError, OverflowError):
        print("Could not publish a slot. Verify production settings, clinic data and database access.", file=sys.stderr)
    else:
        print(json.dumps(result, default=str))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
