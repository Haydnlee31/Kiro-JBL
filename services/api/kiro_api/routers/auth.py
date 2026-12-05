from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai.adapters import AIUnavailable, text_ai
from ..ai.voice import create_replicated_voice, delete_replicated_voice, preview_replicated_voice
from ..auth import SESSION_COOKIE, Actor, create_session, current_actor, mint_ws_ticket
from ..config import get_settings
from ..core import AppError, audit, clock_info, get_state, hash_password, sha256, verify_password
from ..db import get_db
from ..languages import capabilities
from ..models import AuthSession, Patient, User

router = APIRouter(prefix="/v1", tags=["auth"])
CurrentActor = Annotated[Actor, Depends(current_actor)]
Database = Annotated[AsyncSession, Depends(get_db)]

_DUMMY_HASH = hash_password("kiro-timing-equaliser")
STAFF_CAPS = ["chat", "answer_calls", "view_patient_context", "draft_review", "approve", "schedule", "reminders"]
PATIENT_CAPS = ["chat", "call_nurse", "read_aloud", "manage_family"]
CAREGIVER_CAPS = ["manage_family_agent", "read_shared_family_data"]


async def _me(db: AsyncSession, actor: Actor) -> S.Me:
    lang = "en"
    if actor.user.patient_id:
        p = await db.get(Patient, actor.user.patient_id)
        lang = p.preferred_language
    return S.Me(
        id=actor.id, display_name=actor.user.display_name, role=actor.role, patient_id=actor.user.patient_id,
        preferred_language=lang, capabilities={"patient": PATIENT_CAPS, "caregiver": CAREGIVER_CAPS,
                                               "nurse": STAFF_CAPS, "doctor": STAFF_CAPS}[actor.role],
        csrf_token=actor.session.csrf_token,
    )


@router.post("/auth/login", response_model=S.Me)
async def login(req: S.LoginRequest, request: Request, response: Response, db: Database) -> S.Me:
    user = (await db.execute(select(User).where(User.email == req.email.lower().strip()))).scalar_one_or_none()
    # Always run the KDF so response time does not reveal whether an email exists.
    ok = verify_password(req.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok:
        raise AppError(401, "invalid_credentials", "Email or password is incorrect.")
    return await _sign_in(db, user, request, response)


@router.get("/auth/demo-options", response_model=S.DemoSignInOptions)
async def demo_options(response: Response, db: Database) -> S.DemoSignInOptions:
    # Only a fixture installation marker is public. Never search self-registered accounts here.
    response.headers["Cache-Control"] = "no-store"
    fixture = await get_state(db, "seeded_family_example")
    return S.DemoSignInOptions(family_example=fixture.get("available") is True)


@router.post("/auth/caregiver/signup", response_model=S.Me, status_code=201)
async def signup_caregiver(req: S.CaregiverSignup, request: Request, response: Response, db: Database):
    # Users may register only this role. Clinic membership and patient data are granted separately by invitation.
    user = User(email=req.email.lower().strip(), display_name=req.display_name, role="caregiver",
                password_hash=hash_password(req.password), org_id=None, patient_id=None)
    db.add(user)
    await db.flush()
    await audit(db, user.id, "family.signup", "user", user.id)
    return await _sign_in(db, user, request, response)


async def _retire_browser_session(db: AsyncSession, token_hash: str) -> None:
    user_id = await db.scalar(
        delete(AuthSession).where(AuthSession.token_hash == token_hash).returning(AuthSession.user_id)
    )
    if user_id is None:
        return
    other_devices = select(AuthSession.id).where(
        AuthSession.user_id == user_id, AuthSession.expires_at > datetime.now(UTC)
    )
    # After the last sign-out a nurse cannot take a call. Preserve presence on other signed-in devices.
    await db.execute(update(User).where(User.id == user_id, ~other_devices.exists()).values(last_seen_at=None))


async def _sign_in(db: AsyncSession, user: User, request: Request, response: Response) -> S.Me:
    previous = request.cookies.get(SESSION_COOKIE)
    if previous:
        # Rotate just this browser's identity. A copied old cookie or existing ticket must
        # not keep the previous staff or family session alive after an account change.
        await _retire_browser_session(db, sha256(previous))
    token, sess = await create_session(db, user)
    await audit(db, user.id, "auth.login", "user", user.id)
    await db.commit()
    s = get_settings()
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=s.web_origin.startswith("https"),
                        max_age=s.session_ttl_hours * 3600, path="/")
    return await _me(db, Actor(user=user, session=sess))


@router.post("/auth/logout")
async def logout(response: Response, actor: CurrentActor, db: Database) -> dict:
    await _retire_browser_session(db, actor.session.token_hash)
    await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=S.Me)
async def me(response: Response, actor: CurrentActor, db: Database) -> S.Me:
    response.headers["Cache-Control"] = "private, no-store"
    return await _me(db, actor)


@router.patch("/me/preferences", response_model=S.Me)
async def preferences(req: S.PreferencesRequest, actor: CurrentActor, db: Database):
    """Patients choose their preferred language. Experimental languages require the configured opt-in route."""
    if actor.role != "patient":
        raise AppError(422, "not_applicable", "Staff language preferences are not configurable in this prototype.")
    status_of = {c["code"]: c["status"] for c in capabilities(get_settings())}
    if status_of.get(req.preferred_language) not in ("supported", "experimental"):
        raise AppError(409, "language_unavailable", "That language is not available yet.")
    p = (await db.execute(select(Patient).where(Patient.id == actor.user.patient_id).with_for_update())).scalar_one()
    p.preferred_language = req.preferred_language
    p.script = "Hans" if req.preferred_language == "zh" else "Latn"
    p.version += 1
    await audit(db, actor.id, "patient.preferences", "patient", p.id, entity_version=p.version)
    await db.commit()
    return await _me(db, actor)


@router.post("/events/ticket", response_model=S.WsTicketOut)
async def ws_ticket(actor: CurrentActor) -> dict:
    s = get_settings()
    ws_base = s.api_base_url.replace("http://", "ws://").replace("https://", "wss://")
    return {"ticket": mint_ws_ticket(actor.id, actor.session.id), "url": f"{ws_base}/v1/events"}


@router.get("/status", response_model=S.ServiceStatus)
async def status(actor: CurrentActor, db: Database) -> S.ServiceStatus:
    """Staff see diagnostics; patients get the same shape with provider details removed."""
    s = get_settings()
    ai = text_ai()
    hb = await get_state(db, "worker_heartbeat")
    hb_at = datetime.fromisoformat(hb["at"]) if hb.get("at") else None
    available = ai.mode == "mock" or s.live_ai_configured
    staff = actor.is_staff
    return S.ServiceStatus(
        ai_mode=ai.mode, ai_available=available, ai_detail=ai.detail if staff else "",
        transcription_model=(s.gemini_transcription_model if s.live_ai_configured else "mock") if staff else None,
        text_model=(s.gemini_orchestrator_model if s.live_ai_configured else "mock") if staff else None,
        tts_enabled=s.tts_enabled and s.live_ai_configured, media_available=s.media_configured,
        scheduling_provider=s.scheduling_provider, delivery_provider=s.delivery_provider,
        languages=[S.LanguageCapability(**c) for c in capabilities(s)], clock=await clock_info(db),
        worker_heartbeat_at=hb_at,
        caption_latency=_latency() if staff else None,
    )


def _latency() -> dict | None:
    try:
        from kiro_worker.metrics import summary

        return summary()
    except Exception:
        return None


# ---------------------------------------------------------------- personal Gemini Voice Replication


class ReplicateVoiceRequest(BaseModel):
    source_audio_b64: str = Field(..., min_length=100)
    consent_audio_b64: str = Field(..., min_length=100)


class PreviewVoiceRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)
    language: str = "en"


class MyVoiceOut(BaseModel):
    has_voice: bool
    voice_id: str | None = None
    live_available: bool


@router.get("/me/voice", response_model=MyVoiceOut)
async def get_my_voice(actor: CurrentActor) -> MyVoiceOut:
    s = get_settings()
    vid = actor.user.replicated_voice_id
    return MyVoiceOut(has_voice=bool(vid), voice_id=vid, live_available=s.live_ai_configured)


@router.post("/me/voice/replicate", response_model=MyVoiceOut)
async def replicate_my_voice(req: ReplicateVoiceRequest, actor: CurrentActor, db: Database) -> MyVoiceOut:
    """Clone the signed-in user's own voice via Gemini Voice Replication for cross-lingual live call translation."""
    s = get_settings()
    try:
        src = base64.b64decode(req.source_audio_b64)
        con = base64.b64decode(req.consent_audio_b64)
    except Exception as e:
        raise AppError(422, "invalid_audio", "Audio recordings must be valid base64 WAV data.") from e
    if len(src) < 4000 or len(con) < 4000:
        raise AppError(422, "audio_too_short", "Please record clear reference and consent audio clips.")
    if len(src) > 15_000_000 or len(con) > 10_000_000:
        raise AppError(422, "audio_too_large", "Audio clip is too large (keep reference under 30 seconds).")

    user = (await db.execute(select(User).where(User.id == actor.id).with_for_update())).scalar_one()
    old_vid = user.replicated_voice_id
    try:
        new_vid = await create_replicated_voice(src, con, f"Kiro {user.display_name}", s)
    except AIUnavailable as e:
        raise AppError(503, "voice_replication_failed", str(e)) from e

    user.replicated_voice_id = new_vid
    await audit(db, actor.id, "user.voice.replicate", "user", actor.id)
    await db.commit()
    if old_vid and old_vid != new_vid:
        await delete_replicated_voice(old_vid, s)
    return MyVoiceOut(has_voice=True, voice_id=new_vid, live_available=s.live_ai_configured)


@router.post("/me/voice/preview", responses={200: {"content": {"audio/wav": {}}}})
async def preview_my_voice(req: PreviewVoiceRequest, actor: CurrentActor) -> Response:
    vid = actor.user.replicated_voice_id
    if not vid:
        raise AppError(404, "no_replicated_voice", "Record your voice first before previewing.")
    try:
        wav = await preview_replicated_voice(vid, req.text, req.language, get_settings())
    except AIUnavailable as e:
        raise AppError(503, "voice_preview_failed", str(e)) from e
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})


@router.delete("/me/voice", response_model=MyVoiceOut)
async def delete_my_voice(actor: CurrentActor, db: Database) -> MyVoiceOut:
    s = get_settings()
    user = (await db.execute(select(User).where(User.id == actor.id).with_for_update())).scalar_one()
    old_vid = user.replicated_voice_id
    user.replicated_voice_id = None
    await audit(db, actor.id, "user.voice.delete", "user", actor.id)
    await db.commit()
    if old_vid:
        await delete_replicated_voice(old_vid, s)
    return MyVoiceOut(has_voice=False, voice_id=None, live_available=s.live_ai_configured)
