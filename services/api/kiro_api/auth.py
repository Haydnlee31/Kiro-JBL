"""Authentication (HttpOnly session cookie + double-submit CSRF) and server-side authorization scoping."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .core import AppError, forbidden, not_found, sha256
from .db import get_db
from .models import AuthSession, Conversation, Patient, StaffAssignment, User

SESSION_COOKIE = "kiro_session"
CSRF_HEADER = "x-kiro-csrf"
STAFF_ROLES = ("nurse", "doctor")


@dataclass
class Actor:
    user: User
    session: AuthSession

    @property
    def id(self) -> uuid.UUID:
        return self.user.id

    @property
    def role(self) -> str:
        return self.user.role

    @property
    def is_staff(self) -> bool:
        return self.user.role in STAFF_ROLES


async def create_session(db: AsyncSession, user: User) -> tuple[str, AuthSession]:
    token = secrets.token_urlsafe(32)
    s = AuthSession(
        token_hash=sha256(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(24),
        expires_at=datetime.now(UTC) + timedelta(hours=get_settings().session_ttl_hours),
    )
    db.add(s)
    await db.flush()
    return token, s


async def _actor_from_token(db: AsyncSession, token: str | None) -> Actor | None:
    if not token:
        return None
    s = (await db.execute(select(AuthSession).where(AuthSession.token_hash == sha256(token)))).scalar_one_or_none()
    if s is None or s.expires_at < datetime.now(UTC):
        return None
    user = await db.get(User, s.user_id)
    return Actor(user=user, session=s) if user else None


async def current_actor(request: Request, db: AsyncSession = Depends(get_db)) -> Actor:
    actor = await _actor_from_token(db, request.cookies.get(SESSION_COOKIE))
    if actor is None:
        raise AppError(401, "unauthenticated", "Please sign in.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        settings = get_settings()
        origin = request.headers.get("origin")
        if origin and origin not in settings.allowed_origins and origin != settings.api_base_url:
            raise forbidden("Request origin not allowed.")
        if not hmac.compare_digest(request.headers.get(CSRF_HEADER, ""), actor.session.csrf_token):
            raise AppError(403, "csrf_failed", "Security check failed. Refresh and try again.")
    return actor


async def staff_actor(actor: Actor = Depends(current_actor)) -> Actor:
    if not actor.is_staff:
        # Patients get the same 404 shape as missing records for staff-only resources.
        raise not_found()
    return actor


# ---------------------------------------------------------------- scoping


async def staff_can_access_patient(db: AsyncSession, actor: Actor, patient_id: uuid.UUID) -> bool:
    if not actor.is_staff:
        return False
    row = (
        await db.execute(
            select(StaffAssignment.id)
            .join(Patient, Patient.id == StaffAssignment.patient_id)
            .where(
                StaffAssignment.staff_user_id == actor.id,
                StaffAssignment.patient_id == patient_id,
                Patient.org_id == actor.user.org_id,
            )
        )
    ).first()
    return row is not None


async def authorized_conversation(
    db: AsyncSession, actor: Actor, conversation_id: uuid.UUID, lock: bool = False
) -> Conversation:
    q = select(Conversation).where(Conversation.id == conversation_id, Conversation.org_id == actor.user.org_id)
    if lock:
        q = q.with_for_update()
    conv = (await db.execute(q)).scalar_one_or_none()
    if conv is None:
        raise not_found("conversation")
    if actor.role == "patient":
        if conv.patient_id != actor.user.patient_id:
            raise not_found("conversation")
    elif not await staff_can_access_patient(db, actor, conv.patient_id):
        raise not_found("conversation")
    return conv


async def authorized_patient_for_staff(db: AsyncSession, actor: Actor, patient_id: uuid.UUID) -> Patient:
    if not await staff_can_access_patient(db, actor, patient_id):
        raise not_found("patient")
    p = await db.get(Patient, patient_id)
    if p is None:
        raise not_found("patient")
    return p


async def accessible_conversation_ids(db: AsyncSession, user: User) -> list[uuid.UUID]:
    if user.role == "patient":
        q = select(Conversation.id).where(Conversation.patient_id == user.patient_id)
    elif user.role in STAFF_ROLES:
        q = (
            select(Conversation.id)
            .join(StaffAssignment, StaffAssignment.patient_id == Conversation.patient_id)
            .where(StaffAssignment.staff_user_id == user.id, Conversation.org_id == user.org_id)
        )
    else:
        return []
    return list((await db.execute(q)).scalars())


# ---------------------------------------------------------------- WebSocket tickets
# Short-lived HMAC ticket minted over the authenticated HTTP session, so the WS can live on another origin/port.


def mint_ws_ticket(user_id: uuid.UUID, session_id: uuid.UUID, ttl_s: int = 60) -> str:
    body = json.dumps({"u": str(user_id), "s": str(session_id), "exp": int(time.time()) + ttl_s}).encode()
    sig = hmac.new(get_settings().session_secret.encode(), body, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(body).decode().rstrip("=") + "." + base64.urlsafe_b64encode(sig).decode().rstrip("=")


def verify_ws_ticket(ticket: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    try:
        b64body, b64sig = ticket.split(".")
        body = base64.urlsafe_b64decode(b64body + "=" * (-len(b64body) % 4))
        sig = base64.urlsafe_b64decode(b64sig + "=" * (-len(b64sig) % 4))
        expect = hmac.new(get_settings().session_secret.encode(), body, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expect):
            return None
        data = json.loads(body)
        if data["exp"] < time.time():
            return None
        return uuid.UUID(data["u"]), uuid.UUID(data["s"])
    except Exception:
        return None
