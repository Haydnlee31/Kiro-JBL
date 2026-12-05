"""Patient-owned family permissions and the narrowly projected caregiver dashboard."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor
from ..config import get_settings
from ..core import append_event, conflict, not_found, now, sha256
from ..models import (
    Appointment,
    CheckIn,
    CompanionSession,
    CompanionTurn,
    Conversation,
    FamilyAgent,
    FamilyLink,
    FamilySessionShare,
    Patient,
    PatientRecordFact,
    User,
)

CATEGORIES = tuple(S.FamilyGrants.model_fields)
FAMILY_CHANNEL = "kiro_family_invalidation"


async def notify_clinic_sharing(db: AsyncSession, patient_id: uuid.UUID) -> None:
    """Refresh assigned staff's current care context without copying consent or names into replay."""
    conversations = await db.scalars(
        select(Conversation.id).where(Conversation.patient_id == patient_id).order_by(Conversation.id)
    )
    for conversation_id in conversations:
        await append_event(db, conversation_id, "family.sharing.updated", {}, audience="staff")


async def notify_family(db: AsyncSession, link_id: uuid.UUID, *, patient_only: bool = False) -> None:
    """Transactional wakeup, coalesced by PostgreSQL. No clinical content or link ID is sent to browsers."""
    row = (
        await db.execute(
            select(FamilyLink.caregiver_id, User.id)
            .join(User, User.patient_id == FamilyLink.patient_id)
            .where(FamilyLink.id == link_id)
        )
    ).one_or_none()
    if row:
        recipients = [row[1]] if patient_only else row
        for user_id in recipients:
            await db.execute(select(func.pg_notify(FAMILY_CHANNEL, str(user_id))))


async def withdraw_releases(db: AsyncSession, link_id: uuid.UUID, *, recaps: bool, transcripts: bool) -> None:
    fields = {}
    if recaps:
        fields.update(recap_text=None, recap_shared_at=None)
    if transcripts:
        fields["transcript_shared_at"] = None
    if fields:
        ids = select(CompanionSession.id).where(CompanionSession.family_link_id == link_id)
        await db.execute(
            update(FamilySessionShare).where(FamilySessionShare.session_id.in_(ids)).values(**fields)
        )


async def notify_shared_category(db: AsyncSession, patient_id: uuid.UUID, category: str) -> None:
    links = (
        await db.scalars(
            select(FamilyLink).where(FamilyLink.patient_id == patient_id, FamilyLink.status == "active")
        )
    ).all()
    for link in links:
        if link.grants.get(category):
            await db.execute(select(func.pg_notify(FAMILY_CHANNEL, str(link.caregiver_id))))


def require_role(actor: Actor, role: str) -> None:
    if actor.role != role:
        raise not_found()


def check_version(obj, expected: int) -> None:
    if obj.version != expected:
        raise conflict("version_conflict", "This changed. Review the latest version and try again.")


async def member_link(
    db: AsyncSession, actor: Actor, link_id: uuid.UUID, *, lock: bool = False, active: bool = True
) -> FamilyLink:
    query = (
        select(FamilyLink)
        .join(Patient, Patient.id == FamilyLink.patient_id)
        .where(FamilyLink.id == link_id, Patient.org_id == actor.user.org_id)
    )
    if actor.role == "patient":
        query = query.where(FamilyLink.patient_id == actor.user.patient_id)
    elif actor.role == "caregiver":
        query = query.where(FamilyLink.caregiver_id == actor.id)
    else:
        raise not_found()
    if active:
        query = query.where(FamilyLink.status == "active")
    if lock:
        query = query.with_for_update(of=FamilyLink)
    link = (await db.scalars(query)).one_or_none()
    if link is None:
        raise not_found()
    return link


async def own_agent(
    db: AsyncSession, actor: Actor, agent_id: uuid.UUID, lock: bool = True, include_deleted: bool = False
) -> FamilyAgent:
    """Owner cleanup remains possible if the relationship has since been revoked."""
    require_role(actor, "caregiver")
    query = (
        select(FamilyAgent)
        .join(FamilyLink, FamilyLink.id == FamilyAgent.link_id)
        .join(Patient, Patient.id == FamilyLink.patient_id)
        .where(
            FamilyAgent.id == agent_id,
            FamilyAgent.caregiver_id == actor.id,
            FamilyLink.caregiver_id == actor.id,
            Patient.org_id == actor.user.org_id,
        )
    )
    if not include_deleted:
        query = query.where(FamilyAgent.deleted_at.is_(None))
    if lock:
        query = query.with_for_update(of=FamilyAgent)
    agent = (await db.scalars(query)).one_or_none()
    if agent is None:
        raise not_found()
    return agent


async def owner_agent(db: AsyncSession, actor: Actor, agent_id: uuid.UUID, lock: bool = True) -> FamilyAgent:
    """Acquire the link lock before the agent lock, in the same order as revocation."""
    require_role(actor, "caregiver")
    lid = await db.scalar(
        select(FamilyAgent.link_id).where(FamilyAgent.id == agent_id, FamilyAgent.caregiver_id == actor.id)
    )
    if lid is None:
        raise not_found()
    await member_link(db, actor, lid, lock=lock)
    return await own_agent(db, actor, agent_id, lock=lock)


async def link_out(db: AsyncSession, link: FamilyLink, actor: Actor) -> S.FamilyLinkOut:
    patient = await db.get(Patient, link.patient_id)
    cg = await db.get(User, link.caregiver_id)
    visible_name = link.status == "active" or actor.role == "patient"
    return S.FamilyLinkOut(
        id=link.id,
        patient_name=patient.display_name if visible_name else "Patient",
        caregiver_name=cg.display_name,
        caregiver_email=cg.email if actor.role == "patient" else None,
        status=link.status,
        grants=S.FamilyGrants(**link.grants),
        version=link.version,
    )


async def agent_out(db: AsyncSession, agent: FamilyAgent, actor: Actor) -> S.FamilyAgentOut:
    cg = await db.get(User, agent.caregiver_id)
    source = agent.provider_voice_id or agent.enrollment_key
    return S.FamilyAgentOut(
        id=agent.id,
        link_id=agent.link_id,
        name=agent.name,
        caregiver_name=cg.display_name,
        enabled=agent.enabled,
        patient_voice_consent=agent.patient_voice_consent,
        version=agent.version,
        voice_version=agent.voice_version,
        voice_status=agent.voice_status,
        voice_can_resume=actor.id == agent.caregiver_id
        and agent.voice_status == "paused"
        and agent.voice_previously_enabled,
        voice_kind=("sample" if source.startswith("fixture-") else "personal") if source else None,
    )


def session_permits(link: FamilyLink, sess: CompanionSession, category: str) -> bool:
    """Both the disclosure at session entry and the current, uninterrupted grant must agree."""
    epoch = link.grant_epochs.get(category)
    return bool(
        link.status == "active"
        and link.id == sess.family_link_id
        and link.patient_id == sess.patient_id
        and link.caregiver_id == sess.caregiver_id
        and link.grants.get(category)
        and epoch is not None
        and sess.family_grants.get(category) == epoch
    )


async def patient_reviews(
    db: AsyncSession,
    actor: Actor,
    before: uuid.UUID | None = None,
) -> S.FamilyReviewPage:
    """Return only the patient's currently shareable retained sessions, without loading their text."""
    require_role(actor, "patient")
    cutoff = await now(db) - timedelta(days=get_settings().transcript_retention_days)
    page_size = 8
    session = CompanionSession
    turns = select(CompanionTurn.id).where(CompanionTurn.session_id == session.id)

    def allowed(category):
        # SQL equivalent of session_permits; a missing epoch (SQL NULL) never compares equal.
        return and_(
            FamilyLink.grants[category].as_boolean().is_(True),
            FamilyLink.grant_epochs[category].as_integer() == session.family_grants[category].as_integer(),
        )

    recap = allowed("summaries")
    transcript = allowed("transcripts")
    query = (
        select(
            session.id.label("session_id"),
            FamilyLink.id.label("link_id"),
            FamilyAgent.name.label("agent_name"),
            User.display_name.label("caregiver_name"),
            session.ended_at,
            and_(recap, FamilySessionShare.recap_shared_at.is_not(None)).label("recap_shared"),
            and_(transcript, FamilySessionShare.transcript_shared_at.is_not(None)).label("transcript_shared"),
        )
        .join(FamilyLink, FamilyLink.id == session.family_link_id)
        .join(FamilyAgent, FamilyAgent.id == session.family_agent_id)
        .join(User, User.id == FamilyLink.caregiver_id)
        .outerjoin(FamilySessionShare, FamilySessionShare.session_id == session.id)
        .where(
            session.user_id == actor.id,
            session.patient_id == actor.user.patient_id,
            FamilyLink.status == "active",
            session.status == "ended",
            session.ended_at >= cutoff,
            or_(
                and_(recap, turns.where(CompanionTurn.role == "patient").exists()),
                and_(transcript, turns.exists()),
            ),
        )
    )
    if before is not None:
        # The cursor is an opaque session id. Apply the same visibility rules used for the page.
        anchor = (await db.execute(query.where(session.id == before))).mappings().one_or_none()
        if anchor is None:
            raise not_found()
        query = query.where(tuple_(session.ended_at, session.id) < tuple_(anchor["ended_at"], before))
    rows = (
        (await db.execute(query.order_by(session.ended_at.desc(), session.id.desc()).limit(page_size + 1)))
        .mappings()
        .all()
    )
    entries = [S.FamilyReviewEntry(**row) for row in rows[:page_size]]
    return S.FamilyReviewPage(
        sessions=entries, next_before=entries[-1].session_id if len(rows) > page_size else None
    )


async def patient_review_context(db: AsyncSession, actor: Actor, session_id: uuid.UUID):
    require_role(actor, "patient")
    lid = await db.scalar(
        select(CompanionSession.family_link_id).where(
            CompanionSession.id == session_id, CompanionSession.patient_id == actor.user.patient_id
        )
    )
    if lid is None:
        raise not_found()
    link = await member_link(db, actor, lid, lock=True)
    cutoff = await now(db) - timedelta(days=get_settings().transcript_retention_days)
    sess = (
        await db.scalars(
            select(CompanionSession)
            .where(
                CompanionSession.id == session_id,
                CompanionSession.user_id == actor.id,
                CompanionSession.patient_id == link.patient_id,
                CompanionSession.family_link_id == link.id,
                CompanionSession.caregiver_id == link.caregiver_id,
                CompanionSession.ended_at >= cutoff,
                CompanionSession.status == "ended",
            )
            .with_for_update()
        )
    ).one_or_none()
    if sess is None:
        raise not_found()
    share = await db.get(FamilySessionShare, sess.id)
    return link, sess, share


# Descriptive excerpts by topic only, so a summary never grants access to the underlying transcript.
# Detection runs on the patient's words for this one session, using the app's supported English/Mandarin pair.
_TOPICS = (
    ("sleep", "睡眠", ("sleep", "tired", "睡", "累")),
    ("meals", "饮食", ("eating", "meal", "appetite", "breakfast", "lunch", "dinner", "吃", "胃口", "食欲")),
    (
        "family",
        "家人",
        ("daughter", "family", "grandchild", "grandson", "granddaughter", "女儿", "儿子", "孙", "家人"),
    ),
    (
        "an appointment",
        "预约",
        ("appointment", "checkup", "check-up", "visit my doctor", "预约", "复诊", "看诊"),
    ),
    (
        "how they were feeling",
        "自己的感受",
        ("feel", "worried", "lonely", "happy", "sad", "心情", "孤单", "担心", "高兴"),
    ),
    ("daily activities", "日常生活", ("walking", "garden", "exercise", "hobby", "运动", "散步", "爱好")),
)


async def recap_text(db: AsyncSession, sess: CompanionSession) -> str | None:
    words = (
        await db.scalars(
            select(CompanionTurn.text)
            .where(CompanionTurn.session_id == sess.id, CompanionTurn.role == "patient")
            .order_by(CompanionTurn.seq)
        )
    ).all()
    if not words:
        return None
    zh = sess.language == "zh"
    excerpts = []
    used_topics: set[str] = set()
    # Favor a meaningful patient statement in each distinct topic; never paraphrase a medication or medical claim.
    for text in words:
        for sentence in re.split(r"(?<=[。！？.!?])\s*|\n+", text):
            sentence = sentence.strip()
            if not sentence or len(sentence) < (4 if zh else 10):
                continue
            found = {
                topic for topic, _, tokens in _TOPICS if any(token in sentence.casefold() for token in tokens)
            }
            if not excerpts or found - used_topics:
                excerpts.append(sentence)
                used_topics.update(found)
        if len(excerpts) >= 2:
            break
    if not excerpts:
        excerpts = [words[0].strip()]
    quotes = []
    for sentence in excerpts[:2]:
        # Keep both Chinese and English quotes bounded; never cut in the middle of a dosing instruction.
        if len(sentence) > 150:
            continue
        quotes.append(f"“{sentence}”")
    if not quotes:
        names = [ch if zh else en for en, ch, _ in _TOPICS if en in used_topics]
        if names:
            return (
                ("交谈中提到了" + "、".join(names) + "。")
                if zh
                else ("The patient discussed " + ", ".join(names) + ".")
            )
        return (
            "患者在这次交谈中分享了近况。"
            if zh
            else "The patient shared a personal update with the companion."
        )
    lead = "患者在交谈中说：" if zh else "In the patient’s own words: "
    return lead + " ".join(quotes)


async def review_out(db, link, sess, share) -> S.FamilyReviewOut:
    recap_ok = session_permits(link, sess, "summaries")
    transcript_ok = session_permits(link, sess, "transcripts")
    text = (
        (share.recap_text if share and share.recap_text else await recap_text(db, sess)) if recap_ok else None
    )
    transcript = []
    if transcript_ok:
        turns = await db.scalars(
            select(CompanionTurn).where(CompanionTurn.session_id == sess.id).order_by(CompanionTurn.seq)
        )
        transcript = [S.FamilyTurnOut.model_validate(turn) for turn in turns]
    signed_view = [
        str(sess.id),
        str(link.id),
        str(sess.family_agent_id),
        str(link.caregiver_id),
        link.version,
        sess.version,
        recap_ok,
        transcript_ok,
        text,
        [t.model_dump() for t in transcript],
        share.recap_shared_at.isoformat() if share and share.recap_shared_at else None,
        share.transcript_shared_at.isoformat() if share and share.transcript_shared_at else None,
    ]
    token = sha256(json.dumps(signed_view, ensure_ascii=False, separators=(",", ":")))
    return S.FamilyReviewOut(
        session_id=sess.id,
        recap=text,
        can_share_recap=bool(recap_ok and text),
        can_share_transcript=bool(transcript_ok and transcript),
        recap_shared=bool(recap_ok and share and share.recap_shared_at),
        transcript_shared=bool(transcript_ok and share and share.transcript_shared_at),
        transcript=transcript,
        review_token=token,
    )


async def shared_data(db: AsyncSession, link: FamilyLink) -> S.FamilySharedOut:
    out = S.FamilySharedOut()
    moment = await now(db)
    cutoff = moment - timedelta(days=get_settings().transcript_retention_days)
    if link.grants.get("summaries") or link.grants.get("transcripts"):
        rows = (
            await db.execute(
                select(CompanionSession, FamilySessionShare)
                .join(FamilySessionShare, FamilySessionShare.session_id == CompanionSession.id)
                .where(
                    CompanionSession.family_link_id == link.id,
                    CompanionSession.caregiver_id == link.caregiver_id,
                    CompanionSession.patient_id == link.patient_id,
                    CompanionSession.status == "ended",
                    CompanionSession.ended_at >= cutoff,
                )
                .order_by(CompanionSession.ended_at.desc(), CompanionSession.id.desc())
            )
        ).all()
        released_transcripts: dict[uuid.UUID, S.FamilyTranscriptOut] = {}
        for sess, share in rows:
            if share.recap_shared_at and share.recap_text and session_permits(link, sess, "summaries"):
                out.recaps.append(
                    S.FamilyRecapOut(
                        session_id=sess.id, text=share.recap_text, shared_at=share.recap_shared_at
                    )
                )
            if share.transcript_shared_at and session_permits(link, sess, "transcripts"):
                released_transcripts[sess.id] = S.FamilyTranscriptOut(session_id=sess.id, ended_at=sess.ended_at, turns=[])
        if released_transcripts:
            # Open dashboards revalidate periodically. Read only permitted sessions in one trip.
            turns = await db.scalars(
                select(CompanionTurn).where(CompanionTurn.session_id.in_(released_transcripts))
                .order_by(CompanionTurn.session_id, CompanionTurn.seq)
            )
            for turn in turns:
                released_transcripts[turn.session_id].turns.append(S.FamilyTurnOut.model_validate(turn))
            out.transcripts.extend(released_transcripts.values())
    if link.grants.get("checkins"):
        since = datetime.fromisoformat(link.grant_since["checkins"])
        rows = await db.scalars(
            select(CheckIn)
            .where(
                CheckIn.patient_id == link.patient_id,
                CheckIn.status == "confirmed",
                CheckIn.confirmed_at >= since,
                CheckIn.confirmed_values.is_not(None),
            )
            .order_by(CheckIn.local_date.desc())
        )
        for row in rows:
            if row.confirmed_values:
                out.checkins.append(
                    S.FamilyCheckInOut(
                        local_date=row.local_date,
                        values={
                            k: v
                            for k, v in row.confirmed_values.items()
                            if k in ("mood", "sleep", "appetite", "pain", "medication") and v is not None
                        },
                    )
                )
    if link.grants.get("appointments"):
        rows = await db.scalars(
            select(Appointment)
            .where(
                Appointment.patient_id == link.patient_id,
                Appointment.status == "booked",
                Appointment.ends_at >= moment,
            )
            .order_by(Appointment.starts_at)
        )
        out.appointments = [S.FamilyAppointmentOut.model_validate(r) for r in rows]
    if link.grants.get("instructions"):
        patient = await db.get(Patient, link.patient_id)
        local_date = moment.astimezone(ZoneInfo(patient.timezone)).date()
        rows = await db.scalars(
            select(PatientRecordFact)
            .where(
                PatientRecordFact.patient_id == link.patient_id,
                PatientRecordFact.status == "active",
                PatientRecordFact.effective_date <= local_date,
                PatientRecordFact.provenance == "clinician_recorded",
                PatientRecordFact.fact_type == "medication_instruction",
            )
            .order_by(PatientRecordFact.title)
        )
        out.instructions = [
            S.FamilyInstructionOut(
                id=r.id, title=r.title, text=r.content_patient_language or r.content, version=r.version
            )
            for r in rows
        ]
    return out
