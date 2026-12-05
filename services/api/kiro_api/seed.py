"""Synthetic demo data. Every person, record and appointment here is fictional.

Usage:  uv run python -m kiro_api.seed --reset
Dates are generated relative to the demo clock so the scenario never silently expires.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .core import get_state, hash_password, now, set_state, verify_password
from .db import reset_engine, session_scope
from .models import (
    Appointment,
    AppointmentSlot,
    Base,
    ChatMessage,
    CompanionSession,
    CompanionTurn,
    Conversation,
    FamilyAgent,
    FamilyLink,
    FamilySessionShare,
    FamilyVoiceDeletion,
    Organization,
    Patient,
    PatientRecordFact,
    StaffAssignment,
    User,
)

DEMO_PASSWORD = "kiro-demo"
TZ = ZoneInfo("Asia/Singapore")

ACCOUNTS = {
    "lin": "patient.lin@demo.kiro",
    "tan": "patient.tan@demo.kiro",
    "siti": "patient.siti@demo.kiro",
    "lim": "patient.lim@demo.kiro",
    "aisha": "nurse.aisha@demo.kiro",
    "ben": "nurse.ben@demo.kiro",
    "chen": "doctor.chen@demo.kiro",
    "mei": "caregiver.mei@demo.kiro",
}


def _next_weekday(base: datetime, weekday: int, at: time, min_days: int = 2) -> datetime:
    d = base.astimezone(TZ).date() + timedelta(days=min_days)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return datetime.combine(d, at, tzinfo=TZ)


async def _reset_when_clones_deleted() -> bool:
    from .domain.family_voice import lock_enrollment, request_voice_deletion

    async with session_scope() as db:
        await lock_enrollment(db, reset=True)
        agents = (await db.scalars(select(FamilyAgent).where(
            or_(FamilyAgent.enrollment_key.is_not(None), FamilyAgent.provider_voice_id.contains("__", autoescape=True)),
            FamilyAgent.voice_status != "deleted").with_for_update())).all()
        for agent in agents:
            if (agent.enrollment_key or "").startswith("fixture-"):
                continue  # offline samples never created a remote resource
            if not agent.enrollment_key:
                agent.enrollment_key = f"kiro-recover-{agent.id.hex}"
            await request_voice_deletion(db, agent)
        pending = await db.scalar(select(FamilyVoiceDeletion.id).where(
            ~FamilyVoiceDeletion.enrollment_key.startswith("fixture-"), FamilyVoiceDeletion.status == "pending").limit(1))
        if pending:
            return False
        await db.execute(text("SET LOCAL kiro.allow_reset = 'on'"))
        names = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables) if t.name != "app_state")
        await db.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
        await db.execute(text("DELETE FROM app_state WHERE key <> 'clock'"))
        return True


async def reset_all() -> None:
    if await _reset_when_clones_deleted():
        return
    from .domain.family_voice import reconcile_voice_deletions

    await reconcile_voice_deletions()
    if not await _reset_when_clones_deleted():
        raise RuntimeError("Demo reset is waiting for Inworld voice deletion. Keep the worker running with "
                           "the original workspace credentials, then rerun the reset after cleanup.")


async def seed_family_example(db: AsyncSession, tan: User, conversation: Conversation, moment: datetime) -> None:
    """One fictional, consented walkthrough. This never runs on sign-in, invitation, or caregiver signup."""
    from .domain.family import recap_text
    from .schemas import FamilyGrants

    mei = User(org_id=tan.org_id, email=ACCOUNTS["mei"], display_name="Mei Tan", role="caregiver",
               password_hash=hash_password(DEMO_PASSWORD))
    db.add(mei)
    await db.flush()
    earlier = moment - timedelta(minutes=30)
    grants = FamilyGrants(summaries=True, appointments=True)
    active = [category for category, enabled in grants.model_dump().items() if enabled]
    link = FamilyLink(patient_id=tan.patient_id, caregiver_id=mei.id, status="active", grants=grants.model_dump(),
                      grant_epochs={key: 1 for key in active}, grant_since={key: earlier.isoformat() for key in active})
    db.add(link)
    await db.flush()
    agent = FamilyAgent(link_id=link.id, caregiver_id=mei.id, name="Garden Companion")
    if get_settings().ai_mode == "mock":
        key = f"fixture-{uuid.uuid4().hex}"
        agent.enrollment_key = agent.provider_voice_id = key
        agent.voice_consented_at = agent.voice_previewed_at = earlier
        agent.voice_status = "ready"
        agent.voice_previously_enabled = True
    db.add(agent)
    await db.flush()
    session = CompanionSession(
        patient_id=tan.patient_id, conversation_id=conversation.id, user_id=tan.id, caregiver_id=mei.id,
        family_link_id=link.id, family_agent_id=agent.id, family_grants={"summaries": 1},
        mode="text", status="ended", language="en", room_name=f"companion-{uuid.uuid4()}",
        started_at=moment - timedelta(minutes=12), ended_at=moment - timedelta(minutes=10),
        last_activity_at=moment - timedelta(minutes=10), next_seq=4, end_reason="patient_ended",
    )
    db.add(session)
    await db.flush()
    turns = [
        ("kiro", "opener", "I’m Garden Companion, an AI companion set up by Mei Tan. How is your day going?"),
        ("patient", "chat", "The basil on my balcony has two new leaves. I’d like to show Mei on Sunday."),
        ("kiro", "chat", "What do you enjoy growing together?"),
    ]
    db.add_all([
        CompanionTurn(session_id=session.id, seq=i, role=role, text=words, language="en", source="text",
                      kind=kind, created_at=session.started_at + timedelta(seconds=i))
        for i, (role, kind, words) in enumerate(turns, start=1)
    ])
    await db.flush()
    db.add(FamilySessionShare(session_id=session.id, recap_text=await recap_text(db, session),
                              recap_shared_at=session.ended_at))
    await set_state(db, "seeded_family_example", {"available": True})


async def add_family_to_demo() -> None:
    """Install the fictional example once in an older, explicitly selected Kiro demo database."""
    async with session_scope() as db:
        tan = await db.scalar(select(User).where(User.email == ACCOUNTS["tan"]).with_for_update())
        if await get_state(db, "seeded_family_example"):
            return  # Including when the patient later revoked or changed a grant.
        if not tan or tan.role != "patient" or not verify_password(DEMO_PASSWORD, tan.password_hash):
            raise RuntimeError("The standard synthetic Mr Tan demo account is required.")
        conversation = await db.scalar(select(Conversation).join(User, User.id == Conversation.assigned_staff_id)
                                       .where(Conversation.patient_id == tan.patient_id, User.email == ACCOUNTS["ben"]))
        synthetic = await db.scalar(select(PatientRecordFact.id).where(
            PatientRecordFact.patient_id == tan.patient_id, PatientRecordFact.fact_key == "med-demo-b",
            PatientRecordFact.source == "Clinic record, synthetic").limit(1))
        if not conversation or not synthetic:
            raise RuntimeError("This is not the seeded Mr Tan / Nurse Ben walkthrough.")
        if await db.scalar(select(User.id).where(User.email == ACCOUNTS["mei"])):
            raise RuntimeError("The family demo address is already in use. Its account has been preserved.")
        await seed_family_example(db, tan, conversation, await now(db))


async def seed_malay_patient(db: AsyncSession, nurse: User) -> None:
    patient = Patient(org_id=nurse.org_id, display_name="Puan Siti", preferred_language="ms", script="Latn")
    db.add(patient)
    await db.flush()
    db.add_all([
        User(org_id=nurse.org_id, email=ACCOUNTS["siti"], display_name=patient.display_name, role="patient",
             password_hash=hash_password(DEMO_PASSWORD), patient_id=patient.id, voice_gender="female"),
        StaffAssignment(staff_user_id=nurse.id, patient_id=patient.id),
        Conversation(org_id=nurse.org_id, patient_id=patient.id, assigned_staff_id=nurse.id, clinic_name="Kiro Clinic"),
    ])


async def add_malay_to_demo() -> None:
    async with session_scope() as db:
        nurse = await db.scalar(select(User).where(User.email == ACCOUNTS["aisha"]).with_for_update())
        if not nurse or nurse.role != "nurse" or not verify_password(DEMO_PASSWORD, nurse.password_hash):
            raise RuntimeError("The synthetic Nurse Aisha demo account is required.")
        if await db.scalar(select(User.id).where(User.email == ACCOUNTS["siti"])):
            return
        await seed_malay_patient(db, nurse)


async def seed() -> dict:
    async with session_scope() as db:
        t = await now(db)
        org = Organization(name="Kiro Clinic")
        db.add(org)
        await db.flush()
        lin = Patient(org_id=org.id, display_name="Mdm Lin", preferred_language="zh", script="Hans")
        tan = Patient(org_id=org.id, display_name="Mr Tan", preferred_language="en", script="Latn")
        lim = Patient(org_id=org.id, display_name="Mr Lim", preferred_language="zh", script="Hans")
        db.add_all([lin, tan, lim])
        await db.flush()
        pw = hash_password(DEMO_PASSWORD)
        u = {
            "lin": User(org_id=org.id, email=ACCOUNTS["lin"], display_name="Mdm Lin", role="patient",
                        password_hash=pw, patient_id=lin.id, ui_language="zh", voice_gender="female"),
            "tan": User(org_id=org.id, email=ACCOUNTS["tan"], display_name="Mr Tan", role="patient",
                        password_hash=pw, patient_id=tan.id, voice_gender="male"),
            "lim": User(org_id=org.id, email=ACCOUNTS["lim"], display_name="Mr Lim", role="patient",
                        password_hash=pw, patient_id=lim.id, ui_language="zh", voice_gender="male"),
            "aisha": User(org_id=org.id, email=ACCOUNTS["aisha"], display_name="Nurse Aisha", role="nurse", password_hash=pw,
                          voice_gender="female"),
            "ben": User(org_id=org.id, email=ACCOUNTS["ben"], display_name="Nurse Ben", role="nurse", password_hash=pw,
                        voice_gender="male"),
            "chen": User(org_id=org.id, email=ACCOUNTS["chen"], display_name="Dr Chen", role="doctor", password_hash=pw,
                         voice_gender="female"),
        }
        db.add_all(u.values())
        await db.flush()
        # Aisha: Lin and Lim (Mandarin, female/male voices). Ben: Tan only. Dr Chen: Lin and Tan (multi-patient staff
        # without cross-leaks).
        db.add_all([
            StaffAssignment(staff_user_id=u["aisha"].id, patient_id=lin.id),
            StaffAssignment(staff_user_id=u["aisha"].id, patient_id=lim.id),
            StaffAssignment(staff_user_id=u["ben"].id, patient_id=tan.id),
            StaffAssignment(staff_user_id=u["chen"].id, patient_id=lin.id),
            StaffAssignment(staff_user_id=u["chen"].id, patient_id=tan.id),
        ])
        c_lin = Conversation(org_id=org.id, patient_id=lin.id, assigned_staff_id=u["aisha"].id, clinic_name="Kiro Clinic")
        c_tan = Conversation(org_id=org.id, patient_id=tan.id, assigned_staff_id=u["ben"].id, clinic_name="Kiro Clinic")
        c_lim = Conversation(org_id=org.id, patient_id=lim.id, assigned_staff_id=u["aisha"].id, clinic_name="Kiro Clinic")
        db.add_all([c_lin, c_tan, c_lim])
        await db.flush()

        today = t.astimezone(TZ).date()
        db.add_all([
            PatientRecordFact(patient_id=lin.id, fact_key="med-demo-a", fact_type="medication_instruction",
                              title="Medicine A", content="Take 1 tablet once a day in the morning.",
                              content_patient_language="药品A：每天早上吃1粒。", structured={"times": ["08:00"]},
                              source="Clinic record, synthetic", provenance="clinician_recorded", version=1,
                              effective_date=today - timedelta(days=60), status="superseded"),
        ])
        await db.flush()
        db.add_all([
            PatientRecordFact(patient_id=lin.id, fact_key="med-demo-a", fact_type="medication_instruction",
                              title="Medicine A",
                              content="Take 1 tablet twice a day, after breakfast and after dinner.",
                              content_patient_language="药品A：每天两次，每次1粒，早餐后和晚餐后吃。",
                              structured={"times": ["08:30", "19:30"]}, source="Clinic record, synthetic",
                              provenance="clinician_recorded", version=2, effective_date=today - timedelta(days=14)),
            PatientRecordFact(patient_id=lin.id, fact_key="bp-followup", fact_type="condition",
                              title="Blood pressure follow-up",
                              content="Routine blood pressure review every 3 months.", source="Clinic record, synthetic",
                              provenance="clinician_recorded", version=1, effective_date=today - timedelta(days=90)),
            PatientRecordFact(patient_id=lin.id, fact_key="allergy", fact_type="allergy", title="Allergies",
                              content="Patient reports no known drug allergies.", source="Patient intake form, synthetic",
                              provenance="patient_reported", version=1, effective_date=today - timedelta(days=300)),
            PatientRecordFact(patient_id=tan.id, fact_key="med-demo-b", fact_type="medication_instruction",
                              title="Medicine B", content="Take 1 tablet at night before bed.",
                              structured={"times": ["22:00"]}, source="Clinic record, synthetic",
                              provenance="clinician_recorded", version=1, effective_date=today - timedelta(days=30)),
        ])

        lin_start = _next_weekday(t, 1, time(10, 0))  # Tuesday 10:00
        tan_start = _next_weekday(t, 1, time(11, 0))
        slots = [
            (lin_start, "Dr Chen"),
            (tan_start, "Dr Chen"),
            (_next_weekday(t, 3, time(15, 0)), "Dr Chen"),   # Thursday 3pm (contested by Lin and Tan)
            (_next_weekday(t, 4, time(9, 30)), "Dr Chen"),   # Friday 9:30am
            (_next_weekday(t, 0, time(14, 0), 7), "Dr Chen"),  # Monday 2pm next week
        ]
        slot_rows = []
        for st, clin in slots:
            s = AppointmentSlot(org_id=org.id, starts_at=st, ends_at=st + timedelta(minutes=20), clinician=clin,
                                location="Kiro Clinic, Level 2, Room 5")
            db.add(s)
            slot_rows.append(s)
        await db.flush()
        a_lin = Appointment(patient_id=lin.id, slot_id=slot_rows[0].id, kind="Follow-up review",
                            starts_at=slot_rows[0].starts_at, ends_at=slot_rows[0].ends_at, timezone="Asia/Singapore",
                            clinician=slot_rows[0].clinician, location=slot_rows[0].location)
        a_tan = Appointment(patient_id=tan.id, slot_id=slot_rows[1].id, kind="Medication review",
                            starts_at=slot_rows[1].starts_at, ends_at=slot_rows[1].ends_at, timezone="Asia/Singapore",
                            clinician=slot_rows[1].clinician, location=slot_rows[1].location)
        db.add_all([a_lin, a_tan])
        await db.flush()
        slot_rows[0].reserved_by = a_lin.id
        slot_rows[1].reserved_by = a_tan.id

        db.add_all([
            ChatMessage(conversation_id=c_lin.id, sender_user_id=u["aisha"].id, sender_role="nurse", origin="human",
                        text="Hello, I'm Nurse Aisha from Kiro Clinic. You can message or call me here.", language="en"),
            ChatMessage(conversation_id=c_tan.id, sender_user_id=u["ben"].id, sender_role="nurse", origin="human",
                        text="Hi, this is Nurse Ben. Message or call any time during clinic hours.", language="en"),
            ChatMessage(conversation_id=c_lim.id, sender_user_id=u["aisha"].id, sender_role="nurse", origin="human",
                        text="Hello Mr Lim, I'm Nurse Aisha from Kiro Clinic. You can message or call me here.",
                        language="en", created_at=t - timedelta(hours=1)),  # Mdm Lin stays first in Aisha's inbox
        ])
        await seed_malay_patient(db, u["aisha"])
        await seed_family_example(db, u["tan"], c_tan, t)
        return {"lin_conversation": str(c_lin.id), "tan_conversation": str(c_tan.id), "lim_conversation": str(c_lim.id)}


async def is_empty() -> bool:
    from sqlalchemy import func, select

    async with session_scope() as db:
        return (await db.execute(select(func.count()).select_from(User))).scalar_one() == 0


async def main(reset: bool, if_empty: bool = False) -> None:
    if if_empty and not reset and not await is_empty():
        print("Database already has data; not seeding.")
        return
    if reset:
        await reset_all()
    ids = await seed()
    await reset_engine()
    print("Seeded synthetic demo data:", ids)
    print(f"Accounts (password '{DEMO_PASSWORD}'): " + ", ".join(ACCOUNTS.values()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="Delete ALL Kiro data first (demo reset)")
    ap.add_argument("--if-empty", action="store_true", help="Seed only when there are no users yet (cloud boot)")
    ap.add_argument("--family-demo", action="store_true", help="Add the connected synthetic family to an existing demo")
    ap.add_argument("--malay-demo", action="store_true", help="Add Puan Siti to an existing synthetic demo")
    args = ap.parse_args()
    if args.malay_demo:
        if args.reset or args.if_empty or args.family_demo:
            ap.error("--malay-demo is a standalone, additive operation")
        asyncio.run(add_malay_to_demo())
        ap.exit()
    if args.family_demo:
        if args.reset or args.if_empty:
            ap.error("--family-demo is a standalone, additive operation")
        asyncio.run(add_family_to_demo())
        print("The synthetic family walkthrough is installed.")
    else:
        asyncio.run(main(args.reset, args.if_empty))
