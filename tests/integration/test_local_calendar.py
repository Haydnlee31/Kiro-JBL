"""Kiro-only calendar: production opt-in, isolated bookings, atomic receipts and operator workflow."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from kiro_api import calendar_slots
from kiro_api.auth import SESSION_COOKIE, create_session
from kiro_api.config import get_settings
from kiro_api.core import set_state
from kiro_api.db import session_scope
from kiro_api.domain import reminders, scheduling, suggestions
from kiro_api.main import app
from kiro_api.models import (
    ActionProposal,
    Appointment,
    AppointmentSlot,
    AuditEvent,
    ChatMessage,
    Conversation,
    GatewayOperation,
    Organization,
    Patient,
    PracticeWorkspace,
    ReminderSchedule,
    StaffAssignment,
    Suggestion,
    User,
)
from kiro_api.seed import reset_all
from sqlalchemy import select


async def _client(db, user):
    token, session = await create_session(db, user)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="https://test",
        cookies={SESSION_COOKIE: token}, headers={"x-kiro-csrf": session.csrf_token},
    )


@pytest.fixture
async def calendar(monkeypatch):
    await reset_all()
    monkeypatch.setattr(get_settings(), "app_env", "production")
    monkeypatch.setattr(get_settings(), "demo_controls_enabled", False)
    monkeypatch.setattr(get_settings(), "scheduling_provider", "local")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SCHEDULING_PROVIDER", "local")
    monkeypatch.setenv("DEMO_CONTROLS_ENABLED", "false")
    start = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=5)
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "real"})
        clinic = Organization(name="Clinic", timezone="UTC")
        other = Organization(name="Other", timezone="UTC")
        db.add_all([clinic, other])
        await db.flush()
        patient = Patient(org_id=clinic.id, display_name="Pat", preferred_language="en", timezone="UTC", synthetic=False)
        second = Patient(org_id=clinic.id, display_name="Second", preferred_language="en", timezone="UTC", synthetic=False)
        db.add_all([patient, second])
        await db.flush()
        staff = User(org_id=clinic.id, display_name="Dr Lee", email="staff@example.org", role="doctor", password_hash="unused")
        visitor = User(org_id=clinic.id, display_name="Pat", email="pat@example.org", role="patient",
                       patient_id=patient.id, password_hash="unused")
        db.add_all([staff, visitor])
        await db.flush()
        conv = Conversation(org_id=clinic.id, patient_id=patient.id, assigned_staff_id=staff.id, clinic_name=clinic.name)
        db.add_all([conv, StaffAssignment(patient_id=patient.id, staff_user_id=staff.id)])
        slots = []
        for index, organization in enumerate((clinic, clinic, other)):
            instant = start + timedelta(days=index)
            slots.append(AppointmentSlot(org_id=organization.id, starts_at=instant, ends_at=instant + timedelta(minutes=30),
                                         clinician=staff.display_name, location=f"Room {index}"))
        db.add_all(slots)
        await db.flush()
        doctor = await _client(db, staff)
        account = await _client(db, visitor)
    try:
        yield SimpleNamespace(clinic=clinic, other=other, staff=staff, visitor=visitor, patient=patient, second=second,
                              doctor=doctor, account=account, conv=str(conv.id), slots=slots, start=start)
    finally:
        await doctor.aclose()
        await account.aclose()


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


async def _propose(calendar, tool="book", appointment=None, slot=0):
    body = {"conversation_id": calendar.conv, "tool": tool, "staff_attestation": "Patient agreed by phone."}
    if appointment:
        body["appointment_id"] = appointment
    if tool != "cancel":
        body["slot_id"] = str(calendar.slots[slot].id)
    return _ok(await calendar.doctor.post("/v1/action-proposals", json=body))


async def _approve(calendar, proposal):
    return await calendar.doctor.post(f"/v1/action-proposals/{proposal['id']}/approve-and-execute",
                                      json={"expected_version": proposal["version"]})


async def _offer(calendar, *, send=True):
    pending = _ok(await calendar.doctor.post(f"/v1/conversations/{calendar.conv}/suggestions",
                                             json={"tool": "book", "slot_id": str(calendar.slots[0].id)}))
    if not send:
        return pending
    return _ok(await calendar.doctor.post(f"/v1/suggestions/{pending['id']}/send",
                                           json={"expected_revision": pending["revision"]}))


async def _respond(calendar, offer, response="accept"):
    return await calendar.account.post(f"/v1/offers/{offer['id']}/respond",
                                       json={"response": response, "idempotency_key": "stable-response-key"})


async def test_default_production_blocks_new_and_existing_work(calendar, monkeypatch):
    proposal = await _propose(calendar)
    pending = await _offer(calendar, send=False)
    monkeypatch.setattr(get_settings(), "scheduling_provider", "mock")
    assert "schedule" not in _ok(await calendar.doctor.get("/v1/me"))["capabilities"]
    assert "respond_to_offers" not in _ok(await calendar.account.get("/v1/me"))["capabilities"]
    assert _ok(await calendar.doctor.get(f"/v1/appointments/availability?conversation_id={calendar.conv}")) == []
    assert await suggestions.detect(uuid.UUID(calendar.conv), {"text": "Please book an appointment"}) is None
    assert _ok(await calendar.doctor.get(f"/v1/conversations/{calendar.conv}/suggestions"))[0]["alternatives"] == []
    send_path = f"/v1/suggestions/{pending['id']}/send"
    body = {"expected_revision": pending["revision"]}
    for result in (
        await _approve(calendar, proposal),
        await calendar.doctor.post("/v1/action-proposals", json={"conversation_id": calendar.conv, "tool": "book"}),
        await calendar.doctor.post(f"/v1/conversations/{calendar.conv}/suggestions", json={"tool": "book"}),
        await calendar.doctor.post(send_path, json=body),
    ):
        assert result.status_code == 409 and result.json()["error"]["code"] == "scheduling_disabled"
    monkeypatch.setattr(get_settings(), "scheduling_provider", "local")
    sent = _ok(await calendar.doctor.post(send_path, json=body))
    monkeypatch.setattr(get_settings(), "scheduling_provider", "disabled")
    assert (await _respond(calendar, sent)).status_code == 409
    assert _ok(await _respond(calendar, sent, "decline"))["offer"]["status"] == "declined"
    async with session_scope() as db:
        assert await db.scalar(select(GatewayOperation)) is None
        assert await db.scalar(select(Appointment)) is None
        assert (await db.get(ActionProposal, uuid.UUID(proposal["id"]))).status == "proposed"


async def test_local_calendar_is_scoped_and_atomic(calendar):
    assert "schedule" in _ok(await calendar.doctor.get("/v1/me"))["capabilities"]
    assert "respond_to_offers" in _ok(await calendar.account.get("/v1/me"))["capabilities"]
    available = _ok(await calendar.doctor.get(f"/v1/appointments/availability?conversation_id={calendar.conv}"))
    assert [row["id"] for row in available] == [str(slot.id) for slot in calendar.slots[:2]]
    outsider = str(calendar.slots[2].id)
    denied = await calendar.doctor.post("/v1/action-proposals", json={"conversation_id": calendar.conv,
                                         "tool": "book", "slot_id": outsider, "staff_attestation": "Agreed"})
    assert denied.status_code == 422
    pending = await _offer(calendar, send=False)
    assert [row["id"] for row in pending["alternatives"]] == [str(calendar.slots[1].id)]
    send_path = f"/v1/suggestions/{pending['id']}/send"
    body = {"expected_revision": pending["revision"]}
    assert (await calendar.doctor.post(send_path, json={**body, "slot_id": outsider})).status_code == 422
    sent = _ok(await calendar.doctor.post(send_path, json=body))
    responses = await asyncio.gather(_respond(calendar, sent), _respond(calendar, sent))
    assert sorted(_ok(response)["duplicate"] for response in responses) == [False, True]
    assert all(response.json()["offer"]["status"] == "booked" for response in responses)
    path = f"/v1/conversations/{calendar.conv}/appointments"
    appointment, = _ok(await calendar.account.get(path))
    assert not appointment["synthetic"] and appointment["status"] == "confirmed"
    async with session_scope() as db:
        assert len((await db.scalars(select(ReminderSchedule))).all()) == len(sent["reminder_plan"]) > 0
        assert len((await db.scalars(select(GatewayOperation))).all()) == 1
    moved = _ok(await _approve(calendar, await _propose(calendar, "reschedule", appointment["id"], 1)))
    assert moved["result"]["code"] == "rescheduled"
    cancelled = _ok(await _approve(calendar, await _propose(calendar, "cancel", appointment["id"])))
    assert cancelled["result"]["code"] == "cancelled"
    assert _ok(await calendar.account.get(path))[0]["status"] == "cancelled"
    async with session_scope() as db:
        receipts = (await db.scalars(select(ChatMessage).where(ChatMessage.origin == "action_result"))).all()
        assert len(receipts) == 3 and all(message.card["provider"] == "local" for message in receipts)
        assert await db.scalar(select(AppointmentSlot).where(AppointmentSlot.reserved_by.is_not(None))) is None
        assert set(await db.scalars(select(ReminderSchedule.status))) == {"invalidated"}


async def test_competing_approvals_produce_one_booking_and_one_receipt(calendar):
    first, second = await _propose(calendar), await _propose(calendar)
    responses = await asyncio.gather(_approve(calendar, first), _approve(calendar, second))
    assert sorted(_ok(response)["status"] for response in responses) == ["failed", "succeeded"]
    async with session_scope() as db:
        appointment, = (await db.scalars(select(Appointment))).all()
        assert (await db.get(AppointmentSlot, calendar.slots[0].id)).reserved_by == appointment.id
        assert len((await db.scalars(select(ChatMessage).where(ChatMessage.origin == "action_result"))).all()) == 1


async def test_patient_response_must_match_approved_offer(calendar):
    sent = await _offer(calendar)
    async with session_scope() as db:
        suggestion = await db.get(Suggestion, uuid.UUID(sent["id"]))
        suggestion.slot_id = calendar.slots[1].id
    response = await _respond(calendar, sent)
    assert response.status_code == 409 and response.json()["error"]["code"] == "offer_changed"
    async with session_scope() as db:
        assert await db.scalar(select(Appointment)) is None
        assert await db.scalar(select(ActionProposal)) is None
        assert await db.scalar(select(ChatMessage).where(ChatMessage.origin == "action_result")) is None


@pytest.mark.parametrize("change", ["patient", "synthetic"])
async def test_chat_history_hides_unowned_appointment_kind(calendar, change):
    sent = await _offer(calendar)
    assert _ok(await _respond(calendar, sent))["offer"]["appointment_kind"] == "Follow-up review"
    async with session_scope() as db:
        appointment = await db.scalar(select(Appointment))
        if change == "patient":
            appointment.patient_id = calendar.second.id
        else:
            appointment.synthetic = True
        appointment.kind = "Private appointment kind"
    history = await calendar.account.get(f"/v1/conversations/{calendar.conv}/messages")
    offer, = [message["offer"] for message in _ok(history)["items"] if message["offer"]]
    assert offer["appointment_kind"] is None and "Private appointment kind" not in history.text


async def test_receipt_and_reminder_failure_rolls_back_acceptance(calendar, monkeypatch):
    sent = await _offer(calendar)

    async def fail(*args):
        raise RuntimeError("Simulated failure after receipt creation")

    with monkeypatch.context() as patch:
        patch.setattr(reminders, "emit_reminder", fail)
        assert (await _respond(calendar, sent)).status_code == 500
    async with session_scope() as db:
        for model in (Appointment, ActionProposal, GatewayOperation, ReminderSchedule):
            assert await db.scalar(select(model)) is None
        assert (await db.get(AppointmentSlot, calendar.slots[0].id)).reserved_by is None
        assert (await db.get(Suggestion, uuid.UUID(sent["id"]))).status == "offered"
        assert await db.scalar(select(ChatMessage).where(ChatMessage.origin == "action_result")) is None
    assert _ok(await _respond(calendar, sent))["offer"]["status"] == "booked"


@pytest.mark.parametrize("change", ["clinic", "version", "location"])
async def test_slot_rechecked_at_acceptance(calendar, change):
    sent = await _offer(calendar)
    async with session_scope() as db:
        slot = await db.get(AppointmentSlot, calendar.slots[0].id)
        if change == "clinic":
            slot.org_id = calendar.other.id
        elif change == "location":
            slot.location = "Another room"
        else:
            slot.version += 1
    assert _ok(await _respond(calendar, sent))["offer"]["status"] == "failed"
    async with session_scope() as db:
        assert await db.scalar(select(Appointment)) is None
        assert await db.scalar(select(ChatMessage).where(ChatMessage.origin == "action_result")) is None
        assert (await db.get(AppointmentSlot, calendar.slots[0].id)).reserved_by is None


@pytest.mark.parametrize("change", ["patient", "clinic", "reservation", "synthetic"])
async def test_old_appointment_and_reservation_rechecked(calendar, change):
    booked = _ok(await _approve(calendar, await _propose(calendar)))
    appointment_id = booked["result"]["appointment_id"]
    move = await _propose(calendar, "reschedule", appointment_id, 1)
    async with session_scope() as db:
        appointment = await db.get(Appointment, uuid.UUID(appointment_id))
        old = await db.get(AppointmentSlot, calendar.slots[0].id)
        if change == "patient":
            appointment.patient_id = calendar.second.id
        elif change == "clinic":
            old.org_id = calendar.other.id
        elif change == "synthetic":
            appointment.synthetic = True
        else:
            old.reserved_by = None
    assert _ok(await _approve(calendar, move))["status"] == "failed"
    async with session_scope() as db:
        assert (await db.get(AppointmentSlot, calendar.slots[1].id)).reserved_by is None
        assert (await db.get(AppointmentSlot, old.id)).reserved_by == old.reserved_by
        assert (await db.get(Appointment, appointment.id)).slot_id == old.id
        assert len((await db.scalars(select(ChatMessage).where(ChatMessage.origin == "action_result"))).all()) == 1


async def test_production_never_replays_an_unknown_mock_receipt(calendar, monkeypatch):
    proposal = await _propose(calendar)
    action_id = uuid.UUID(proposal["id"])
    async with session_scope() as db:
        action = await db.get(ActionProposal, action_id)
        action.status = "unknown"
        db.add(GatewayOperation(idempotency_key=action.idempotency_key, operation="book",
                                result={"ok": True, "code": "booked", "provider": "mock-scheduling"}))
    for provider in ("local", "disabled"):
        monkeypatch.setattr(get_settings(), "scheduling_provider", provider)
        assert (await scheduling.reconcile(action_id)).status == "unknown"
    async with session_scope() as db:
        assert await db.scalar(select(ChatMessage)) is None


def _command(calendar, start, end):
    return ["--clinic-id", str(calendar.clinic.id), "--clinician-id", str(calendar.staff.id),
            "--starts-at", start.isoformat(), "--ends-at", end.isoformat()]


async def test_operator_publish_serializes_overlaps_and_audits(calendar, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda: "Private room")
    start = calendar.start + timedelta(hours=2)
    end = start + timedelta(minutes=30)
    command = _command(calendar, start, end)
    results = await asyncio.gather(calendar_slots.run(command), calendar_slots.run(command))
    assert sorted(results) == [0, 1]
    output = capsys.readouterr()
    assert "overlaps" in output.err and "Private room" not in output.out + output.err
    result = json.loads(output.out)
    assert set(result) == {"clinic_id", "slot_id"} and result["clinic_id"] == str(calendar.clinic.id)
    async with session_scope() as db:
        slot = await db.get(AppointmentSlot, uuid.UUID(result["slot_id"]))
        assert slot.starts_at == start and slot.ends_at == end and slot.location == "Private room"
        event = await db.scalar(select(AuditEvent).where(AuditEvent.action == "calendar.publish_slot"))
        assert event.entity_id == slot.id and event.correlation_id == str(calendar.staff.id)
    assert await calendar_slots.run(_command(calendar, end, end + timedelta(minutes=20))) == 0
    assert await calendar_slots.run(_command(calendar, start - timedelta(minutes=10), start + timedelta(minutes=1))) == 1


async def test_operator_rejects_invalid_or_unapproved_publication(calendar, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda: "Room")
    start = calendar.start + timedelta(hours=2)
    end = start + timedelta(minutes=30)
    command = _command(calendar, start, end)
    for invalid in (
        _command(calendar, start.replace(tzinfo=None), end), _command(calendar, end, start),
        _command(calendar, start - timedelta(days=10), end), [*command[:-1], "2030-01-01T14:00+08:00"],
        [command[0], str(uuid.uuid4()), *command[2:]], [command[0], str(calendar.other.id), *command[2:]],
        [*command[:3], str(calendar.visitor.id), *command[4:]],
    ):
        assert await calendar_slots.run(invalid) == 1
    with monkeypatch.context() as patch:
        patch.delenv("SCHEDULING_PROVIDER")
        assert await calendar_slots.run(command) == 1
    async with session_scope() as db:
        db.add(PracticeWorkspace(org_id=calendar.clinic.id, patient_user_id=calendar.visitor.id,
                                 staff_user_id=calendar.staff.id, expires_at=end))
    assert await calendar_slots.run(command) == 1
    async with session_scope() as db:
        assert await db.scalar(select(AuditEvent).where(AuditEvent.action == "calendar.publish_slot")) is None
        assert len((await db.scalars(select(AppointmentSlot))).all()) == 3
