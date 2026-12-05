"""Durable ownership and destruction of a private family clone. No samples enter the database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from ..ai import inworld
from ..ai.adapters import AIUnavailable
from ..config import get_settings
from ..db import session_scope
from ..models import FamilyAgent, FamilyVoiceDeletion


def utcnow():
    return datetime.now(UTC)


async def lock_enrollment(db, *, reset=False):
    # Reset's final check and TRUNCATE cannot race a new provider resource reservation.
    lock = func.pg_advisory_xact_lock if reset else func.pg_advisory_xact_lock_shared
    await db.execute(select(lock(func.hashtext("kiro.family.voice.enrollment"))))


async def schedule_cleanup(db, agent, *, delay=0):
    """Reserve a cleanup before contacting Inworld, including if the creating process dies."""
    if not agent.enrollment_key:
        return
    due = utcnow() + timedelta(seconds=delay)
    values = {
        "agent_id": agent.id,
        "provider_voice_id": agent.provider_voice_id,
        "enrollment_key": agent.enrollment_key,
        "status": "pending",
        "attempts": 0,
        "next_attempt_at": due,
    }
    await db.execute(
        insert(FamilyVoiceDeletion)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[FamilyVoiceDeletion.enrollment_key],
            set_={k: v for k, v in values.items() if k not in ("enrollment_key", "agent_id")},
        )
    )


async def request_voice_deletion(db, agent):
    if agent.voice_status in ("deleted", "deleting") or not agent.enrollment_key:
        return
    await schedule_cleanup(db, agent)
    agent.voice_status = "deleting"
    agent.voice_consented_at = None
    agent.voice_previewed_at = None
    agent.patient_voice_consent = False
    agent.voice_version += 1
    agent.version += 1
    from .companion import end_family_sessions

    await end_family_sessions(db, agent_id=agent.id, reason="voice_deleted", voice_only=True)
    from .family import notify_family

    await notify_family(db, agent.link_id)


async def reconcile_voice_deletions(limit=4):
    """Claim durably, release DB locks before HTTP, and apply a result only to its own lease."""
    async with session_scope() as db:
        due = (
            await db.execute(
                select(FamilyVoiceDeletion.id, FamilyVoiceDeletion.agent_id)
                .where(
                    FamilyVoiceDeletion.status == "pending", FamilyVoiceDeletion.next_attempt_at <= utcnow()
                )
                .order_by(FamilyVoiceDeletion.next_attempt_at)
                .limit(limit)
            )
        ).all()
    for job_id, agent_id in due:
        async with session_scope() as db:
            agent = await db.scalar(
                select(FamilyAgent).where(FamilyAgent.id == agent_id).with_for_update(skip_locked=True)
            )
            if agent is None:
                continue
            job = await db.get(FamilyVoiceDeletion, job_id, with_for_update=True)
            if not job or job.status != "pending" or job.next_attempt_at > utcnow():
                continue
            key, voice_id = job.enrollment_key, job.provider_voice_id
            job.attempts += 1
            lease = utcnow() + timedelta(minutes=2)
            job.next_attempt_at = lease
            if agent.enrollment_key == key and agent.voice_status == "enrolling":
                # A stalled create can respond after this cleanup starts. It can no longer activate.
                agent.voice_status = "deleting"
                agent.voice_consented_at = None
                agent.version += 1
                from .family import notify_family

                await notify_family(db, agent.link_id)
        try:
            removed = await inworld.remove_clone(key, voice_id, get_settings())
        except (AIUnavailable, httpx.HTTPError, ValueError, KeyError, TypeError):
            removed = False
        async with session_scope() as db:
            agent = await db.get(FamilyAgent, agent_id, with_for_update=True)
            job = await db.get(FamilyVoiceDeletion, job_id, with_for_update=True)
            if not job or not agent or job.status != "pending" or job.next_attempt_at != lease:
                continue
            if removed:
                job.status, job.provider_voice_id = "done", None
                if agent.enrollment_key == job.enrollment_key and agent.voice_status in (
                    "deleting",
                    "enrolling",
                ):
                    agent.voice_status = "deleted"
                    agent.provider_voice_id = agent.enrollment_key = None
                    agent.voice_consented_at = agent.voice_previewed_at = None
                    agent.version += 1
                    from .family import notify_family

                    await notify_family(db, agent.link_id)
            else:
                # A lost create response can be followed by a late or eventually-visible clone.
                # Empty catalog pages (and failed requests) are never evidence of deletion.
                job.next_attempt_at = utcnow() + timedelta(seconds=min(3600, 60 * 2 ** min(job.attempts, 6)))
