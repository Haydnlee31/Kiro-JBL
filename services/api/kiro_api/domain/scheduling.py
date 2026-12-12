"""Version-bound Kiro calendar operations and a separate development timeout simulator."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import ClassVar
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import Actor, authorized_conversation
from ..config import get_settings
from ..core import append_event, audit, canonical_hash, conflict, invalid, not_found, now
from ..db import session_scope
from ..languages import text_language
from ..models import (
    ActionProposal,
    Appointment,
    AppointmentSlot,
    Approval,
    ChatMessage,
    Conversation,
    GatewayOperation,
    Patient,
)
from ..serial import action_out, message_out

log = logging.getLogger("kiro.scheduling")


def require_scheduling() -> str:
    provider = get_settings().effective_scheduling
    if provider == "disabled":
        raise conflict("scheduling_disabled", "Appointment scheduling is not enabled for this clinic.")
    return provider


async def calendar_patient(db: AsyncSession, conv: Conversation, patient_id: uuid.UUID) -> Patient:
    patient = await db.get(Patient, patient_id)
    if (patient is None or patient.id != conv.patient_id or patient.org_id != conv.org_id
            or (get_settings().app_env == "production" and patient.synthetic)):
        raise not_found()
    return patient


def appointments_for(patient_id: uuid.UUID):
    query = select(Appointment).where(Appointment.patient_id == patient_id)
    if get_settings().app_env == "production":
        query = query.where(Appointment.synthetic.is_(False))
    return query


def slot_details(slot: AppointmentSlot) -> dict:
    return {"slot_id": str(slot.id), "slot_starts_at": slot.starts_at.isoformat(),
            "slot_ends_at": slot.ends_at.isoformat(), "clinician": slot.clinician, "location": slot.location}


class PostgresCalendar:
    """Mutate only locked slots in the patient's clinic, inside the caller's transaction."""

    name = "local"
    provider = "local"

    async def apply(self, db: AsyncSession, key: str, tool: str, args: dict, versions: dict) -> dict:
        if require_scheduling() != self.provider or args.get("provider", "mock") != self.provider:
            raise conflict("calendar_changed", "This request belongs to a different calendar.")
        request_hash = canonical_hash([self.provider, key, tool, args, versions])
        prior = await db.get(GatewayOperation, key)
        if prior is not None:
            if self.provider == "local" or prior.operation != tool or prior.result.get("request_hash") != request_hash:
                raise conflict("operation_mismatch", "This calendar operation could not be verified.")
            return prior.result
        result = await self._apply(db, tool, args, versions)
        result.update(provider=self.name, request_hash=request_hash)
        db.add(GatewayOperation(idempotency_key=key, operation=tool, result=result))
        return result

    async def _apply(self, db: AsyncSession, tool: str, args: dict, versions: dict) -> dict:
        from .family import notify_shared_category
        from .reminders import invalidate_for_source  # local import: reminders depend on appointments

        patient = await db.get(Patient, uuid.UUID(args["patient_id"]))
        if patient is None or (self.provider == "local" and patient.synthetic):
            raise not_found()
        slot_id = uuid.UUID(args["slot_id"]) if args.get("slot_id") else None
        appt_id = uuid.UUID(args["appointment_id"]) if args.get("appointment_id") else None
        # LOCK ORDER: all affected slots (sorted by id) -> appointment -> dependents.
        owned = appointments_for(patient.id).where(Appointment.id == appt_id)
        previous = await db.scalar(owned.with_only_columns(Appointment.slot_id)) if appt_id else None
        slot_ids = {identifier for identifier in (slot_id, previous) if identifier}
        locked = {
            row.id: row for row in await db.scalars(
                select(AppointmentSlot).where(AppointmentSlot.org_id == patient.org_id, AppointmentSlot.id.in_(slot_ids))
                .order_by(AppointmentSlot.id).with_for_update().execution_options(populate_existing=True)
            )
        } if slot_ids else {}
        slot = locked.get(slot_id) if slot_id else None
        appt = await db.scalar(owned.with_for_update().execution_options(populate_existing=True)) if appt_id else None
        current_time = await now(db)
        if tool in ("reschedule", "cancel"):
            if appt is None or appt.status != "booked":
                return {"ok": False, "code": "appointment_not_booked", "description": "The appointment is no longer booked."}
            old = locked.get(appt.slot_id)
            if (appt.version != versions.get("appointment") or appt.starts_at <= current_time
                    or old is None or old.reserved_by != appt.id or old.starts_at != appt.starts_at
                    or old.ends_at != appt.ends_at or old.clinician != appt.clinician or old.location != appt.location):
                return {"ok": False, "code": "appointment_changed", "description": "The appointment changed since it was reviewed."}
        if tool in ("reschedule", "book"):
            if slot is None:
                return {"ok": False, "code": "slot_missing", "description": "Slot not found."}
            if slot.reserved_by is not None or await db.scalar(select(Appointment.id).where(
                Appointment.slot_id == slot.id, Appointment.status == "booked").limit(1)):
                return {"ok": False, "code": "slot_taken", "description": "That time was just taken by someone else."}
            if slot.starts_at <= current_time or slot.ends_at <= slot.starts_at:
                return {"ok": False, "code": "slot_past", "description": "That time is in the past."}
            if slot.version != versions.get("slot") or any(
                args.get(field) != value for field, value in slot_details(slot).items()
                if self.provider == "local" or field in args
            ):
                return {"ok": False, "code": "slot_changed", "description": "That slot changed since it was reviewed."}
        if tool in ("reschedule", "cancel"):
            old.reserved_by = None
            old.version += 1
        if tool == "reschedule":
            prev = appt.starts_at
            slot.reserved_by = appt.id
            slot.version += 1
            appt.slot_id, appt.starts_at, appt.ends_at = slot.id, slot.starts_at, slot.ends_at
            appt.clinician, appt.location = slot.clinician, slot.location
            appt.version += 1
            await db.flush()
            await invalidate_for_source(db, "appointment", appt.id, "appointment_rescheduled")
            await notify_shared_category(db, appt.patient_id, "appointments")
            return {"ok": True, "code": "rescheduled", "appointment_id": str(appt.id), "appointment_version": appt.version,
                    "previous_starts_at": prev.isoformat(), "starts_at": appt.starts_at.isoformat(),
                    "ends_at": appt.ends_at.isoformat(), "timezone": appt.timezone, "clinician": appt.clinician,
                    "location": appt.location, "kind": appt.kind}
        if tool == "cancel":
            appt.status = "cancelled"
            appt.version += 1
            await db.flush()
            await invalidate_for_source(db, "appointment", appt.id, "appointment_cancelled")
            await notify_shared_category(db, appt.patient_id, "appointments")
            return {"ok": True, "code": "cancelled", "appointment_id": str(appt.id), "appointment_version": appt.version,
                    "starts_at": appt.starts_at.isoformat(), "timezone": appt.timezone, "kind": appt.kind,
                    "clinician": appt.clinician, "location": appt.location}
        if tool == "book":
            new = Appointment(patient_id=patient.id, slot_id=slot.id, kind=args.get("kind") or "Follow-up review",
                              starts_at=slot.starts_at, ends_at=slot.ends_at, timezone=patient.timezone,
                              clinician=slot.clinician, location=slot.location, status="booked",
                              synthetic=self.provider == "mock")
            db.add(new)
            await db.flush()
            slot.reserved_by = new.id
            slot.version += 1
            await notify_shared_category(db, patient.id, "appointments")
            return {"ok": True, "code": "booked", "appointment_id": str(new.id), "appointment_version": new.version,
                    "starts_at": new.starts_at.isoformat(), "ends_at": new.ends_at.isoformat(), "timezone": new.timezone,
                    "clinician": new.clinician, "location": new.location, "kind": new.kind}
        return {"ok": False, "code": "unknown_tool", "description": "Unsupported operation."}


class GatewayTimeout(Exception):
    pass


class MockSchedulingGateway(PostgresCalendar):
    """Only the simulator commits independently to exercise indeterminate outcomes."""

    name = "mock-scheduling"
    provider = "mock"
    _timeout_after_commit: ClassVar[set[str]] = set()

    @classmethod
    def inject_timeout_after_commit(cls, key: str) -> None:
        cls._timeout_after_commit.add(key)

    async def execute(self, key: str, tool: str, args: dict, versions: dict) -> dict:
        async with session_scope() as db:
            result = await self.apply(db, key, tool, args, versions)
        if key in self._timeout_after_commit:
            self._timeout_after_commit.discard(key)
            raise GatewayTimeout("simulated timeout after commit")
        return result


local_calendar = PostgresCalendar()
gateway = MockSchedulingGateway()

_ZH_WEEK = "一二三四五六日"


def fmt_local(iso: str, tz: str, lang: str) -> str:
    dt = datetime.fromisoformat(iso).astimezone(ZoneInfo(tz))
    if lang == "ms":
        day = ("Isnin", "Selasa", "Rabu", "Khamis", "Jumaat", "Sabtu", "Ahad")[dt.weekday()]
        return f"{day}, {dt:%d/%m/%Y}, {dt:%H:%M}"
    if lang in ("zh", "yue"):
        ampm = "上午" if dt.hour < 12 else "下午"
        h = dt.hour % 12 or 12
        return f"{dt.year}年{dt.month}月{dt.day}日（星期{_ZH_WEEK[dt.weekday()]}）{ampm}{h}:{dt.minute:02d}"
    return dt.strftime("%a %-d %b %Y, %-I:%M %p")


def result_text(result: dict, lang: str) -> tuple[str, str]:
    """Fixed, application-authored confirmation templates (not AI output). Returns (patient_text, english)."""
    code = result.get("code")
    tz = result.get("timezone", "Asia/Singapore")
    en_when = fmt_local(result["starts_at"], tz, "en") if result.get("starts_at") else ""
    zh_when = fmt_local(result["starts_at"], tz, "zh") if result.get("starts_at") else ""
    loc = result.get("location", "")
    if code == "rescheduled":
        en = f"Your appointment has been rescheduled to {en_when} ({tz}) at {loc}."
        zh = f"您的预约已改到 {zh_when}，地点：{loc}。"
    elif code == "booked":
        en = f"Your appointment is booked for {en_when} ({tz}) at {loc}."
        zh = f"您的预约已确定：{zh_when}，地点：{loc}。"
    elif code == "cancelled":
        en = f"Your appointment on {en_when} has been cancelled."
        zh = f"您在 {zh_when} 的预约已取消。"
    else:
        en = zh = ""
    if lang == "ms" and en:
        when = fmt_local(result["starts_at"], tz, "ms") if result.get("starts_at") else ""
        if code == "cancelled":
            return f"Janji temu anda pada {when} telah dibatalkan.", en
        status = "dijadualkan semula" if code == "rescheduled" else "disahkan"
        return f"Janji temu anda telah {status} pada {when} di {loc}.", en
    return (zh if lang in ("zh", "yue") else en), en


async def create_action(db: AsyncSession, actor: Actor, conv: Conversation, tool: str, appointment_id, slot_id,
                        confirmation_message_id, attestation: str | None) -> ActionProposal:
    provider = require_scheduling()
    patient = await calendar_patient(db, conv, conv.patient_id)
    args: dict = {"patient_id": str(patient.id), "provider": provider}
    versions: dict = {}
    if tool in ("reschedule", "cancel"):
        appt = await db.scalar(appointments_for(patient.id).where(Appointment.id == appointment_id))
        if appt is None:
            raise invalid("invalid_appointment", "Choose one of this patient's appointments.")
        if appt.status != "booked" or appt.starts_at <= await now(db):
            raise conflict("appointment_not_booked", "That appointment is not currently booked.")
        args["appointment_id"] = str(appt.id)
        versions["appointment"] = appt.version
    if tool in ("reschedule", "book"):
        slot = await db.scalar(select(AppointmentSlot).where(
            AppointmentSlot.id == slot_id, AppointmentSlot.org_id == patient.org_id))
        if slot is None:
            raise invalid("invalid_slot", "Choose an available slot.")
        if slot.reserved_by is not None or slot.starts_at <= await now(db) or slot.ends_at <= slot.starts_at:
            raise conflict("slot_taken", "That slot is no longer available.")
        args.update(slot_details(slot))
        versions["slot"] = slot.version
    # Patient intent must be captured: a patient-authored message in this conversation or a staff attestation.
    if confirmation_message_id:
        m = await db.get(ChatMessage, confirmation_message_id)
        if m is None or m.conversation_id != conv.id or m.sender_role != "patient" or m.origin != "human":
            raise invalid("invalid_confirmation", "Confirmation must be a message written by the patient in this chat.")
    elif not (attestation and attestation.strip()):
        raise invalid("confirmation_required",
                      "Record the patient's explicit agreement (their message, or your attestation of what they said).")
    pid = uuid.uuid4()
    a = ActionProposal(
        id=pid, conversation_id=conv.id, patient_id=conv.patient_id, tool=tool, arguments=args,
        entity_versions=versions, patient_confirmation_message_id=confirmation_message_id,
        staff_attestation=attestation.strip() if attestation else None, status="proposed",
        idempotency_key=f"action:{pid}", created_by=actor.id,
    )
    db.add(a)
    await db.flush()
    await db.refresh(a)
    await append_event(db, conv.id, "action.updated", {"action": action_out(a).model_dump(mode="json")}, audience="staff")
    await audit(db, actor.id, "action.propose", "action", a.id, entity_version=a.version)
    return a


async def _record_result(action_id: uuid.UUID, result: dict | None, status: str) -> ActionProposal:
    async with session_scope() as db:
        action = await db.get(ActionProposal, action_id, with_for_update=True)
        return await _save_result(db, action, result, status)


async def _save_result(db: AsyncSession, action: ActionProposal, result: dict | None, status: str) -> ActionProposal:
    if action.status not in ("executing", "unknown"):
        return action
    action.status = status
    action.version += 1
    if result is not None:
        patient = await db.get(Patient, action.patient_id)
        language = text_language(patient.preferred_language)
        patient_text, english = result_text(result, language) if result.get("ok") else ("", "")
        action.result = {**result, "description": english or result.get("description", "")}
        if result.get("ok"):
            approval = await db.get(Approval, action.approval_id)
            receipt = ChatMessage(
                conversation_id=action.conversation_id, sender_user_id=approval.reviewer_id,
                sender_role=approval.reviewer_role, origin="action_result", text=patient_text,
                language=language,
                approved_counterpart_text=english if language != "en" else None,
                approved_counterpart_language="en" if language != "en" else None,
                approval_id=approval.id, reviewer_name=approval.payload.get("reviewer_name"),
                reviewer_role=approval.reviewer_role,
                card={"type": "appointment", "status": result["code"], "starts_at": result.get("starts_at"),
                      "ends_at": result.get("ends_at"), "timezone": result.get("timezone"),
                      "clinician": result.get("clinician"), "location": result.get("location"),
                      "kind": result.get("kind"), "previous_starts_at": result.get("previous_starts_at"),
                      "authoritative": True, "provider": result["provider"]},
                delivery_key=f"action:{action.id}",
            )
            db.add(receipt)
            await db.flush()
            await db.refresh(receipt)
            await append_event(db, action.conversation_id, "message.created",
                               {"message": (await message_out(db, receipt)).model_dump(mode="json")})
    await append_event(db, action.conversation_id, "action.updated",
                       {"action": action_out(action).model_dump(mode="json")}, audience="staff")
    await audit(db, None, "action.result", "action", action.id, outcome=status, entity_version=action.version)
    return action


async def execute_local(db: AsyncSession, action: ActionProposal) -> ActionProposal:
    result = await local_calendar.apply(db, action.idempotency_key, action.tool, action.arguments, action.entity_versions)
    return await _save_result(db, action, result, "succeeded" if result.get("ok") else "failed")


async def approve_and_execute(actor: Actor, action_id: uuid.UUID, expected_version: int) -> ActionProposal:
    provider = require_scheduling()
    async with session_scope() as db:
        a = (await db.execute(select(ActionProposal).where(ActionProposal.id == action_id).with_for_update())).scalar_one()
        conv = await authorized_conversation(db, actor, a.conversation_id)
        await calendar_patient(db, conv, a.patient_id)
        if (a.arguments.get("patient_id") != str(a.patient_id) or a.arguments.get("provider", "mock") != provider
                or a.idempotency_key != f"action:{a.id}"):
            raise conflict("calendar_changed", "This action does not match the current calendar.")
        if a.status != "proposed":
            raise conflict("action_not_pending", f"This action is {a.status}.")
        if a.version != expected_version:
            raise conflict("version_conflict", "This action changed. Review it again.", {"current_version": a.version})
        payload = {"action_id": str(a.id), "tool": a.tool, "arguments": a.arguments, "entity_versions": a.entity_versions,
                   "patient_confirmation_message_id": str(a.patient_confirmation_message_id) if a.patient_confirmation_message_id else None,
                   "staff_attestation": a.staff_attestation, "idempotency_key": a.idempotency_key,
                   "reviewer_name": actor.user.display_name}
        ap = Approval(kind="action", entity_id=a.id, entity_revision=a.version, reviewer_id=actor.id,
                      reviewer_role=actor.role, payload=payload, payload_hash=canonical_hash(payload))
        db.add(ap)
        await db.flush()
        a.approval_id = ap.id
        a.status = "executing"
        a.version += 1
        await append_event(db, a.conversation_id, "action.updated", {"action": action_out(a).model_dump(mode="json")},
                           audience="staff")
        await audit(db, actor.id, "action.approve", "action", a.id, entity_version=a.version)
        if provider == "local":
            return await execute_local(db, a)
        key, tool, args, versions = a.idempotency_key, a.tool, a.arguments, a.entity_versions
    try:
        result = await gateway.execute(key, tool, args, versions)
    except GatewayTimeout:
        return await _record_result(action_id, None, "unknown")
    except Exception:
        log.exception("gateway error")
        return await _record_result(action_id, None, "unknown")
    return await _record_result(action_id, result, "succeeded" if result.get("ok") else "failed")


async def reconcile(action_id: uuid.UUID) -> ActionProposal:
    """Only mock calls can commit separately. Never import their receipts into a local calendar."""
    async with session_scope() as db:
        action = await db.get(ActionProposal, action_id, with_for_update=True)
        if action.status != "unknown" or get_settings().effective_scheduling != "mock":
            return action
        key = action.idempotency_key
        operation = await db.get(GatewayOperation, key)
        if operation is None:
            result = {"ok": False, "code": "not_executed", "description": "The calendar has no record of this change."}
        else:
            result = operation.result
            expected = canonical_hash(["mock", key, action.tool, action.arguments, action.entity_versions])
            if (operation.operation != action.tool or result.get("provider") != gateway.name
                    or result.get("request_hash") != expected or action.arguments.get("patient_id") != str(action.patient_id)):
                return action
            if result.get("ok"):
                appointment = await db.get(Appointment, uuid.UUID(result["appointment_id"]), with_for_update=True)
                if (appointment is None or appointment.patient_id != action.patient_id
                        or appointment.version != result["appointment_version"]):
                    return action
        await _save_result(db, action, result, "succeeded" if result.get("ok") else "failed")
    from .suggestions import on_action_result  # an accepted offer waiting on this action completes now

    await on_action_result(action_id)
    return action
