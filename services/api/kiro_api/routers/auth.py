from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai.adapters import text_ai
from ..ai.routing import provider_key
from ..auth import SESSION_COOKIE, Actor, check_entry, create_session, current_actor, enabled_account, mint_ws_ticket
from ..config import deployment_settings, get_settings
from ..core import (
    AppError, audit, clock_info, get_state, hash_password, invalid, lock_one, not_found, set_state, sha256, verify_password,
)
from ..db import get_db
from ..domain import practice
from ..languages import capabilities, caption_route
from ..models import AuthSession, Organization, Patient, User

router = APIRouter(prefix="/v1", tags=["auth"])
CurrentActor = Annotated[Actor, Depends(current_actor)]
Database = Annotated[AsyncSession, Depends(get_db)]

_DUMMY_HASH = hash_password("kiro-timing-equaliser")
STAFF_CAPS = ["chat", "answer_calls", "view_patient_context", "draft_review", "approve", "schedule", "reminders"]
PATIENT_CAPS = ["chat", "call_nurse", "manage_family"]
CAREGIVER_CAPS = ["manage_family_agent", "read_shared_family_data"]


async def _me(db: AsyncSession, actor: Actor) -> S.Me:
    lang = "en"
    if actor.user.patient_id:
        p = await db.get(Patient, actor.user.patient_id)
        lang = p.preferred_language
    caps = {"patient": PATIENT_CAPS, "caregiver": CAREGIVER_CAPS, "nurse": STAFF_CAPS, "doctor": STAFF_CAPS}
    capabilities = list(caps[actor.role])
    settings = get_settings()
    trial = settings.app_env == "practice"
    if trial and "manage_family" in capabilities:
        capabilities.remove("manage_family")
    if actor.role == "patient" and settings.tts_enabled and settings.live_ai_configured:
        capabilities.append("read_aloud")
    if actor.role != "caregiver" and caption_route(settings, lang) == "supported":
        capabilities.append("live_captions")
    if actor.role == "patient" and settings.effective_scheduling != "disabled":
        capabilities.append("respond_to_offers")
    if settings.effective_scheduling == "disabled" and "schedule" in capabilities:
        capabilities.remove("schedule")
    if actor.is_staff and get_settings().may_switch_provider(actor.user.email):
        capabilities.append("manage_ai_provider")
    if actor.is_staff and get_settings().demo_controls:
        capabilities.append("demo_controls")
    return S.Me(
        id=actor.id, display_name=actor.user.display_name, role=actor.role, patient_id=actor.user.patient_id,
        preferred_language=lang, capabilities=capabilities,
        csrf_token=actor.session.csrf_token,
        session_expires_at=actor.session.expires_at,
        practice_expires_at=actor.session.expires_at if trial else None,
    )


@router.post("/auth/login", response_model=S.Me)
async def login(req: S.LoginRequest, request: Request, response: Response, db: Database) -> S.Me:
    check_entry(request, req.email)
    if get_settings().app_env == "practice":
        raise not_found()
    email = req.email.lower().strip()
    previous = request.cookies.get(SESSION_COOKIE)
    match = User.email == email
    if previous:
        prior_account = select(AuthSession.user_id).where(AuthSession.token_hash == sha256(previous))
        match = match | User.id.in_(prior_account)
    accounts = await db.scalars(
        select(User).where(match).order_by(User.id).with_for_update().execution_options(populate_existing=True)
    )
    user = next((account for account in accounts if account.email == email), None)
    # Always run the KDF so response time does not reveal whether an email exists.
    ok = await asyncio.to_thread(verify_password, req.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok or not enabled_account(user):
        raise AppError(401, "invalid_credentials", "Email or password is incorrect.")
    return await _sign_in(db, user, request, response)


async def _demo_users(db: AsyncSession) -> list[User]:
    if not get_settings().demo_controls:
        return []
    from ..seed import ACCOUNTS

    marker = await get_state(db, "seeded_demo")
    if not marker.get("org_id"):
        return []
    users = await db.scalars(select(User).where(
        User.org_id == uuid.UUID(marker["org_id"]), User.email.in_(ACCOUNTS.values()),
    ).order_by(User.role, User.email))
    return list(users)


@router.get("/auth/options")
async def sign_in_options(db: Database) -> S.SignInOptions:
    return S.SignInOptions(
        practice=get_settings().app_env == "practice",
        caregiver_signup=get_settings().app_env == "development",
        demo_accounts=[S.DemoAccount.model_validate(user) for user in await _demo_users(db)],
    )


@router.post("/auth/demo")
async def demo_login(req: S.DemoLoginRequest, request: Request, response: Response, db: Database) -> S.Me:
    check_entry(request)
    user = next((item for item in await _demo_users(db) if item.email == req.email), None)
    if not user:
        raise not_found()
    from ..seed import DEMO_PASSWORD

    if not await asyncio.to_thread(verify_password, DEMO_PASSWORD, user.password_hash):
        raise not_found()
    return await _sign_in(db, user, request, response)


@router.post("/auth/practice", status_code=201)
async def start_practice(req: S.PracticeStart, request: Request, response: Response, db: Database) -> S.Me:
    check_entry(request)
    workspace, user = await practice.create(db, req)
    return await _sign_in(db, user, request, response, workspace.expires_at)


@router.post("/auth/practice/switch")
async def switch_practice(actor: CurrentActor, request: Request, response: Response, db: Database) -> S.Me:
    workspace, user = await practice.switch(db, actor.user)
    return await _sign_in(db, user, request, response, workspace.expires_at)


@router.post("/auth/practice/pair")
async def pair_practice(actor: CurrentActor, db: Database) -> S.PracticePair:
    pairing = await practice.pair(db, actor.user)
    await db.commit()
    return pairing


@router.post("/auth/practice/join")
async def join_practice(req: S.PracticeJoin, request: Request, response: Response, db: Database) -> S.Me:
    check_entry(request)
    workspace, user = await practice.join(db, req.code)
    return await _sign_in(db, user, request, response, workspace.expires_at)


@router.get("/auth/demo-options", response_model=S.DemoSignInOptions)
async def demo_options(response: Response, db: Database) -> S.DemoSignInOptions:
    # Only a fixture installation marker is public. Never search self-registered accounts here.
    response.headers["Cache-Control"] = "no-store"
    fixture = await get_state(db, "seeded_family_example") if get_settings().demo_controls else {}
    return S.DemoSignInOptions(family_example=fixture.get("available") is True)


@router.post("/auth/caregiver/signup", response_model=S.Me, status_code=201)
async def signup_caregiver(req: S.CaregiverSignup, request: Request, response: Response, db: Database):
    check_entry(request, req.email)
    settings = get_settings()
    if settings.app_env != "development":
        raise not_found()
    email = req.email.lower().strip()
    if email.endswith("@practice.invalid") or (email.endswith("@demo.kiro") and not settings.demo_controls):
        raise invalid("invalid_email", "Use a personal email address.")
    # Users may register only this role. Clinic membership and patient data are granted separately by invitation.
    user = User(email=email, display_name=req.display_name, role="caregiver",
                password_hash=await asyncio.to_thread(hash_password, req.password), org_id=None, patient_id=None)
    db.add(user)
    await db.flush()
    await audit(db, user.id, "family.signup", "user", user.id)
    return await _sign_in(db, user, request, response)


async def _retire_browser_session(db: AsyncSession, token_hash: str) -> None:
    owner = select(AuthSession.user_id).where(AuthSession.token_hash == token_hash)
    await db.scalar(select(User.id).where(User.id.in_(owner)).with_for_update())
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


async def _sign_in(
    db: AsyncSession, user: User, request: Request, response: Response, expires_at: datetime | None = None,
) -> S.Me:
    if not enabled_account(user):
        raise AppError(401, "invalid_credentials", "Email or password is incorrect.")
    previous = request.cookies.get(SESSION_COOKIE)
    if previous:
        # Rotate just this browser's identity. A copied old cookie or existing ticket must
        # not keep the previous staff or family session alive after an account change.
        await _retire_browser_session(db, sha256(previous))
    token, sess = await create_session(db, user, expires_at)
    await audit(db, user.id, "auth.login", "user", user.id)
    await db.commit()
    s = get_settings()
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=s.web_origin.startswith("https"),
                        max_age=max(1, int((sess.expires_at - datetime.now(UTC)).total_seconds())), path="/")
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
        raise AppError(422, "not_applicable", "Only patients can change their preferred language.")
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
    ws_base = get_settings().ws_public_url
    return {"ticket": mint_ws_ticket(actor.id, actor.session.id), "url": f"{ws_base}/v1/events"}


def _require_provider_admin(actor: Actor) -> None:
    if not actor.is_staff or not actor.user.org_id or not get_settings().may_switch_provider(actor.user.email):
        raise not_found()


def _provider_options(provider: str | None) -> S.ProviderOptions:
    base = deployment_settings()
    return S.ProviderOptions(
        active=provider or base.ai_provider,
        default=base.ai_provider,
        configured=[name for name in ("gemini", "openai") if base.has_key(name)],
        overridden=provider is not None,
    )


@router.get("/settings/ai-provider")
async def provider_options(actor: CurrentActor, db: Database) -> S.ProviderOptions:
    _require_provider_admin(actor)
    selection = await get_state(db, provider_key(actor.user.org_id))
    return _provider_options(selection.get("provider"))


@router.patch("/settings/ai-provider")
async def set_provider(req: S.ProviderSelection, actor: CurrentActor, db: Database) -> S.ProviderOptions:
    _require_provider_admin(actor)
    provider = None if req.provider == "default" else req.provider
    options = _provider_options(provider)
    if options.active not in options.configured:
        raise AppError(409, "provider_unconfigured", "Add that provider's API key on the server first.")
    org_id = actor.user.org_id
    await lock_one(db, Organization, org_id)
    await set_state(db, provider_key(org_id), {"provider": provider})
    await audit(db, actor.id, f"ai.provider.{req.provider}", "organization", org_id)
    await db.commit()
    return options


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
        transcription_model=(s.ai_model("transcription") if s.ai_mode == "live" else "mock") if staff else None,
        text_model=(s.ai_model("orchestrator") if s.ai_mode == "live" else "mock") if staff else None,
        tts_enabled=s.tts_enabled and s.live_ai_configured, media_available=s.media_configured,
        scheduling_provider=s.effective_scheduling, delivery_provider=s.delivery_provider,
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
