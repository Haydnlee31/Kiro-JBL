from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from kiro_api.ai.routing import provider_key
from kiro_api.auth import Actor, create_session
from kiro_api.config import get_settings
from kiro_api.core import append_event, set_state
from kiro_api.db import session_scope
from kiro_api.domain import (
    companion,
    delivery,
    drafts,
    insights,
    practice,
    reminders,
    scheduling,
    suggestions,
    transcripts,
)
from kiro_api.models import (
    Appointment,
    AppointmentSlot,
    Approval,
    Base,
    Call,
    ChatMessage,
    CheckIn,
    CompanionAlert,
    CompanionProfile,
    CompanionSession,
    CompanionTurn,
    Conversation,
    ConversationInsight,
    Draft,
    Event,
    Nudge,
    OutboxItem,
    Patient,
    PracticeWorkspace,
    Readback,
    ReminderSchedule,
    Suggestion,
    TranscriptSegment,
    Translation,
    User,
)
from kiro_api.retention import purge
from kiro_api.schemas import PracticeStart
from kiro_api.seed import reset_all
from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError
from test_call_robustness import _live_call, _use


async def _snapshot():
    async with session_scope() as db:
        return {
            table.name: (await db.execute(select(table).order_by(*table.primary_key))).all()
            for table in Base.metadata.sorted_tables
        }


async def test_expired_call_erases_all_caption_revisions_but_not_chat(login, drain, monkeypatch):
    monkeypatch.setattr(get_settings(), "readbacks_enabled", True)
    patient, nurse, conversation, call_id = await _live_call(login)
    _use({"Thursday at 3 pm": "星期四下午三点", "Friday at 3 pm": "星期五下午三点", "Hello": "你好"})
    segment_id = await transcripts.open_segment(call_id, uuid.UUID(nurse.me["id"]), "nurse", None, "en", "test")
    await transcripts.finalize_segment(segment_id, "Thursday at 3 pm")
    await transcripts.translate_segment(segment_id)
    async with session_scope() as db:
        segment = await db.get(TranscriptSegment, segment_id)
        assert await db.scalar(select(Readback.id).where(Readback.segment_id == segment_id))
    corrected = await nurse.patch(f"/v1/transcript-segments/{segment_id}", {
        "expected_revision": segment.revision, "text": "Friday at 3 pm", "reason": "Wrong day",
    })
    assert corrected.status_code == 200
    message = (await nurse.post(f"/v1/conversations/{conversation['id']}/messages", {"text": "Hello"})).json()
    await drain()
    assert (await patient.post(f"/v1/calls/{call_id}/end")).status_code == 200
    await drain()
    notes = await insights.regenerate(uuid.UUID(conversation["id"]), force=True)
    assert notes.source_counts["segments"] == 1
    assert await purge(days=1) == 0
    async with session_scope() as db:
        call = await db.get(Call, call_id)
        call.ended_at = datetime.now(UTC) - timedelta(days=2)
        draft = Draft(kind="summary", conversation_id=call.conversation_id, call_id=call_id, status="needs_review",
                      patient_id=uuid.UUID(patient.me["patient_id"]), created_by=uuid.UUID(nurse.me["id"]),
                      generator="mock", prompt_version="test", patient_language="zh", staff_text="For review",
                      evidence=[{"kind": "segment", "id": str(segment_id), "version": segment.revision,
                                 "label": "Transcript", "quote": "Friday at 3 pm"}])
        db.add(draft)
        await db.flush()
        draft.content_hash = drafts.compute_hash(draft)
        await drafts.emit_draft(db, draft)
        events = (await db.scalars(select(Event).where(Event.conversation_id == call.conversation_id))).all()
        removed = {event.id for event in events if event.type in ("readback.updated", "transcript.segment.updated")
                   or event.payload.get("source_kind") == "segment"}
        assert len([event for event in events if event.payload.get("source_kind") == "segment"]) >= 2
        assert any(event.type == "transcript.segment.updated" and event.audience == "staff" for event in events)
        chat_event = next(event for event in events if event.payload.get("source_id") == message["id"])
    before = await _snapshot()
    assert await purge(days=1, dry_run=True) == 1
    assert await _snapshot() == before
    assert await purge(days=1) == 1
    assert await purge(days=1) == 0
    async with session_scope() as db:
        assert not await db.get(TranscriptSegment, segment_id)
        assert not await db.scalar(select(Readback.id).where(Readback.segment_id == segment_id))
        assert not await db.scalar(select(Translation.id).where(Translation.source_id == segment_id))
        assert not await db.scalar(select(Event.id).where(Event.id.in_(removed)))
        assert await db.get(Event, chat_event.id)
        assert await db.get(ChatMessage, uuid.UUID(message["id"]))
        assert await db.scalar(select(Translation.id).where(Translation.source_id == uuid.UUID(message["id"])))
        assert await db.get(Call, call_id)
        stored = await db.get(Draft, draft.id)
        assert drafts.compute_hash(stored) == draft.content_hash
        assert stored.evidence[0]["quote"] is None and stored.staff_text == "For review"
        assert not await db.scalar(select(Event.id).where(Event.conversation_id == call.conversation_id,
                                                         Event.type.in_(("insights.updated", "draft.updated"))))
        cache = await db.scalar(select(ConversationInsight).where(ConversationInsight.conversation_id == call.conversation_id))
        assert cache.status == "empty" and not cache.summary and not cache.key_points and not cache.source_counts
        assert cache.revision > notes.revision
    regenerated = await insights.regenerate(call.conversation_id, force=True)
    assert regenerated.source_counts["segments"] == 0
    assert await purge(days=1) == 0
    async with session_scope() as db:
        assert (await db.get(ConversationInsight, cache.id)).status == "ready"


async def test_ordinary_companion_alert_history_keeps_status_not_quotes(login, drain):
    patient, nurse = await login("lin"), await login("aisha")
    await patient.patch("/v1/companion/profile", {"enabled": True, "acknowledge_ai": True})
    session_id = (await patient.post("/v1/companion/sessions", {"mode": "text"})).json()["session"]["id"]
    path = f"/v1/companion/sessions/{session_id}"
    quote = "I fell down and I can't get up."
    assert (await patient.post(path + "/messages", {"text": quote})).status_code == 200
    assert (await patient.post(path + "/end")).status_code == 200
    await drain()
    wellbeing = f"/v1/patients/{patient.me['patient_id']}/wellbeing"
    alert = (await nurse.get(wellbeing)).json()["alerts"][0]
    assert alert["quote"] == quote
    response = await nurse.post(f"/v1/companion-alerts/{alert['id']}/acknowledge", {"expected_version": alert["version"]})
    assert response.status_code == 200
    chat = {"source": "chat", "id": str(uuid.uuid4()), "quote": "Please call tomorrow"}
    async with session_scope() as db:
        session = await db.get(CompanionSession, uuid.UUID(session_id))
        session.ended_at = datetime.now(UTC) - timedelta(days=2)
        db.add(CheckIn(patient_id=session.patient_id, source_session_id=session.id, local_date=session.ended_at.date(), mood=3))
        turns = list(await db.scalars(select(CompanionTurn.id).where(CompanionTurn.session_id == session.id)))
        suggestion = Suggestion(conversation_id=session.conversation_id, patient_id=session.patient_id,
                                tool="book", trigger_source="companion", trigger_ref_id=uuid.UUID(alert["turn_id"]),
                                trigger_quote=quote, requested_by="patient", status="pending",
                                evidence=[chat, {"source": "companion", "id": alert["turn_id"], "quote": quote}])
        db.add(suggestion)
        await suggestions.emit_suggestion(db, suggestion)
    assert len(turns) >= 2
    assert await purge(days=1) == len(turns)
    async with session_scope() as db:
        assert not await db.scalar(select(CompanionTurn.id).where(CompanionTurn.session_id == session.id))
        assert await db.scalar(select(CheckIn.id).where(CheckIn.source_session_id == session.id))
        events = list(await db.scalars(select(Event).where(Event.conversation_id == session.conversation_id)))
        assert not any(event.payload.get("turn", {}).get("session_id") == session_id for event in events)
        assert not any(event.type in ("suggestion.updated", "insights.updated") for event in events)
        pending = await db.get(Suggestion, suggestion.id)
        assert pending.status == "pending" and pending.trigger_quote is None and pending.trigger_ref_id is None
        assert pending.evidence == [chat]
        alerts = [event for event in events if event.payload.get("alert", {}).get("id") == alert["id"]]
        assert {event.payload["alert"]["status"] for event in alerts} == {"open", "acknowledged"}
        for event in alerts:
            assert event.audience == "staff"
            assert event.payload["alert"]["quote"] is None and event.payload["alert"]["turn_id"] is None
        stored = await db.get(CompanionAlert, uuid.UUID(alert["id"]))
        assert stored.turn_id is None and stored.severity == "urgent" and stored.status == "acknowledged"
    assert (await nurse.get(wellbeing)).json()["alerts"][0]["quote"] is None


async def test_replay_cleanup_repairs_previous_purges_without_source_rows(login):
    patient = await login("lin")
    conversation = (await patient.get("/v1/conversations")).json()[0]
    conversation_id = uuid.UUID(conversation["id"])
    past = datetime.now(UTC) - timedelta(days=4)
    async with session_scope() as db:
        call = Call(conversation_id=conversation_id, caller_user_id=uuid.UUID(patient.me["id"]),
                    callee_user_id=uuid.UUID(conversation["assigned_staff"]["id"]), room_name="past",
                    patient_language="zh", status="ended", ended_at=past)
        suggestion = Suggestion(conversation_id=conversation_id, patient_id=uuid.UUID(patient.me["patient_id"]),
                                tool="book", trigger_source="call", requested_by="patient", status="dismissed",
                                closed_at=past, evidence=[{"quote": "patient words"}])
        db.add_all([call, suggestion])
        await db.flush()
        source_id = str(uuid.uuid4())
        await append_event(db, conversation_id, "transcript.segment.updated", {
            "segment": {"call_id": str(call.id), "id": source_id, "text": "patient words"},
        })
        await append_event(db, conversation_id, "translation.updated", {
            "source_kind": "segment", "source_id": source_id, "translation": {"text": "translated words"},
        })
        await append_event(db, conversation_id, "suggestion.updated", {
            "suggestion": {"id": str(suggestion.id), "trigger_quote": "patient words"},
        }, audience="staff")
    assert await purge(days=1) == 0
    async with session_scope() as db:
        assert not await db.scalar(select(Event.id).where(Event.conversation_id == conversation_id, Event.type.in_(
            ["transcript.segment.updated", "translation.updated", "suggestion.updated"],
        )))
        stored = await db.get(Suggestion, suggestion.id)
        assert stored.status == "dismissed" and stored.evidence == []


@pytest.fixture
async def practice_mode(monkeypatch, drain):
    await reset_all()
    async with session_scope() as db:
        await set_state(db, "clock", {"mode": "real"})
    monkeypatch.setattr(get_settings(), "app_env", "practice")
    yield
    await drain()


async def _workspace():
    async with session_scope() as db:
        workspace, nurse = await practice.create(db, PracticeStart(role="nurse"))
        await practice.pair(db, nurse)
        _, auth = await create_session(db, nurse, workspace.expires_at)
        actor = Actor(nurse, auth)
        conversation = await db.scalar(select(Conversation).where(Conversation.org_id == workspace.org_id))
        appointment = await db.scalar(select(Appointment).where(Appointment.patient_id == conversation.patient_id))
        tomorrow = datetime.now(ZoneInfo(appointment.timezone)).date() + timedelta(days=1)
        schedule = await reminders.create_schedule(db, actor, conversation, "appointment", appointment.id,
                                                   ["10:00"], tomorrow, tomorrow)
        await reminders.approve_schedule(db, actor, schedule.id, schedule.revision, schedule.content_hash)
        return workspace, actor, conversation, schedule


async def _expire(workspace):
    async with session_scope() as db:
        stored = await db.get(PracticeWorkspace, workspace.org_id)
        stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)


async def test_practice_purge_deletes_whole_tenant_and_preserves_active_tenant(practice_mode):
    active, _, conversation, _ = await _workspace()
    baseline = await _snapshot()
    expired, nurse, previous, schedule = await _workspace()
    async with session_scope() as db:
        slot = await db.scalar(select(AppointmentSlot).where(
            AppointmentSlot.org_id == expired.org_id, AppointmentSlot.reserved_by.is_(None),
        ))
        action = await scheduling.create_action(db, nurse, previous, "book", None, slot.id, None, "Agreed")
        await set_state(db, provider_key(expired.org_id), {"provider": "gemini"})
        due = await db.get(ReminderSchedule, schedule.id)
        due.next_due_at = datetime.now(UTC) - timedelta(seconds=30)
    assert (await scheduling.approve_and_execute(nurse, action.id, action.version)).status == "succeeded"
    assert await reminders.tick() == 1
    assert await delivery.dispatch_pending() == 1
    await _expire(expired)
    before = await _snapshot()
    assert await purge(dry_run=True) == 1
    assert await _snapshot() == before
    async with session_scope() as db:
        await db.get(PracticeWorkspace, expired.org_id, with_for_update=True)
        assert await purge() == 0
    assert sum(await asyncio.gather(purge(), purge())) == 1
    assert await _snapshot() == baseline
    async with session_scope() as db:
        assert await db.get(PracticeWorkspace, active.org_id)
    for statement in (delete(ChatMessage).where(ChatMessage.conversation_id == conversation.id),
                      delete(Approval).where(Approval.reviewer_id == active.staff_user_id)):
        with pytest.raises(DBAPIError, match="immutable record"):
            async with session_scope() as db:
                await db.execute(statement)


async def test_practice_purge_rejects_wrong_mode_or_untrusted_ownership(practice_mode, monkeypatch):
    workspace, _, conversation, _ = await _workspace()
    await _expire(workspace)
    before = await _snapshot()
    for environment in ("development", "production"):
        monkeypatch.setattr(get_settings(), "app_env", environment)
        assert await purge() == 0
        assert await _snapshot() == before
    monkeypatch.setattr(get_settings(), "app_env", "practice")
    async with session_scope() as db:
        nurse = await db.get(User, workspace.staff_user_id)
        nurse.password_hash = "not-a-practice-password"
    assert await purge() == 0
    async with session_scope() as db:
        patient = await db.get(Patient, conversation.patient_id)
        patient.synthetic = False
    before = await _snapshot()
    with pytest.raises(RuntimeError, match="Practice cannot use"):
        await purge()
    assert await _snapshot() == before


async def test_practice_jobs_ignore_expired_tenant_including_queued_work(practice_mode, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "companion_quiet_start", "00:00")
    monkeypatch.setattr(settings, "companion_quiet_end", "00:00")
    expired, _, previous, first = await _workspace()
    active, _, current, second = await _workspace()
    moment = datetime.now(UTC)
    today = moment.astimezone(ZoneInfo(settings.app_timezone)).date()
    async with session_scope() as db:
        for workspace, conversation, schedule in ((expired, previous, first), (active, current, second)):
            patient_id = conversation.patient_id
            db.add(CompanionProfile(patient_id=patient_id, enabled=True, checkin_time="00:00"))
            db.add_all(CheckIn(patient_id=patient_id, local_date=today - timedelta(days=age), mood=1)
                       for age in (1, 2, 3))
            db.add(CompanionSession(patient_id=patient_id, user_id=workspace.patient_user_id,
                                    conversation_id=conversation.id, room_name=str(workspace.org_id), mode="text",
                                    language="en", last_activity_at=moment - timedelta(hours=1)))
            due = await db.get(ReminderSchedule, schedule.id)
            due.next_due_at = moment - timedelta(seconds=30)
    assert await reminders.tick() == 2
    await _expire(expired)
    async with session_scope() as db:
        queued = await db.scalar(select(OutboxItem.id).where(OutboxItem.conversation_id == previous.id))
        due = await db.get(ReminderSchedule, first.id)
        due.next_due_at = moment - timedelta(seconds=10)
    assert await reminders.tick() == 0
    assert await delivery.dispatch_one(queued) is None
    assert await delivery.dispatch_pending(limit=1) == 1
    assert await companion.companion_tick() == {"nudges": 1, "trend_alerts": 1, "expired": 1}
    async with session_scope() as db:
        assert (await db.get(OutboxItem, queued)).attempts == 0
        assert await db.scalar(select(Nudge.patient_id)) == current.patient_id
        assert await db.scalar(select(CompanionAlert.patient_id)) == current.patient_id
        assert await db.scalar(select(CompanionSession.patient_id).where(CompanionSession.status == "active")) == previous.patient_id
    assert await purge() == 1
