"""Family access is independent of clinic conversation membership and staff assignments."""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..auth import Actor, current_actor
from ..core import audit, conflict, not_found, now, sha256
from ..db import get_db
from ..domain import family as F
from ..models import FamilyAgent, FamilyInvitation, FamilyLink, FamilySessionShare, Patient, User

router = APIRouter(prefix="/v1/family", tags=["family"])
CurrentActor = Annotated[Actor, Depends(current_actor)]
Database = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=S.FamilyHomeOut)
async def home(response: Response, actor: CurrentActor, db: Database):
    response.headers["Cache-Control"] = "private, no-store"
    if actor.role not in ("patient", "caregiver"):
        raise not_found()
    membership = (
        FamilyLink.patient_id == actor.user.patient_id
        if actor.role == "patient"
        else FamilyLink.caregiver_id == actor.id
    )
    links = (
        await db.scalars(
            select(FamilyLink)
            .join(Patient, Patient.id == FamilyLink.patient_id)
            .where(membership, Patient.org_id == actor.user.org_id, FamilyLink.status != "revoked")
            .order_by(FamilyLink.id)
        )
    ).all()
    active_links = [r.id for r in links if r.status == "active"]
    agents = await db.scalars(
        select(FamilyAgent)
        .where(FamilyAgent.link_id.in_(active_links), FamilyAgent.deleted_at.is_(None))
        .order_by(FamilyAgent.id)
    )
    invitations = []
    if actor.role == "patient":
        invitations = (
            await db.scalars(
                select(FamilyInvitation)
                .where(
                    FamilyInvitation.patient_id == actor.user.patient_id,
                    FamilyInvitation.expires_at > await now(db),
                    FamilyInvitation.consumed_at.is_(None),
                    FamilyInvitation.cancelled_at.is_(None),
                )
                .order_by(FamilyInvitation.expires_at)
            )
        ).all()
    pending_voices = 0
    if actor.role == "caregiver":
        # Count personal voice lifecycle state even after its agent or family link is hidden.
        # Active clones may also have cleanup reservations; those are not deletion requests.
        pending_voices = await db.scalar(
            select(func.count(FamilyAgent.id)).where(
                FamilyAgent.caregiver_id == actor.id,
                FamilyAgent.voice_status == "deleting",
            )
        )
    review_page = await F.patient_reviews(db, actor) if actor.role == "patient" and active_links else None
    return S.FamilyHomeOut(
        pending_voice_deletions=pending_voices,
        links=[await F.link_out(db, link, actor) for link in links],
        agents=[await F.agent_out(db, a, actor) for a in agents],
        invitations=[S.FamilyInvitationOut.model_validate(i) for i in invitations],
        reviewable_sessions=review_page.sessions if review_page else [],
        reviewable_sessions_next=review_page.next_before if review_page else None,
    )


@router.get("/reviews", response_model=S.FamilyReviewPage)
async def list_reviews(
    response: Response, actor: CurrentActor, db: Database, before: uuid.UUID | None = None
):
    response.headers["Cache-Control"] = "private, no-store"
    return await F.patient_reviews(db, actor, before)


@router.post("/invitations", response_model=S.FamilyInvitationCode, status_code=201)
async def invite(response: Response, actor: CurrentActor, db: Database):
    F.require_role(actor, "patient")
    response.headers["Cache-Control"] = "no-store"
    code = secrets.token_urlsafe(18)
    i = FamilyInvitation(
        patient_id=actor.user.patient_id,
        code_hash=sha256(code),
        expires_at=await now(db) + timedelta(hours=24),
    )
    db.add(i)
    await db.flush()
    await audit(db, actor.id, "family.invite", "family_invitation", i.id)
    await db.commit()
    return S.FamilyInvitationCode(id=i.id, expires_at=i.expires_at, code=code)


@router.delete("/invitations/{invitation_id}", status_code=204)
async def cancel_invite(invitation_id: uuid.UUID, actor: CurrentActor, db: Database):
    F.require_role(actor, "patient")
    inv = await db.scalar(
        select(FamilyInvitation)
        .where(FamilyInvitation.id == invitation_id, FamilyInvitation.patient_id == actor.user.patient_id)
        .with_for_update()
    )
    if not inv or inv.consumed_at:
        raise not_found()
    inv.cancelled_at = await now(db)
    await audit(db, actor.id, "family.invite.cancel", "family_invitation", inv.id)
    await db.commit()
    return Response(status_code=204)


@router.post("/invitations/accept", response_model=S.FamilyLinkOut)
async def accept(req: S.FamilyAccept, actor: CurrentActor, db: Database):
    F.require_role(actor, "caregiver")
    moment = await now(db)
    u = await db.scalar(select(User).where(User.id == actor.id).with_for_update())
    inv = await db.scalar(
        select(FamilyInvitation)
        .where(
            FamilyInvitation.code_hash == sha256(req.code),
            FamilyInvitation.expires_at > moment,
            FamilyInvitation.consumed_at.is_(None),
            FamilyInvitation.cancelled_at.is_(None),
        )
        .with_for_update()
    )
    if inv is None:
        raise not_found("invitation")
    patient = await db.get(Patient, inv.patient_id)
    if u.org_id is not None and u.org_id != patient.org_id:
        raise not_found("invitation")
    existing = await db.scalar(
        select(FamilyLink).where(
            FamilyLink.patient_id == patient.id,
            FamilyLink.caregiver_id == u.id,
            FamilyLink.status.in_(("pending", "active")),
        )
    )
    if existing:
        raise conflict("already_linked", "A request or active link already exists for this account.")
    u.org_id = patient.org_id
    inv.consumed_at = moment
    link = FamilyLink(
        patient_id=patient.id,
        caregiver_id=u.id,
        grants=S.FamilyGrants().model_dump(),
        grant_epochs={},
        grant_since={},
    )
    db.add(link)
    await db.flush()
    await audit(db, actor.id, "family.invite.claim", "family_link", link.id)
    await F.notify_family(db, link.id)
    await db.commit()
    return await F.link_out(db, link, actor)


@router.post("/links/{link_id}/confirm", response_model=S.FamilyLinkOut)
async def confirm(
    link_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    F.require_role(actor, "patient")
    link = await F.member_link(db, actor, link_id, lock=True, active=False)
    F.check_version(link, req.expected_version)
    if link.status != "pending":
        raise conflict("not_pending", "This request is no longer pending.")
    link.status = "active"
    link.version += 1
    await audit(db, actor.id, "family.link.confirm", "family_link", link.id, entity_version=link.version)
    await F.notify_family(db, link.id)
    await F.notify_clinic_sharing(db, link.patient_id)
    await db.commit()
    return await F.link_out(db, link, actor)


@router.post("/links/{link_id}/revoke", response_model=S.FamilyLinkOut)
async def revoke(
    link_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    from ..domain.companion import end_family_sessions
    from ..domain.family_voice import request_voice_deletion

    link = await F.member_link(db, actor, link_id, lock=True, active=False)
    if link.status == "revoked":
        return await F.link_out(db, link, actor)
    F.check_version(link, req.expected_version)
    was_active = link.status == "active"
    await F.withdraw_releases(db, link.id, recaps=True, transcripts=True)
    link.status = "revoked"
    link.grants = S.FamilyGrants().model_dump()
    link.grant_since = {}
    link.version += 1
    agents = (
        await db.scalars(
            select(FamilyAgent)
            .where(FamilyAgent.link_id == link.id, FamilyAgent.deleted_at.is_(None))
            .with_for_update()
        )
    ).all()
    for agent in agents:
        agent.enabled = False
        agent.patient_voice_consent = False
        await request_voice_deletion(db, agent)
        agent.version += 1
    await end_family_sessions(db, link_id=link.id, reason="family_link_revoked")
    await audit(db, actor.id, "family.link.revoke", "family_link", link.id, entity_version=link.version)
    await F.notify_family(db, link.id)
    if was_active:
        await F.notify_clinic_sharing(db, link.patient_id)
    await db.commit()
    return await F.link_out(db, link, actor)


@router.patch("/links/{link_id}/grants", response_model=S.FamilyLinkOut)
async def grants(
    link_id: uuid.UUID,
    req: S.FamilyGrantUpdate,
    actor: CurrentActor,
    db: Database,
):
    F.require_role(actor, "patient")
    link = await F.member_link(db, actor, link_id, lock=True)
    F.check_version(link, req.expected_version)
    values = req.grants.model_dump()
    epochs, since = dict(link.grant_epochs), dict(link.grant_since)
    moment = (await now(db)).isoformat()
    if values != link.grants:
        for category in F.CATEGORIES:
            if values[category] != bool(link.grants.get(category)):
                epochs[category] = epochs.get(category, 0) + 1
                if values[category]:
                    since[category] = moment
                else:
                    since.pop(category, None)
        await F.withdraw_releases(
            db,
            link.id,
            recaps=bool(link.grants.get("summaries") and not values["summaries"]),
            transcripts=bool(link.grants.get("transcripts") and not values["transcripts"]),
        )
        link.grants, link.grant_epochs, link.grant_since = values, epochs, since
        link.version += 1
        await audit(db, actor.id, "family.grants.update", "family_link", link.id, entity_version=link.version)
        await F.notify_family(db, link.id)
        await F.notify_clinic_sharing(db, link.patient_id)
    await db.commit()
    return await F.link_out(db, link, actor)


@router.post("/links/{link_id}/agents", response_model=S.FamilyAgentOut, status_code=201)
async def create_agent(
    link_id: uuid.UUID,
    req: S.FamilyAgentCreate,
    actor: CurrentActor,
    db: Database,
):
    F.require_role(actor, "caregiver")
    link = await F.member_link(db, actor, link_id, lock=True)
    if await db.scalar(
        select(FamilyAgent.id).where(FamilyAgent.link_id == link.id, FamilyAgent.deleted_at.is_(None))
    ):
        raise conflict("agent_exists", "This link already has a companion.")
    agent = FamilyAgent(link_id=link.id, caregiver_id=actor.id, name=req.name)
    db.add(agent)
    await db.flush()
    await audit(db, actor.id, "family.agent.create", "family_agent", agent.id)
    await F.notify_family(db, link.id)
    await db.commit()
    return await F.agent_out(db, agent, actor)


@router.patch("/agents/{agent_id}", response_model=S.FamilyAgentOut)
async def update_agent(
    agent_id: uuid.UUID,
    req: S.FamilyAgentUpdate,
    actor: CurrentActor,
    db: Database,
):
    from ..domain.companion import end_family_sessions

    agent = await F.owner_agent(db, actor, agent_id)
    F.check_version(agent, req.expected_version)
    if req.name is not None:
        agent.name = req.name
    if req.enabled is not None:
        agent.enabled = req.enabled
        if not req.enabled:
            agent.patient_voice_consent = False
            await end_family_sessions(db, agent_id=agent.id, reason="family_agent_disabled")
    agent.version += 1
    await audit(db, actor.id, "family.agent.update", "family_agent", agent.id, entity_version=agent.version)
    await F.notify_family(db, agent.link_id)
    await db.commit()
    return await F.agent_out(db, agent, actor)


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(
    agent_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    from ..domain.companion import end_family_sessions
    from ..domain.family_voice import request_voice_deletion

    agent = await F.owner_agent(db, actor, agent_id)
    F.check_version(agent, req.expected_version)
    agent.deleted_at = await now(db)
    agent.enabled = False
    agent.patient_voice_consent = False
    await request_voice_deletion(db, agent)
    await end_family_sessions(db, agent_id=agent.id, reason="family_agent_deleted")
    agent.version += 1
    await audit(db, actor.id, "family.agent.delete", "family_agent", agent.id, entity_version=agent.version)
    await F.notify_family(db, agent.link_id)
    await db.commit()
    return Response(status_code=204)


@router.post("/agents/{agent_id}/voice-consent", response_model=S.FamilyAgentOut)
async def voice_consent(
    agent_id: uuid.UUID,
    req: S.FamilyVoiceConsent,
    actor: CurrentActor,
    db: Database,
):
    from ..domain.companion import end_family_sessions

    F.require_role(actor, "patient")
    lid = await db.scalar(select(FamilyAgent.link_id).where(FamilyAgent.id == agent_id))
    if lid is None:
        raise not_found()
    link = await F.member_link(db, actor, lid, lock=True)
    agent = await db.scalar(
        select(FamilyAgent)
        .where(FamilyAgent.id == agent_id, FamilyAgent.link_id == link.id, FamilyAgent.deleted_at.is_(None))
        .with_for_update()
    )
    if agent is None:
        raise not_found()
    F.check_version(agent, req.expected_version)
    if req.allow and (
        not agent.enabled
        or agent.voice_status != "ready"
        or not agent.provider_voice_id
        or agent.provider_voice_id.startswith("fixture-")
    ):
        raise conflict("family_voice_unavailable", "This voice is not available.")
    agent.patient_voice_consent = req.allow
    agent.version += 1
    if not req.allow:
        await end_family_sessions(db, agent_id=agent.id, reason="family_voice_revoked", voice_only=True)
    await audit(
        db,
        actor.id,
        "family.voice.allow" if req.allow else "family.voice.withdraw",
        "family_agent",
        agent.id,
        entity_version=agent.version,
    )
    await F.notify_family(db, link.id)
    await db.commit()
    return await F.agent_out(db, agent, actor)


@router.get("/links/{link_id}/shared", response_model=S.FamilySharedOut)
async def shared(
    link_id: uuid.UUID,
    response: Response,
    actor: CurrentActor,
    db: Database,
):
    response.headers["Cache-Control"] = "private, no-store"
    link = await F.member_link(db, actor, link_id, lock=True)
    return await F.shared_data(db, link)


@router.get("/sessions/{session_id}/review", response_model=S.FamilyReviewOut)
async def review(
    session_id: uuid.UUID,
    response: Response,
    actor: CurrentActor,
    db: Database,
):
    response.headers["Cache-Control"] = "private, no-store"
    return await F.review_out(db, *await F.patient_review_context(db, actor, session_id))


@router.post("/sessions/{session_id}/share", response_model=S.FamilyReviewOut)
async def publish(
    session_id: uuid.UUID,
    req: S.FamilyRelease,
    actor: CurrentActor,
    db: Database,
):
    link, sess, share = await F.patient_review_context(db, actor, session_id)
    before = await F.review_out(db, link, sess, share)
    if not secrets.compare_digest(before.review_token, req.review_token):
        raise conflict("review_changed", "The sharing choices or content changed. Review them again.")
    if (req.share_recap and not before.can_share_recap) or (
        req.share_transcript and not before.can_share_transcript
    ):
        raise conflict(
            "family_share_unavailable", "The sharing permission for this session is no longer active."
        )
    if share is None:
        share = FamilySessionShare(session_id=sess.id)
        db.add(share)
    moment = await now(db)
    share.recap_text = before.recap if req.share_recap else None
    share.recap_shared_at = (share.recap_shared_at or moment) if req.share_recap else None
    share.transcript_shared_at = (share.transcript_shared_at or moment) if req.share_transcript else None
    await audit(db, actor.id, "family.session.share", "companion_session", sess.id)
    await F.notify_family(db, link.id)
    await db.commit()
    return await F.review_out(db, link, sess, share)
