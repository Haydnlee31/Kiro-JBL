"""Authorization for the selected family companion, shared by HTTP and media workers."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core import not_found
from ..models import CompanionSession, FamilyAgent, FamilyLink, User


async def selected_agent(db: AsyncSession, patient_id: uuid.UUID, agent_id: uuid.UUID):
    """Serialize new sessions with link/agent withdrawal. No client-supplied caregiver or voice id."""
    row = (
        await db.execute(
            select(FamilyLink, FamilyAgent, User.display_name)
            .join(FamilyAgent, FamilyAgent.link_id == FamilyLink.id)
            .join(User, User.id == FamilyLink.caregiver_id)
            .where(
                FamilyLink.patient_id == patient_id,
                FamilyLink.status == "active",
                FamilyAgent.id == agent_id,
                FamilyAgent.caregiver_id == FamilyLink.caregiver_id,
                FamilyAgent.enabled.is_(True),
                FamilyAgent.deleted_at.is_(None),
            )
            .with_for_update(read=True, of=(FamilyLink, FamilyAgent))
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return row


def voice_permitted(agent: FamilyAgent) -> bool:
    return bool(
        agent.patient_voice_consent
        and agent.voice_consented_at
        and agent.voice_status == "ready"
        and agent.provider_voice_id
    )


async def active_agent(db: AsyncSession, session_id: uuid.UUID, *, voice: bool = False):
    """Resolve the immutable tuple against *current* consent. Fail closed on every missing relation."""
    q = (
        select(FamilyAgent)
        .join(CompanionSession, CompanionSession.family_agent_id == FamilyAgent.id)
        .join(FamilyLink, FamilyLink.id == CompanionSession.family_link_id)
        .where(
            CompanionSession.id == session_id,
            CompanionSession.status == "active",
            FamilyAgent.link_id == FamilyLink.id,
            FamilyAgent.caregiver_id == FamilyLink.caregiver_id,
            CompanionSession.caregiver_id == FamilyLink.caregiver_id,
            CompanionSession.patient_id == FamilyLink.patient_id,
            FamilyLink.status == "active",
            FamilyAgent.enabled.is_(True),
            FamilyAgent.deleted_at.is_(None),
        )
    )
    if voice:
        q = q.where(
            CompanionSession.mode == "voice",
            FamilyAgent.patient_voice_consent.is_(True),
            FamilyAgent.voice_consented_at.is_not(None),
            FamilyAgent.voice_status == "ready",
            FamilyAgent.provider_voice_id.is_not(None),
            FamilyAgent.voice_version == CompanionSession.family_voice_version,
        )
    return (await db.execute(q)).scalar_one_or_none()
