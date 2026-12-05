"""Kiro Companion: an opt-in AI companion the PATIENT chooses to talk to (voice or text).

Boundaries (Amendment A):
- Separate channel. The human nurse line is unchanged: no AI ever answers a call to the nurse.
- Kiro never calls or messages first. It may only leave an in-app nudge (app-authored text, quiet hours respected).
- Every patient turn is screened by deterministic rules BEFORE the model; a hit gets a fixed reply + urgent alert.
- Every model reply is guarded AFTER the model; medication advice beyond approved clinic text is replaced.
- Check-in values are patient-reported and machine-extracted until the patient confirms them on screen.
- Staff see check-ins, alerts (with the patient's exact words) and transcripts; the patient is told this up front.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai.adapters import AIUnavailable
from ..ai.companion import CHECKIN_FIELDS, BrainResult, clean_spoken, companion_brain
from ..ai.safety import (
    action_claim,
    admin_reply,
    guard_reply,
    guarded_reply,
    relay_claim,
    safety_reply,
    screen_patient_text,
)
from ..auth import Actor
from ..ai.voice import companion_voice
from ..config import Settings, get_settings
from ..core import AppError, append_event, audit, conflict, now
from ..db import session_scope
from ..languages import text_language
from ..schemas import CompanionVoiceInfo
from ..models import (
    Appointment,
    CheckIn,
    CompanionAlert,
    CompanionMemory,
    CompanionProfile,
    CompanionSession,
    CompanionTurn,
    Conversation,
    Nudge,
    Patient,
    PatientRecordFact,
    ReminderSchedule,
)
from ..serial import alert_out, checkin_out, nudge_out, session_out, turn_out
from . import family_sessions as family

log = logging.getLogger("kiro.companion")

MAX_MEMORIES = 50
IDLE_TIMEOUT_MIN = 20
URGENT_KIND = {"self_harm": "self_harm", "medical_emergency": "medical_emergency", "fall": "fall",
               "medication_problem": "medication_problem"}


def first_name(display_name: str) -> str:
    """How Kiro addresses the patient: the display name as given (e.g. "Mdm Lin"); legacy demo prefixes removed."""
    return display_name.replace("Demo Patient ", "").replace("(demo)", "").strip() or display_name


def zh(lang: str) -> bool:
    return lang.startswith("zh")


async def local_now(db: AsyncSession, patient: Patient) -> datetime:
    return (await now(db)).astimezone(ZoneInfo(patient.timezone))


# ---------------------------------------------------------------- profile


async def get_profile(db: AsyncSession, patient_id: uuid.UUID, lock: bool = False) -> CompanionProfile:
    q = select(CompanionProfile).where(CompanionProfile.patient_id == patient_id)
    if lock:
        q = q.with_for_update()
    p = (await db.execute(q)).scalar_one_or_none()
    if p is None:
        await db.execute(pg_insert(CompanionProfile).values(
            patient_id=patient_id, enabled=False, checkin_time="09:30", nudges_enabled=True, memory_enabled=False,
            version=1).on_conflict_do_nothing())
        p = (await db.execute(q)).scalar_one()
    return p


async def conversation_for(db: AsyncSession, patient_id: uuid.UUID) -> Conversation:
    return (await db.execute(select(Conversation).where(Conversation.patient_id == patient_id)
                             .order_by(Conversation.created_at).limit(1))).scalar_one()


# ---------------------------------------------------------------- events


async def emit_session(db: AsyncSession, s: CompanionSession) -> None:
    await append_event(db, s.conversation_id, "companion.session.updated",
                       {"session": session_out(s).model_dump(mode="json")})


async def emit_turn(db: AsyncSession, s: CompanionSession, t: CompanionTurn) -> None:
    await append_event(db, s.conversation_id, "companion.turn", {"turn": turn_out(t).model_dump(mode="json")})


async def emit_checkin(db: AsyncSession, conv_id: uuid.UUID, c: CheckIn) -> None:
    # Patient-safe version for everyone, then the staff version with machine highlights (same version, later seq).
    await append_event(db, conv_id, "checkin.updated", {"checkin": checkin_out(c).model_dump(mode="json")})
    if c.highlights:
        await append_event(db, conv_id, "checkin.updated",
                           {"checkin": checkin_out(c, staff_view=True).model_dump(mode="json")}, audience="staff")


async def emit_alert(db: AsyncSession, a: CompanionAlert) -> None:
    quote = None
    if a.turn_id:
        t = await db.get(CompanionTurn, a.turn_id)
        quote = t.text if t else None
    await append_event(db, a.conversation_id, "companion.alert.updated",
                       {"alert": alert_out(a, quote).model_dump(mode="json")}, audience="staff")


async def raise_alert(db: AsyncSession, *, patient_id: uuid.UUID, conversation_id: uuid.UUID, kind: str,
                      severity: str, source: str, detail: str, dedup_key: str, session_id: uuid.UUID | None = None,
                      turn_id: uuid.UUID | None = None) -> CompanionAlert | None:
    """Idempotent by dedup_key. Returns the new alert, or None if it already existed."""
    row = (await db.execute(pg_insert(CompanionAlert).values(
        id=uuid.uuid4(), patient_id=patient_id, conversation_id=conversation_id, session_id=session_id,
        turn_id=turn_id, kind=kind, severity=severity, source=source, detail=detail[:500], status="open",
        dedup_key=dedup_key, created_at=await now(db), version=1,
    ).on_conflict_do_nothing(index_elements=["dedup_key"]).returning(CompanionAlert.id))).scalar_one_or_none()
    if row is None:
        return None
    a = await db.get(CompanionAlert, row)
    await emit_alert(db, a)
    return a


# ---------------------------------------------------------------- check-ins & streak


async def today_checkin(db: AsyncSession, patient: Patient, lock: bool = False) -> CheckIn | None:
    d = (await local_now(db, patient)).date()
    q = select(CheckIn).where(CheckIn.patient_id == patient.id, CheckIn.local_date == d)
    if lock:
        q = q.with_for_update()
    return (await db.execute(q)).scalar_one_or_none()


def _has_content(c: CheckIn) -> bool:
    return c.status == "confirmed" or any(getattr(c, f) is not None for f in CHECKIN_FIELDS)


async def streak_days(db: AsyncSession, patient: Patient) -> int:
    today = (await local_now(db, patient)).date()
    rows = (await db.execute(select(CheckIn).where(CheckIn.patient_id == patient.id,
                                                   CheckIn.local_date >= today - timedelta(days=60))
                             .order_by(CheckIn.local_date.desc()))).scalars().all()
    days = {c.local_date for c in rows if _has_content(c)}
    d = today if today in days else today - timedelta(days=1)
    n = 0
    while d in days:
        n += 1
        d -= timedelta(days=1)
    return n


async def merge_checkin(db: AsyncSession, patient: Patient, conv_id: uuid.UUID, session_id: uuid.UUID,
                        values: dict, highlights: list[str]) -> CheckIn | None:
    values = {k: v for k, v in values.items() if k in CHECKIN_FIELDS and v is not None}
    if not values and not highlights:
        return None
    d = (await local_now(db, patient)).date()
    await db.execute(pg_insert(CheckIn).values(
        id=uuid.uuid4(), patient_id=patient.id, local_date=d, highlights=[], status="in_progress",
        source_session_id=session_id, version=1, updated_at=await now(db),
    ).on_conflict_do_nothing(index_elements=["patient_id", "local_date"]))
    c = (await db.execute(select(CheckIn).where(CheckIn.patient_id == patient.id, CheckIn.local_date == d)
                          .with_for_update())).scalar_one()
    changed = False
    for k, v in values.items():
        # Patient-confirmed values win over later machine extraction.
        if c.status == "confirmed" and getattr(c, k) is not None:
            continue
        if getattr(c, k) != v:
            setattr(c, k, v)
            changed = True
    if highlights:
        merged = list(dict.fromkeys([*(c.highlights or []), *highlights]))[-6:]
        if merged != (c.highlights or []):
            c.highlights = merged
            changed = True
    if not changed:
        return c
    c.version += 1
    await db.flush()
    await emit_checkin(db, conv_id, c)
    return c


async def confirm_checkin(db: AsyncSession, actor: Actor, checkin_id: uuid.UUID, values: dict,
                          expected_version: int) -> CheckIn:
    c = (await db.execute(select(CheckIn).where(CheckIn.id == checkin_id).with_for_update())).scalar_one_or_none()
    if c is None or actor.role != "patient" or c.patient_id != actor.user.patient_id:
        from ..core import not_found
        raise not_found("checkin")
    if c.version != expected_version:
        raise conflict("version_conflict", "Your check-in changed. Please review it again.",
                       {"current_version": c.version})
    for k in CHECKIN_FIELDS:
        if values.get(k) is not None:
            setattr(c, k, values[k])
    c.status = "confirmed"
    c.confirmed_at = await now(db)
    # Later machine extractions can fill previously empty fields in the clinical row. Family
    # views only read the values the patient actually saw at this version and confirmed.
    c.confirmed_values = {k: getattr(c, k) for k in CHECKIN_FIELDS}
    c.version += 1
    await db.flush()
    conv = await conversation_for(db, c.patient_id)
    await emit_checkin(db, conv.id, c)
    from .family import notify_shared_category
    await notify_shared_category(db, c.patient_id, "checkins")
    await audit(db, actor.id, "checkin.confirm", "checkin", c.id, entity_version=c.version)
    return c


# ---------------------------------------------------------------- sessions


def standard_voice_info(language: str, settings: Settings) -> CompanionVoiceInfo:
    """Describe the same route used to start or resume a standard Kiro voice session."""
    def unavailable(detail: str) -> CompanionVoiceInfo:
        return CompanionVoiceInfo(available=False, provider_label=None, detail=detail)

    if not settings.media_configured:
        return unavailable("Voice is not configured on this server; text chat works.")
    if settings.ai_mode == "mock":
        return CompanionVoiceInfo(available=True, provider_label=None, detail="Kiro replies in text here.")
    voice = companion_voice(settings, language)
    if voice is None:
        return unavailable("No Gemini voice is configured for this language. You can use text chat.")
    return CompanionVoiceInfo(
        available=True,
        provider_label=voice.label,
        output_language=text_language(language),
        detail=f"Kiro speaks with an AI voice ({voice.label}).",
    )


def _reply_language(sess: CompanionSession) -> str:
    return text_language(sess.language)


_REPLY_LANGUAGES = {
    "en": "English (Singapore)",
    "ms": "Malay (Singapore usage)",
    "zh": "Simplified Chinese (Mandarin, Singapore usage)",
}


def _greeting(lang: str, name: str, hour: int) -> str:
    if lang == "ms":
        return f"Salam sejahtera, {name}. Saya Kiro, teman sembang AI anda. Apa khabar hari ini?"
    if zh(lang):
        part = "早上好" if hour < 12 else "下午好" if hour < 18 else "晚上好"
        return f"{part}呀，{name}！我是Kiro，陪您聊天的人工智能伙伴，不是护士哦。今天过得怎么样呀？"
    part = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
    return f"{part}, {name}! It's Kiro, your AI companion. I'm not a nurse, just here for a chat. How's your day going?"


async def _add_turn(db: AsyncSession, sess: CompanionSession, role: str, text: str, source: str, kind: str = "chat",
                    *, language: str | None = None, **kw) -> CompanionTurn:
    seq = sess.next_seq
    sess.next_seq += 1
    t = CompanionTurn(id=uuid.uuid4(), session_id=sess.id, seq=seq, role=role, text=text, language=language or sess.language,
                      source=source, kind=kind, created_at=await now(db), **kw)
    db.add(t)
    sess.last_activity_at = t.created_at
    await db.flush()
    await emit_turn(db, sess, t)
    return t


async def start_session(db: AsyncSession, actor: Actor, mode: str, *,
                        family_agent_id: uuid.UUID | None = None, acknowledge_ai: bool = False,
                        use_family_voice: bool = False, expected_link_version: int | None = None,
                        expected_agent_version: int | None = None) -> tuple[CompanionSession, list[CompanionTurn]]:
    s = get_settings()
    if actor.role != "patient":
        from ..core import not_found
        raise not_found()
    if not s.companion_enabled:
        raise AppError(503, "companion_unavailable", "Kiro Companion is turned off on this server.")
    # A lock on an existing patient serializes even the first two concurrent starts, where
    # there is no active session row yet. Keep the one-active-per-patient database constraint.
    patient = (await db.execute(select(Patient).where(Patient.id == actor.user.patient_id)
                                .with_for_update())).scalar_one()
    from .calls import OPEN_STATES
    from ..models import Call
    human_call = await db.scalar(
        select(Call.id).join(Conversation, Conversation.id == Call.conversation_id)
        .where(Conversation.patient_id == patient.id, Call.status.in_(OPEN_STATES)).limit(1)
    )
    if human_call:
        raise conflict("human_call_in_progress", "Finish the nurse call before starting an AI chat.")
    link = agent = None
    caregiver_name = ""
    if family_agent_id is not None:
        link, agent, caregiver_name = await family.selected_agent(db, patient.id, family_agent_id)
        if (expected_link_version, expected_agent_version) != (link.version, agent.version):
            raise conflict("family_disclosure_changed", "The family companion settings changed. Review them again.")
        if not acknowledge_ai:
            raise AppError(422, "acknowledgement_required", "Please confirm you understand this is an AI companion.")
        if mode == "voice" and (not use_family_voice or not agent.patient_voice_consent):
            raise conflict("family_voice_consent_required", "Choose text chat or allow this family voice first.")
    else:
        profile = await get_profile(db, patient.id)
        if not profile.enabled:
            raise conflict("companion_not_enabled", "Turn on Kiro Companion first.")
    voice_unavailable = False
    if agent is not None and mode == "voice":
        from ..ai.inworld import family_voice
        if (patient.preferred_language == "ms" or not family.voice_permitted(agent) or not s.media_configured or not s.live_ai_configured
                or family_voice(agent.provider_voice_id, s) is None):
            mode, voice_unavailable = "text", True
    existing = (await db.execute(select(CompanionSession).where(CompanionSession.patient_id == patient.id,
                                                                CompanionSession.status == "active")
                                 .with_for_update())).scalar_one_or_none()
    if existing is not None:
        if (existing.user_id != actor.id or existing.family_agent_id != family_agent_id
            or (agent is not None and (existing.family_link_id != link.id or existing.caregiver_id != link.caregiver_id
                or existing.mode != mode or (mode == "voice" and existing.family_voice_version != agent.voice_version)))):
            raise conflict("different_companion_active", "Finish your current conversation before starting this one.")
        turns = (await db.execute(select(CompanionTurn).where(CompanionTurn.session_id == existing.id)
                                  .order_by(CompanionTurn.seq))).scalars().all()
        return existing, list(turns)
    conv = await conversation_for(db, patient.id)
    lang = text_language(patient.preferred_language)
    if agent is None and mode == "voice" and not standard_voice_info(lang, s).available:
        mode, voice_unavailable = "text", True
    sid = uuid.uuid4()
    sess = CompanionSession(
        id=sid, patient_id=patient.id, conversation_id=conv.id, user_id=actor.id, mode=mode, status="active",
        family_link_id=link.id if link else None, family_agent_id=family_agent_id,
        caregiver_id=link.caregiver_id if link else None,
        family_grants={k: link.grant_epochs[k] for k, yes in link.grants.items() if yes and k in link.grant_epochs} if link else {},
        family_voice_version=agent.voice_version if agent and mode == "voice" else None,
        room_name=f"companion-{sid}", language=lang,
        voice_status="starting" if mode == "voice" else ("unavailable" if voice_unavailable else "off"),
        activity="idle", next_seq=1, started_at=await now(db), last_activity_at=await now(db), version=1,
    )
    db.add(sess)
    await db.flush()
    # Opening a session counts as answering today's nudge.
    if agent is None:
        for n in (await db.execute(select(Nudge).where(Nudge.patient_id == patient.id, Nudge.opened_at.is_(None),
                                                       Nudge.dismissed_at.is_(None)))).scalars():
            n.opened_at = await now(db)
    hour = (await local_now(db, patient)).hour
    written = _reply_language(sess)
    greeting = _greeting(written, first_name(patient.display_name), hour)
    if agent:
        if lang == "ms":
            greeting = f"Saya teman AI yang dicipta oleh {caregiver_name}. Kita berbual melalui teks. Apa khabar?"
        elif mode == "voice":
            greeting = (f"我是使用{caregiver_name}声音的人工智能伙伴。今天过得怎么样？" if zh(lang) else
                        f"I’m an AI companion using {caregiver_name}’s voice. How is your day going?")
        else:
            greeting = (f"我是{caregiver_name}创建的人工智能伙伴。我们正在文字聊天。今天过得怎么样？" if zh(lang) else
                        f"I’m an AI companion created by {caregiver_name}. We’re chatting by text. How is your day going?")
    opener = await _add_turn(db, sess, "kiro", greeting, "system", "opener", language=written, generator="app")
    await emit_session(db, sess)
    await audit(db, actor.id, "companion.start", "companion_session", sess.id)
    return sess, [opener]


def _retire_companion_room(db: AsyncSession, room_name: str) -> None:
    # NOTIFY from emit_session wakes the supervisor. Retire the room even if that worker
    # is offline. A rolled-back transaction must leave the current participants connected.
    from ..routers.calls import _delete_room
    from ..tasks import spawn

    rooms = db.info.setdefault("retire_companion_rooms", set())
    if not rooms:
        event.listen(db.sync_session, "after_rollback", lambda _: rooms.clear(), once=True)

        def close_rooms(_session):
            for room in tuple(rooms):
                spawn(_delete_room(room, grace_s=0))
            rooms.clear()

        event.listen(db.sync_session, "after_commit", close_rooms, once=True)
    rooms.add(room_name)


async def end_session(db: AsyncSession, sess: CompanionSession, reason: str) -> CompanionSession:
    if sess.status == "ended":
        return sess
    sess.status, sess.end_reason, sess.ended_at = "ended", reason, await now(db)
    sess.activity, sess.voice_status = "idle", "off"
    sess.version += 1
    await db.flush()
    await emit_session(db, sess)
    if sess.family_link_id:
        from .family import notify_family
        await notify_family(db, sess.family_link_id, patient_only=True)
    if sess.mode == "voice" and (sess.family_agent_id or reason == "human_call"):
        _retire_companion_room(db, sess.room_name)
    return sess


async def handoff_to_human(db: AsyncSession, patient_id: uuid.UUID) -> None:
    # Called while holding the same patient lock as start_session. A second device cannot
    # reopen the companion between ending this session and committing the human call.
    sess = await db.scalar(select(CompanionSession).where(
        CompanionSession.patient_id == patient_id, CompanionSession.status == "active").with_for_update())
    if sess:
        await end_session(db, sess, "human_call")


async def end_family_sessions(db: AsyncSession, *, reason: str, link_id: uuid.UUID | None = None,
                              agent_id: uuid.UUID | None = None, voice_only: bool = False) -> None:
    if link_id is None and agent_id is None:
        raise ValueError("A family link or agent is required.")
    q = select(CompanionSession).where(CompanionSession.family_agent_id.is_not(None),
                                      CompanionSession.status == "active")
    if link_id is not None:
        q = q.where(CompanionSession.family_link_id == link_id)
    if agent_id is not None:
        q = q.where(CompanionSession.family_agent_id == agent_id)
    if voice_only:
        q = q.where(CompanionSession.mode == "voice")
    for sess in (await db.execute(q.with_for_update())).scalars():
        await end_session(db, sess, reason)


async def permitted_turn(db: AsyncSession, sess: CompanionSession | None, source: str) -> bool:
    if sess is None or sess.status != "active":
        return False
    if sess.family_agent_id is None:
        return True
    if source == "voice" and sess.mode != "voice":
        return False
    return await family.active_agent(db, sess.id, voice=sess.mode == "voice") is not None


async def family_voice_unavailable(session_id: uuid.UUID) -> None:
    """On a synthesis/recognition failure, close the microphone path and let the patient type."""
    async with session_scope() as db:
        sess = (await db.execute(select(CompanionSession).where(CompanionSession.id == session_id)
                                 .with_for_update())).scalar_one_or_none()
        if not sess or not sess.family_agent_id or sess.status != "active" or sess.mode != "voice":
            return
        sess.mode, sess.voice_status, sess.activity = "text", "unavailable", "idle"
        sess.version += 1
        await db.flush()
        await emit_session(db, sess)
        _retire_companion_room(db, sess.room_name)


async def set_activity(session_id: uuid.UUID, activity: str | None = None, voice_status: str | None = None) -> None:
    async with session_scope() as db:
        sess = (await db.execute(select(CompanionSession).where(CompanionSession.id == session_id)
                                 .with_for_update())).scalar_one_or_none()
        if sess is None or sess.status != "active":
            return
        changed = False
        if activity and sess.activity != activity:
            sess.activity, changed = activity, True
        if voice_status and sess.voice_status != voice_status:
            sess.voice_status, changed = voice_status, True
        if changed:
            sess.version += 1
            await db.flush()
            await emit_session(db, sess)


# ---------------------------------------------------------------- the turn pipeline


async def _approved_texts(db: AsyncSession, patient: Patient) -> list[str]:
    out: list[str] = []
    for r in (await db.execute(select(ReminderSchedule).where(ReminderSchedule.patient_id == patient.id,
                                                              ReminderSchedule.status == "approved"))).scalars():
        out += [r.patient_text, r.staff_text]
    for f in (await db.execute(select(PatientRecordFact).where(
            PatientRecordFact.patient_id == patient.id, PatientRecordFact.status == "active",
            PatientRecordFact.fact_type == "medication_instruction",
            PatientRecordFact.provenance == "clinician_recorded"))).scalars():
        out.append(f"{f.title}: {f.content}")
        if f.content_patient_language:
            out.append(f.content_patient_language)
    return out


async def _context(db: AsyncSession, sess: CompanionSession, patient: Patient, text: str,
                   reply_language: str, current_persisted: bool = True, interrupted_turn_ids: frozenset = frozenset()) -> dict:
    # A family's AI reply can later be shared as a transcript. Its prompt therefore contains
    # this session's turns only, never patient-wide clinical records, Kiro memories or other
    # companions' check-ins. The standard clinical companion keeps its existing context.
    standard = sess.family_agent_id is None
    profile = await get_profile(db, patient.id) if standard else None
    c = await today_checkin(db, patient) if standard else None
    turns = (await db.execute(select(CompanionTurn).where(CompanionTurn.session_id == sess.id)
                              .order_by(CompanionTurn.seq.desc()).limit(13 if current_persisted else 12))).scalars().all()
    recent = [{"role": t.role, "text": t.text, **({"interrupted": True} if t.id in interrupted_turn_ids else {})}
              for t in reversed(turns)]
    if current_persisted:
        recent = recent[:-1]  # last one is this patient turn
    ln = await local_now(db, patient)
    appt = (await db.execute(select(Appointment).where(Appointment.patient_id == patient.id,
                                                       Appointment.status == "booked",
                                                       Appointment.starts_at > await now(db))
                             .order_by(Appointment.starts_at).limit(1))).scalar_one_or_none() if standard else None
    memories = []
    if profile and profile.memory_enabled:
        memories = [m.text for m in (await db.execute(select(CompanionMemory).where(
            CompanionMemory.patient_id == patient.id).order_by(CompanionMemory.created_at.desc()).limit(20))).scalars()]
    approved = await _approved_texts(db, patient) if standard else []
    return {
        "reply_language": _REPLY_LANGUAGES.get(reply_language, _REPLY_LANGUAGES["en"]),
        "patient_first_name": first_name(patient.display_name),
        "local_time": ln.strftime("%A %H:%M"),
        "checkin_so_far": {f: getattr(c, f) if c else None for f in CHECKIN_FIELDS},
        "approved_medication_instructions": [a for a in approved if a][:6],
        "next_appointment": (f"{appt.kind}, {appt.starts_at.astimezone(ZoneInfo(appt.timezone)).strftime('%A %d %B, %H:%M')}"
                             f" at {appt.location}") if appt else None,
        "memory_enabled": bool(profile and profile.memory_enabled),
        "memories": memories,
        "recent_turns": recent,
        "patient_said": text,
    }


def _unavailable_reply(lang: str) -> str:
    if lang == "ms":
        return 'Sambungan terganggu. Tekan "Call nurse" untuk bercakap dengan jururawat.'
    return ("抱歉，我现在有点连接问题，暂时无法回应。您的护士仍然可以联系，请按“呼叫护士”。"
            if zh(lang) else
            "Sorry, I'm having trouble connecting right now. Your nurse is still there for you: tap \"Call nurse\".")


async def patient_says(session_id: uuid.UUID, text: str, source: str, *,
                       commit_gate: Callable[[str], Awaitable[bool]] | None = None,
                       interrupted_turn_ids: Iterable[uuid.UUID] = (),
                       ) -> tuple[CompanionTurn, CompanionTurn, CompanionSession, CheckIn | None] | None:
    """Run one patient turn. Returns None if the session is not active. Safe to call from the API or the worker.

    Voice turn-taking (worker): with `commit_gate`, the reply is prepared speculatively and NOTHING is persisted
    until `await commit_gate(reply_text)` returns True (the patient really finished their turn). If it returns False
    (the patient resumed speaking) the call returns None without side effects, and the worker retries with the merged
    text. `interrupted_turn_ids` are Kiro turns the patient talked over (the model is told they were not heard)."""
    s = get_settings()
    text = text.strip()[:1000]
    if not text:
        return None
    # 1) record the patient's words and screen them deterministically
    async with session_scope() as db:
        sess = (await db.execute(select(CompanionSession).where(CompanionSession.id == session_id)
                                 .with_for_update())).scalar_one_or_none()
        if not await permitted_turn(db, sess, source):
            return None
        patient = await db.get(Patient, sess.patient_id)
        pturn_id = None
        if commit_gate is None:
            patient_language = text_language(sess.language) if source == "text" else sess.language
            pturn_id = (await _add_turn(db, sess, "patient", text, source, language=patient_language)).id
        reply_language = text_language(sess.language) if source == "text" else _reply_language(sess)
        hit = screen_patient_text(text)
        if hit is None:
            if commit_gate is None:
                sess.activity = "thinking"
                sess.version += 1
                await db.flush()
                await emit_session(db, sess)
            ctx = await _context(db, sess, patient, text, reply_language, current_persisted=commit_gate is None,
                                 interrupted_turn_ids=frozenset(interrupted_turn_ids))
        lang, conv_id, pid = sess.language, sess.conversation_id, patient.id
        is_family = sess.family_agent_id is not None
    # 2) model (only when the rules did not fire)
    result: BrainResult | None = None
    kind, risk_level, risk_cat, reply, generator = "chat", "none", None, "", None
    if hit is not None:
        kind, risk_level, risk_cat, reply, generator = "safety", "urgent", hit.category, safety_reply(hit.category, lang, s), "rule"
    else:
        brain = companion_brain()
        try:
            result = await asyncio.wait_for(brain.respond(ctx), s.ai_timeout_s)
            reply, generator = clean_spoken(result.reply), result.generator
        except (AIUnavailable, TimeoutError) as e:
            log.warning("companion brain unavailable: %s", type(e).__name__)
            kind, reply, generator = "unavailable", _unavailable_reply(lang), "app"
        if result is not None:
            if result.end_conversation:
                kind = "closing"
            if result.risk_level == "urgent":
                cat = result.risk_category if result.risk_category in URGENT_KIND else "medical_emergency"
                kind, risk_level, risk_cat, reply, generator = "safety", "urgent", cat, safety_reply(cat, lang, s), "rule"
            elif result.risk_level == "review":
                risk_level, risk_cat = "review", result.risk_category
            if kind not in ("safety",):
                approved = []
                if not is_family:
                    async with session_scope() as db:
                        approved = await _approved_texts(db, await db.get(Patient, pid))
                violation = guard_reply(reply, approved)
                if violation:
                    kind, reply, generator = "guarded", guarded_reply(lang), f"guard:{violation}"
                    risk_level = "review" if risk_level == "none" else risk_level
                    risk_cat = risk_cat or "medication_question"
                elif action_claim(reply):
                    # Kiro claimed (or offered) an action it cannot take: replace, and make the nurse aware.
                    kind, reply, generator = "guarded", admin_reply(lang), "guard:action_claim"
                    result.wants_nurse = True
                elif relay_claim(reply) and not result.wants_nurse:
                    result.wants_nurse = True  # "I'll let your nurse know" must be true: raise the alert
    if not reply:
        kind, reply, generator = "unavailable", _unavailable_reply(lang), "app"
    suggest_nurse = risk_level == "urgent" or kind == "guarded" or bool(result and result.wants_nurse)
    if commit_gate is not None and not await commit_gate(reply):
        return None  # the patient kept talking: discard this speculative reply, nothing was persisted
    # 3) persist reply, alerts, check-in, memories
    async with session_scope() as db:
        sess = (await db.execute(select(CompanionSession).where(CompanionSession.id == session_id)
                                 .with_for_update())).scalar_one()
        if not await permitted_turn(db, sess, source):
            return None  # consent/session could have ended while a typed or voice reply was prepared
        patient = await db.get(Patient, pid)
        if pturn_id is None:
            patient_language = text_language(sess.language) if source == "text" else sess.language
            pturn_id = (await _add_turn(db, sess, "patient", text, source, language=patient_language)).id
        spoken = text_language(lang) if kind in ("safety", "guarded", "unavailable") else reply_language
        kturn = await _add_turn(db, sess, "kiro", reply, "system", kind, language=spoken,
                                generator=generator, risk_level=risk_level, risk_category=risk_cat,
                                suggest_nurse=suggest_nurse)
        # The patient's own turn carries the risk too (staff timeline).
        pt = await db.get(CompanionTurn, pturn_id)
        pt.risk_level, pt.risk_category = risk_level, risk_cat
        if risk_level == "urgent":
            sess.escalated = True
            await raise_alert(db, patient_id=pid, conversation_id=conv_id, kind=risk_cat or "urgent", severity="urgent",
                              source="rule" if hit is not None else "model",
                              detail=_alert_detail(risk_cat, hit is not None, result),
                              dedup_key=f"turn:{pturn_id}", session_id=sess.id, turn_id=pturn_id)
        elif risk_level == "review":
            await raise_alert(db, patient_id=pid, conversation_id=conv_id, kind=risk_cat or "review", severity="review",
                              source="model" if kind != "guarded" else "rule",
                              detail=(result.risk_reason if result and result.risk_reason and kind != "guarded"
                                      else "Patient asked Kiro about medicines; Kiro did not advise and pointed to the nurse."),
                              dedup_key=f"session:{sess.id}:{risk_cat}", session_id=sess.id, turn_id=pturn_id)
        if result is not None and result.wants_nurse:
            await raise_alert(db, patient_id=pid, conversation_id=conv_id, kind="asked_for_nurse", severity="review",
                              source="patient",
                              detail=("Patient asked for something only staff can do (e.g. an appointment change); "
                                      "Kiro told them their nurse would follow up." if kind == "guarded"
                                      else "Patient would like their nurse to follow up (Kiro told them it would let "
                                           "the nurse know)."),
                              dedup_key=f"session:{sess.id}:asked_for_nurse", session_id=sess.id, turn_id=pturn_id)
        sess.suggest_nurse = sess.suggest_nurse or suggest_nurse
        sess.activity = "speaking" if sess.mode == "voice" and sess.voice_status in ("live",) else "idle"
        sess.version += 1
        await db.flush()
        await emit_session(db, sess)
        checkin = None
        if result is not None and kind != "safety":
            checkin = await merge_checkin(db, patient, conv_id, sess.id, result.checkin, result.highlights)
        if result is not None and result.remember and not is_family:
            profile = await get_profile(db, pid)
            if profile.memory_enabled:
                count = (await db.execute(select(func.count()).select_from(CompanionMemory)
                                          .where(CompanionMemory.patient_id == pid))).scalar_one()
                existing = set((await db.execute(select(CompanionMemory.text).where(
                    CompanionMemory.patient_id == pid))).scalars())
                for m in result.remember:
                    if count >= MAX_MEMORIES or m in existing:
                        continue
                    db.add(CompanionMemory(patient_id=pid, text=m[:300], source_session_id=sess.id))
                    count += 1
        pt_out = await db.get(CompanionTurn, pturn_id)
        # Amendment B: the patient's words feed staff-only insights and appointment suggestions (background), e.g.
        # "can my nurse move my appointment to Thursday?" becomes a staff suggestion, not a Kiro promise.
        from .watch import observe

        observe(conv_id, source="family_companion" if is_family else "companion",
                ref_id=pturn_id, role="patient", text=text, language=lang,
                english=text if lang == "en" else None)
        return pt_out, kturn, sess, checkin


def _alert_detail(cat: str | None, by_rule: bool, result: BrainResult | None) -> str:
    label = {"self_harm": "Possible self-harm / suicidal thoughts", "medical_emergency": "Possible medical emergency",
             "fall": "Reported a fall or injury", "medication_problem": "Possible medication overdose or error"}.get(
        cat or "", "Urgent concern")
    how = "matched a fixed safety rule" if by_rule else f"flagged by the companion model ({(result.risk_reason if result else '')[:200]})"
    return f"{label}: {how}. Kiro gave the fixed safety reply with emergency numbers. Please contact the patient."


# ---------------------------------------------------------------- background ticks (worker)


def _in_quiet_hours(t: time, start: str, end: str) -> bool:
    qs, qe = time.fromisoformat(start), time.fromisoformat(end)
    return (t >= qs or t < qe) if qs > qe else (qs <= t < qe)


def nudge_copy(lang: str, name: str, hour: int, streak: int) -> tuple[str, str]:
    if lang == "ms":
        return f"Apa khabar, {name}?", "Kiro sedia untuk berbual apabila anda lapang."
    if zh(lang):
        title = ("早安" if hour < 12 else "午安" if hour < 18 else "晚上好") + f"，{name}"
        body = "Kiro 想听听您今天过得怎么样。有空的时候来聊几句吧。"
        if streak >= 2:
            body += f" 您已经连续 {streak} 天和Kiro聊天了。"
        return title, body
    title = ("Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening") + f", {name}"
    body = "Kiro would love to hear how your day is going. Chat whenever you're ready."
    if streak >= 2:
        body += f" You've chatted {streak} days in a row."
    return title, body


async def nudge_tick() -> int:
    """Create at most one daily in-app nudge per opted-in patient, at their chosen time, outside quiet hours,
    only if they have not already checked in today. Never a call, never an external message."""
    s = get_settings()
    if not s.companion_enabled:
        return 0
    made = 0
    async with session_scope() as db:
        profiles = (await db.execute(select(CompanionProfile).where(CompanionProfile.enabled.is_(True),
                                                                    CompanionProfile.nudges_enabled.is_(True)))).scalars().all()
        for p in profiles:
            patient = await db.get(Patient, p.patient_id)
            ln = await local_now(db, patient)
            if ln.time() < time.fromisoformat(p.checkin_time) or _in_quiet_hours(ln.time(), s.companion_quiet_start,
                                                                                    s.companion_quiet_end):
                continue
            c = await today_checkin(db, patient)
            if c is not None and _has_content(c):
                continue
            language = text_language(patient.preferred_language)
            title, body = nudge_copy(language, first_name(patient.display_name), ln.hour,
                                     await streak_days(db, patient))
            nid = (await db.execute(pg_insert(Nudge).values(
                id=uuid.uuid4(), patient_id=patient.id, kind="daily_checkin", local_date=ln.date(), title=title,
                body=body, language=language, created_at=await now(db),
            ).on_conflict_do_nothing(index_elements=["patient_id", "kind", "local_date"]).returning(Nudge.id))).scalar_one_or_none()
            if nid is None:
                continue
            conv = await conversation_for(db, patient.id)
            await append_event(db, conv.id, "nudge.created", {"nudge": nudge_out(await db.get(Nudge, nid)).model_dump(mode="json")})
            made += 1
    return made


async def trend_tick() -> int:
    """Deterministic, explainable trend rules over the last few check-ins -> review alerts (one per rule per day)."""
    made = 0
    async with session_scope() as db:
        profiles = (await db.execute(select(CompanionProfile).where(CompanionProfile.enabled.is_(True)))).scalars().all()
        for p in profiles:
            patient = await db.get(Patient, p.patient_id)
            today = (await local_now(db, patient)).date()
            rows = (await db.execute(select(CheckIn).where(CheckIn.patient_id == patient.id,
                                                           CheckIn.local_date > today - timedelta(days=7))
                                     .order_by(CheckIn.local_date.desc()))).scalars().all()
            conv = await conversation_for(db, patient.id)
            rules: list[tuple[str, str]] = []
            moods = [c.mood for c in rows if c.mood is not None][:3]
            if len(moods) == 3 and all(m <= 2 for m in moods):
                rules.append(("low_mood_trend", "Mood reported as low (1-2 of 5) in the last 3 check-ins."))
            appet = [c.appetite for c in rows if c.appetite is not None][:5]
            if sum(1 for a in appet if a == "poor") >= 3:
                rules.append(("appetite_trend", "Poor appetite reported in 3 or more of the last 5 check-ins."))
            meds = [c.medication for c in rows if c.medication is not None][:3]
            if sum(1 for m in meds if m == "not_taken") >= 2:
                rules.append(("missed_medication_trend", "Medicine reported as not taken in 2 of the last 3 check-ins."))
            pains = [c.pain for c in rows if c.pain is not None][:3]
            if sum(1 for x in pains if x == "severe") >= 2:
                rules.append(("pain_trend", "Severe pain reported in 2 of the last 3 check-ins."))
            ever = (await db.execute(select(func.count()).select_from(CheckIn).where(CheckIn.patient_id == patient.id))).scalar_one()
            recent = {c.local_date for c in rows if _has_content(c)}
            if ever and not any((today - timedelta(days=i)) in recent for i in range(3)):
                rules.append(("quiet_trend", "No check-in for 3 days (patient had been checking in)."))
            for kind, detail in rules:
                a = await raise_alert(db, patient_id=patient.id, conversation_id=conv.id, kind=kind, severity="review",
                                      source="trend", detail=detail, dedup_key=f"trend:{kind}:{patient.id}:{today}")
                made += a is not None
    return made


async def expire_idle_sessions() -> int:
    n = 0
    async with session_scope() as db:
        cutoff = await now(db) - timedelta(minutes=IDLE_TIMEOUT_MIN)
        for sess in (await db.execute(select(CompanionSession).where(CompanionSession.status == "active",
                                                                     CompanionSession.last_activity_at < cutoff)
                                      .with_for_update(skip_locked=True))).scalars():
            await end_session(db, sess, "idle_timeout")
            n += 1
    return n


async def companion_tick() -> dict:
    return {"nudges": await nudge_tick(), "trend_alerts": await trend_tick(), "expired": await expire_idle_sessions()}


async def checkin_date(db: AsyncSession, patient: Patient) -> date:
    return (await local_now(db, patient)).date()
