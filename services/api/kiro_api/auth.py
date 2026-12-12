"""Authentication (HttpOnly session cookie + double-submit CSRF) and server-side authorization scoping."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai.routing import clinic_settings
from .config import get_settings, use_settings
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


def enabled_account(user: User) -> bool:
    settings = get_settings()
    if user.disabled_at is not None:
        return False
    if user.role == "caregiver" and settings.app_env == "production":
        if user.caregiver_verified_at is None or user.org_id is None:
            return False
    email = user.email.casefold()
    if email.endswith("@demo.kiro"):
        return settings.demo_controls
    return email.endswith("@practice.invalid") == (settings.app_env == "practice")


class AttemptLimiter:
    def __init__(self) -> None:
        self.attempts: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, label: str, limit: int) -> None:
        moment = time.monotonic()
        key = sha256(label)
        times = self.attempts.setdefault(key, deque())
        self.attempts.move_to_end(key)
        if len(self.attempts) > 8192:
            self.attempts.popitem(last=False)
        while times and times[0] <= moment - 60:
            times.popleft()
        if len(times) >= limit:
            raise AppError(429, "rate_limited", "Too many attempts. Please wait a minute and try again.")
        times.append(moment)


auth_attempts = AttemptLimiter()


def check_origin(request: Request) -> None:
    settings = get_settings()
    origin = request.headers.get("origin")
    if origin and origin not in settings.allowed_origins and origin != settings.api_base_url:
        raise forbidden("Request origin not allowed.")


def check_entry(request: Request, account: str | None = None) -> None:
    check_origin(request)
    if get_settings().app_env == "development":
        return
    address = request.client.host if request.client else "unknown"
    auth_attempts.check(f"ip:{address}", 60)
    if account is not None:
        auth_attempts.check(f"account:{account.casefold().strip()}", 10)


async def create_session(
    db: AsyncSession, user: User, expires_at: datetime | None = None,
) -> tuple[str, AuthSession]:
    token = secrets.token_urlsafe(32)
    expiry = datetime.now(UTC) + timedelta(hours=get_settings().session_ttl_hours)
    s = AuthSession(
        token_hash=sha256(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(24),
        expires_at=min(expiry, expires_at) if expires_at else expiry,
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
    return Actor(user=user, session=s) if user and enabled_account(user) else None


async def current_actor(request: Request, db: AsyncSession = Depends(get_db)) -> AsyncIterator[Actor]:
    actor = await _actor_from_token(db, request.cookies.get(SESSION_COOKIE))
    if actor is None:
        raise AppError(401, "unauthenticated", "Please sign in.")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_origin(request)
        if not hmac.compare_digest(request.headers.get(CSRF_HEADER, "").encode(), actor.session.csrf_token.encode()):
            raise AppError(403, "csrf_failed", "Security check failed. Refresh and try again.")
    with use_settings(await clinic_settings(db, actor.user.org_id)):
        yield actor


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


def conversation_scope(user: User):
    query = (
        select(Conversation)
        .join(Patient, Patient.id == Conversation.patient_id)
        .where(Conversation.org_id == user.org_id, Patient.org_id == user.org_id)
    )
    if user.role == "patient":
        return query.where(Conversation.patient_id == user.patient_id)
    if user.role in STAFF_ROLES:
        return query.join(StaffAssignment, StaffAssignment.patient_id == Patient.id).where(
            StaffAssignment.staff_user_id == user.id
        )
    return query.where(false())


async def authorized_conversation(
    db: AsyncSession, actor: Actor, conversation_id: uuid.UUID, lock: bool = False
) -> Conversation:
    q = conversation_scope(actor.user).where(Conversation.id == conversation_id)
    if lock:
        q = q.with_for_update(of=Conversation)
    conv = (await db.execute(q)).scalar_one_or_none()
    if conv is None:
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
    query = conversation_scope(user).with_only_columns(Conversation.id)
    return list(await db.scalars(query))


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
