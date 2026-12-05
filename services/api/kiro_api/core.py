"""Cross-cutting helpers: clock, hashing, errors, events, audit."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AppState, AuditEvent, Conversation, Event

# ---------------------------------------------------------------- clock
# Injectable demo/test clock stored in app_state so API and worker agree.
# {"mode": "real"} | {"mode": "offset", "seconds": N} | {"mode": "fixed", "at": iso}


async def now(db: AsyncSession) -> datetime:
    row = await db.get(AppState, "clock")
    real = datetime.now(UTC)
    if row is None:
        return real
    v = row.value
    if v.get("mode") == "offset":
        return real + timedelta(seconds=float(v.get("seconds", 0)))
    if v.get("mode") == "fixed":
        return datetime.fromisoformat(v["at"])
    return real


async def clock_info(db: AsyncSession) -> dict:
    row = await db.get(AppState, "clock")
    return row.value if row else {"mode": "real"}


# ---------------------------------------------------------------- hashing


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt_hex, dk_hex = stored.split("$")
        dk = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def canonical_hash(payload: Any) -> str:
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")))


# ---------------------------------------------------------------- errors


class AppError(HTTPException):
    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(status_code=status, detail={"code": code, "message": message, **(extra or {})})


def not_found(what: str = "resource") -> AppError:
    # Same response whether the record is absent or not visible to this actor (no existence leak).
    _ = what  # kept for call-site readability; the body is identical for every resource type
    return AppError(404, "not_found", "Not found.")


def conflict(code: str, message: str, extra: dict | None = None) -> AppError:
    return AppError(409, code, message, extra)


def forbidden(message: str = "You are not allowed to perform this action.") -> AppError:
    return AppError(403, "forbidden", message)


def invalid(code: str, message: str) -> AppError:
    return AppError(422, code, message)


# ---------------------------------------------------------------- events

EVENT_CHANNEL = "kiro_events"


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


async def append_event(
    db: AsyncSession, conversation_id: uuid.UUID, type_: str, payload: dict, audience: str = "all"
) -> Event:
    """Append to the conversation's ordered event log inside the caller's transaction.

    The UPDATE ... RETURNING takes a row lock on the conversation so sequences are gap-free and ordered.
    pg_notify is transactional: listeners only hear about the event after commit.
    """
    seq = (
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(last_sequence=Conversation.last_sequence + 1)
            .returning(Conversation.last_sequence)
        )
    ).scalar_one()
    ev = Event(
        id=uuid.uuid4(),
        conversation_id=conversation_id,
        sequence=seq,
        type=type_,
        audience=audience,
        payload=_jsonable(payload),
        occurred_at=datetime.now(UTC),
    )
    db.add(ev)
    await db.flush()
    await db.execute(
        text("select pg_notify(:ch, :msg)"), {"ch": EVENT_CHANNEL, "msg": f"{conversation_id}:{seq}"}
    )
    return ev


def event_envelope(ev: Event) -> dict:
    return {
        "event_id": str(ev.id),
        "schema_version": 1,
        "conversation_id": str(ev.conversation_id),
        "sequence": ev.sequence,
        "type": ev.type,
        "occurred_at": ev.occurred_at.isoformat(),
        "payload": ev.payload,
    }


# ---------------------------------------------------------------- audit


async def audit(
    db: AsyncSession,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    outcome: str = "ok",
    entity_version: int | None = None,
    correlation_id: str | None = None,
) -> None:
    db.add(
        AuditEvent(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_version=entity_version,
            outcome=outcome,
            correlation_id=correlation_id,
        )
    )


async def get_state(db: AsyncSession, key: str, default: dict | None = None) -> dict:
    row = await db.get(AppState, key)
    return row.value if row else (default or {})


async def set_state(db: AsyncSession, key: str, value: dict) -> None:
    row = await db.get(AppState, key)
    if row:
        row.value = value
    else:
        db.add(AppState(key=key, value=value))


async def lock_one(db: AsyncSession, model, id_) -> Any:
    return (await db.execute(select(model).where(model.id == id_).with_for_update())).scalar_one_or_none()
