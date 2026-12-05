"""Caregiver-only enrollment, fixed preview, and revocable use of a link-specific voice."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai import inworld
from ..ai.adapters import AIUnavailable
from ..auth import Actor, current_actor
from ..config import get_settings
from ..core import AppError, audit, conflict, invalid, not_found
from ..db import get_db
from ..domain.family import notify_family, own_agent, owner_agent
from ..domain.family_voice import lock_enrollment, request_voice_deletion, schedule_cleanup
from ..models import AuthSession, FamilyAgent, FamilyVoiceDeletion

router = APIRouter(prefix="/v1/family", tags=["family voice"])


CurrentActor = Annotated[Actor, Depends(current_actor)]
Database = Annotated[AsyncSession, Depends(get_db)]


def unavailable():
    return AppError(503, "family_voice_unavailable", "Voice is unavailable. You can still type.")


def current(agent, expected):
    if agent.version != expected:
        raise conflict("version_conflict", "This companion changed. Refresh and try again.")


@router.get("/voice-capabilities", response_model=S.VoiceCapabilities)
async def capabilities(actor: CurrentActor):
    if actor.role not in ("patient", "caregiver"):
        raise not_found()
    settings = get_settings()
    mode = inworld.voice_mode(settings)
    if (
        actor.role == "patient"
        and mode == "live"
        and not (settings.live_ai_configured and settings.media_configured)
    ):
        mode = "unavailable"
    return S.VoiceCapabilities(mode=mode)


@router.post("/agents/{agent_id}/voice/enroll", status_code=204)
async def enroll(
    agent_id: uuid.UUID,
    req: S.VoiceEnrollment,
    actor: CurrentActor,
    db: Database,
):
    settings = get_settings()
    await lock_enrollment(db)
    agent = await owner_agent(db, actor, agent_id, lock=True)
    current(agent, req.expected_version)
    mode = inworld.voice_mode(settings)
    if mode == "unavailable":
        raise unavailable()
    if agent.voice_status not in ("none", "deleted"):
        raise conflict("voice_exists", "Remove the current voice before enrolling again.")
    if mode == "fixture":
        if not req.use_fixture or req.audio_wav_base64 is not None:
            raise invalid(
                "fixture_required", "Choose the sample voice. Demo enrollment uses a synthetic fixture."
            )
        sample = ""
    else:
        if req.use_fixture or not req.audio_wav_base64:
            raise invalid("recording_required", "Record your own voice to enroll.")
        sample = inworld.validated_wav(req.audio_wav_base64.get_secret_value())
    req.audio_wav_base64 = None
    key = inworld.enrollment_key(mode == "fixture")
    agent.enrollment_key, agent.voice_status = key, "enrolling"
    agent.voice_consented_at = datetime.now(UTC)
    agent.patient_voice_consent = False
    agent.voice_previewed_at = None
    agent.voice_previously_enabled = False
    agent.voice_version += 1
    agent.version += 1
    await schedule_cleanup(db, agent, delay=300)
    await audit(
        db,
        actor.id,
        "family.voice.enrollment_consent.v1",
        "family_agent",
        agent.id,
        entity_version=agent.voice_version,
    )
    await notify_family(db, agent.link_id)
    await db.commit()
    # The reservation survives a lost connection, and revocation can proceed while the provider is busy.
    voice_id = None
    rejected = False
    try:
        voice_id = (
            key
            if mode == "fixture"
            else await asyncio.wait_for(inworld.clone_voice(key, sample, req.language, settings), timeout=60)
        )
    except inworld.EnrollmentRejected:
        rejected = True
    except (AIUnavailable, httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError):
        pass
    finally:
        del sample
    agent = await db.scalar(
        select(FamilyAgent)
        .where(FamilyAgent.id == agent_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    job = await db.scalar(
        select(FamilyVoiceDeletion).where(FamilyVoiceDeletion.enrollment_key == key).with_for_update()
    )
    assert job is not None and agent is not None
    if rejected:
        # An explicit validation/auth rejection created no clone. No sample needs to be retained
        # or retried. Network errors and ambiguous replies continue through durable cleanup.
        job.status, job.provider_voice_id = "done", None
        if agent.enrollment_key == key:
            agent.voice_status, agent.enrollment_key, agent.provider_voice_id = "deleted", None, None
            agent.voice_consented_at = agent.voice_previewed_at = None
            agent.version += 1
            await notify_family(db, agent.link_id)
        await db.commit()
        raise unavailable()
    if voice_id is not None:
        job.provider_voice_id = voice_id
    if agent.voice_status != "enrolling" or agent.enrollment_key != key or agent.deleted_at is not None:
        if voice_id:
            # Invalidate any in-flight lookup lease. The exact returned ID now needs deletion.
            job.status, job.next_attempt_at = "pending", datetime.now(UTC)
        await db.commit()
        raise conflict("enrollment_cancelled", "Enrollment was cancelled.")
    if not voice_id:
        agent.voice_status = "deleting"
        agent.voice_consented_at = None
        job.next_attempt_at = datetime.now(UTC)
    else:
        agent.voice_status, agent.provider_voice_id = "paused", voice_id
        job.status, job.provider_voice_id = "done", None
    agent.version += 1
    await notify_family(db, agent.link_id)
    await db.commit()
    if not voice_id:
        raise unavailable()


@router.post(
    "/agents/{agent_id}/voice/preview",
    response_class=Response,
    responses={200: {"content": {"audio/wav": {}}}},
)
async def preview(
    agent_id: uuid.UUID,
    actor: CurrentActor,
    db: Database,
    req: S.PreviewLanguage | None = None,
):
    agent = await owner_agent(db, actor, agent_id, lock=False)
    if (
        agent.voice_status not in ("paused", "ready")
        or not agent.voice_consented_at
        or not agent.provider_voice_id
    ):
        raise conflict("voice_not_ready", "Enroll your voice before previewing it.")
    ident, generation = agent.provider_voice_id, agent.voice_version
    owner_id, session_id = actor.id, actor.session.id
    await db.commit()
    try:
        audio = await inworld.preview(ident, req.language if req else "en", get_settings())
    except (AIUnavailable, httpx.HTTPError, ValueError, OSError):
        raise unavailable() from None
    db.expire_all()
    # Synthesis can finish after this shared browser has signed in to a different account.
    authorized = await db.scalar(select(AuthSession.id).where(
        AuthSession.id == session_id, AuthSession.user_id == owner_id, AuthSession.expires_at > datetime.now(UTC),
    ))
    if not authorized:
        raise AppError(401, "unauthenticated", "Please sign in.")
    # The link and consent may also have changed while generating audio.
    await db.refresh(actor.user)
    agent = await owner_agent(db, actor, agent_id, lock=True)
    if agent.voice_version != generation or agent.voice_status not in ("ready", "paused"):
        raise conflict("voice_changed", "The voice changed. Refresh the companion.")
    agent.voice_previewed_at = datetime.now(UTC)
    await db.commit()
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/agents/{agent_id}/voice/resume", status_code=204)
async def resume(
    agent_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    agent = await owner_agent(db, actor, agent_id, lock=True)
    current(agent, req.expected_version)
    if agent.voice_status != "paused" or not agent.voice_previewed_at or not agent.voice_consented_at:
        raise conflict("preview_required", "Preview the enrolled voice before enabling it.")
    fixture = bool(agent.provider_voice_id and agent.provider_voice_id.startswith("fixture-"))
    if (
        not agent.provider_voice_id
        or (fixture and inworld.voice_mode(get_settings()) != "fixture")
        or (not fixture and not inworld.family_voice(agent.provider_voice_id))
    ):
        raise unavailable()
    agent.voice_status = "ready"
    agent.voice_previously_enabled = True
    agent.version += 1
    await audit(db, actor.id, "family.voice.enable", "family_agent", agent.id)
    await notify_family(db, agent.link_id)
    await db.commit()


@router.post("/agents/{agent_id}/voice/pause", status_code=204)
async def pause(
    agent_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    agent = await owner_agent(db, actor, agent_id, lock=True)
    current(agent, req.expected_version)
    if agent.voice_status != "ready":
        raise conflict("voice_not_ready", "This voice is already unavailable.")
    agent.voice_status = "paused"
    agent.patient_voice_consent = False
    agent.voice_version += 1
    agent.version += 1
    from ..domain.companion import end_family_sessions

    await end_family_sessions(db, agent_id=agent.id, reason="voice_paused", voice_only=True)
    await audit(db, actor.id, "family.voice.pause", "family_agent", agent.id)
    await notify_family(db, agent.link_id)
    await db.commit()


@router.delete("/agents/{agent_id}/voice", status_code=204)
async def delete_voice(
    agent_id: uuid.UUID,
    req: S.FamilyVersion,
    actor: CurrentActor,
    db: Database,
):
    agent = await own_agent(db, actor, agent_id, lock=True, include_deleted=True)
    if agent.voice_status not in ("deleted", "deleting"):
        current(agent, req.expected_version)
    await request_voice_deletion(db, agent)
    await audit(db, actor.id, "family.voice.delete", "family_agent", agent.id)
    await db.commit()
