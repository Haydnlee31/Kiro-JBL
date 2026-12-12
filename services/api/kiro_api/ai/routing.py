"""Resolve the clinic's provider once per request or media connection, never by mutating global state."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings, deployment_settings
from ..core import get_state


def provider_key(org_id: uuid.UUID) -> str:
    return f"ai_provider:{org_id}"


async def clinic_settings(db: AsyncSession, org_id: uuid.UUID | None) -> Settings:
    base = deployment_settings()
    if not org_id or base.ai_mode == "mock":
        return base
    selection = await get_state(db, provider_key(org_id))
    provider = selection.get("provider")
    if provider not in ("openai", "gemini"):
        return base
    return base.model_copy(update={"ai_provider": provider})
