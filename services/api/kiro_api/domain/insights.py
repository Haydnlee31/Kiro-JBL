"""Staff-only rolling insights per conversation (Amendment B2).

Debounce (per process): a refresh runs `insights_debounce_s` after the LAST new turn and at most once per
`insights_min_interval_s` per conversation; `refresh_now()` runs once right away (call end). A DB-side check on
`updated_at` keeps the API and the worker process from both regenerating inside the minimum interval.
Never on the request path; the event is audience "staff".
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import schemas as S
from ..ai.insights import generate_insights
from ..ai.routing import clinic_settings
from ..config import get_settings
from ..core import append_event, now
from ..db import session_scope
from ..models import (
    Appointment,
    CallbackRequest,
    ChatMessage,
    CompanionSession,
    CompanionTurn,
    Conversation,
    ConversationInsight,
    Suggestion,
    TranscriptSegment,
)
from ..tasks import spawn
from .watch import recent_turns

log = logging.getLogger("kiro.insights")

_last_change: dict[uuid.UUID, float] = {}
_last_run: dict[uuid.UUID, float] = {}
_scheduled: set[uuid.UUID] = set()


def schedule_insights(conversation_id: uuid.UUID) -> None:
    _last_change[conversation_id] = time.monotonic()
    if conversation_id in _scheduled:
        return
    _scheduled.add(conversation_id)
    spawn(_debounced(conversation_id))


def refresh_now(conversation_id: uuid.UUID) -> None:
    """Once, right away (e.g. at call end), regardless of the debounce."""
    if get_settings().insights_enabled:
        spawn(regenerate(conversation_id, force=True))


async def _debounced(conversation_id: uuid.UUID) -> None:
    s = get_settings()
    try:
        while True:
            t = time.monotonic()
            wait = max(_last_change.get(conversation_id, t) + s.insights_debounce_s - t,
                       _last_run.get(conversation_id, -1e9) + s.insights_min_interval_s - t, 0)
            if wait <= 0:
                break
            await asyncio.sleep(min(wait, 60))
    finally:
        _scheduled.discard(conversation_id)
    await regenerate(conversation_id)


def insights_out(row: ConversationInsight | None, conversation_id: uuid.UUID) -> S.InsightsOut:
    if row is None:
        return S.InsightsOut(conversation_id=conversation_id)
    return S.InsightsOut(conversation_id=row.conversation_id, call_id=row.call_id, summary=row.summary,
                         key_points=row.key_points or [], follow_ups=row.follow_ups or [], concerns=row.concerns or [],
                         source_counts=row.source_counts or {}, status=row.status, generator=row.generator,  # type: ignore[arg-type]
                         revision=row.revision, updated_at=row.updated_at)


async def _counts(db: AsyncSession, conv_id: uuid.UUID) -> dict[str, int]:
    msgs = (await db.execute(select(func.count()).select_from(ChatMessage).where(
        ChatMessage.conversation_id == conv_id, ChatMessage.origin == "human"))).scalar_one()
    segs = (await db.execute(select(func.count()).select_from(TranscriptSegment).where(
        TranscriptSegment.conversation_id == conv_id, TranscriptSegment.state.in_(("final", "corrected"))))).scalar_one()
    turns = (await db.execute(select(func.count()).select_from(CompanionTurn).join(
        CompanionSession, CompanionSession.id == CompanionTurn.session_id).where(
        CompanionSession.conversation_id == conv_id, CompanionTurn.role == "patient"))).scalar_one()
    return {"messages": msgs, "segments": segs, "companion_turns": turns}


async def regenerate(conversation_id: uuid.UUID, force: bool = False) -> S.InsightsOut | None:
    async with session_scope() as db:
        conv = await db.get(Conversation, conversation_id)
        if conv is None:
            return None
        s = await clinic_settings(db, conv.org_id)
        row = (await db.execute(select(ConversationInsight).where(
            ConversationInsight.conversation_id == conversation_id))).scalar_one_or_none()
        t = await now(db)
        if (not force and row is not None and row.revision > 0
                and row.updated_at > t - timedelta(seconds=s.insights_min_interval_s)):
            # Another process refreshed very recently: try again after the interval instead of doubling up.
            _last_run[conversation_id] = time.monotonic()
            schedule_insights(conversation_id)
            return None
        turns = await recent_turns(db, conversation_id, limit=40, include_companion_kiro=True)
        if not turns:
            return None
        counts = await _counts(db, conversation_id)
        last_call = (await db.execute(select(TranscriptSegment.call_id).where(
            TranscriptSegment.conversation_id == conversation_id).order_by(TranscriptSegment.started_at.desc())
            .limit(1))).scalar_one_or_none()
        appts = (await db.execute(select(Appointment).where(
            Appointment.patient_id == conv.patient_id, Appointment.status == "booked", Appointment.starts_at > t)
            .order_by(Appointment.starts_at))).scalars().all()
        open_cb = (await db.execute(select(func.count()).select_from(CallbackRequest).where(
            CallbackRequest.conversation_id == conversation_id, CallbackRequest.status == "open"))).scalar_one()
        sugg = (await db.execute(select(Suggestion).where(
            Suggestion.conversation_id == conversation_id).order_by(Suggestion.created_at.desc()).limit(3))).scalars().all()
        ctx = {
            "today": t.isoformat(),
            "turns": [{k: v for k, v in x.items() if k != "id"} for x in turns],
            "source_counts": counts,
            "upcoming_appointments": [f"{a.kind} at {a.starts_at.isoformat()} ({a.location})" for a in appts],
            "open_callbacks": open_cb,
            "kiro_suggestions": [f"{x.tool} ({x.status}): {x.rationale}" for x in sugg],
        }
    try:
        res = await generate_insights(ctx, settings=s)
        status = "ready"
    except Exception as e:  # never let notes break anything else
        log.warning("insights generation failed: %s", type(e).__name__)
        return None
    async with session_scope() as db:
        t = await now(db)
        await db.execute(pg_insert(ConversationInsight).values(
            id=uuid.uuid4(), conversation_id=conversation_id, summary="", key_points=[], follow_ups=[], concerns=[],
            source_counts={}, status="ready", generator="", revision=0, updated_at=t,
        ).on_conflict_do_nothing(index_elements=["conversation_id"]))
        row = (await db.execute(select(ConversationInsight).where(
            ConversationInsight.conversation_id == conversation_id).with_for_update())).scalar_one()
        row.summary, row.key_points, row.follow_ups, row.concerns = res.summary, res.key_points, res.follow_ups, res.concerns
        row.source_counts, row.status, row.generator = counts, status, res.generator
        row.call_id = last_call
        row.revision += 1
        row.updated_at = t
        await db.flush()
        out = insights_out(row, conversation_id)
        await append_event(db, conversation_id, "insights.updated", {"insights": out.model_dump(mode="json")},
                           audience="staff")
    _last_run[conversation_id] = time.monotonic()
    return out
