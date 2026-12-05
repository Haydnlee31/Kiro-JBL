"""Kiro watches conversations for staff (Amendment B): one hook, `observe()`, called after every human chat message,
final call caption and companion patient turn. It (a) schedules a debounced insights refresh and (b) runs appointment
intent detection immediately when the deterministic prefilter matches. Both run in background tasks, never on the
request path, and both only ever produce staff-only state.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai.intents import prefilter
from ..config import get_settings
from ..models import ChatMessage, CompanionSession, CompanionTurn, TranscriptSegment, Translation
from ..tasks import spawn

log = logging.getLogger("kiro.watch")

_CHAT_ORIGINS = ("human", "approved_reply", "approved_summary", "action_result", "reminder", "offer")


def observe(conversation_id: uuid.UUID, *, source: str, ref_id: uuid.UUID | None, role: str, text: str,
            language: str, english: str | None = None) -> None:
    """Fire-and-forget. Sources are chat, call, companion, or family_companion."""
    s = get_settings()
    if s.insights_enabled:
        from .insights import schedule_insights

        schedule_insights(conversation_id)
    if s.suggestions_enabled and prefilter(text, english):
        from .suggestions import detect

        trigger = {"id": str(ref_id) if ref_id else None, "source": source, "role": role, "text": text,
                   "language": language, "english": english if english and english != text else None}
        spawn(detect(conversation_id, trigger))


async def _english(db: AsyncSession, kind: str, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = (await db.execute(select(Translation).where(
        Translation.source_kind == kind, Translation.source_id.in_(ids), Translation.target_language == "en",
        Translation.status == "ready"))).scalars().all()
    return {r.source_id: r.text for r in rows if r.text}


async def recent_turns(db: AsyncSession, conversation_id: uuid.UUID, limit: int = 10,
                       include_companion_kiro: bool = False) -> list[dict]:
    """Merged, time-ordered window of the conversation: human/app chat, final call captions, companion turns.
    Each turn: {id, source, role, text, language, english, at}. English renderings come from stored translations."""
    out: list[tuple[datetime, dict]] = []
    msgs = (await db.execute(select(ChatMessage).where(
        ChatMessage.conversation_id == conversation_id, ChatMessage.origin.in_(_CHAT_ORIGINS))
        .order_by(ChatMessage.created_at.desc()).limit(limit))).scalars().all()
    en = await _english(db, "message", [m.id for m in msgs if m.origin == "human" and m.language != "en"])
    for m in msgs:
        role = m.sender_role if m.origin == "human" else "clinic"
        english = m.text if m.language == "en" else (en.get(m.id) or m.approved_counterpart_text)
        out.append((m.created_at, {"id": str(m.id), "source": "chat", "role": role, "text": m.text,
                                   "language": m.language, "english": english}))
    segs = (await db.execute(select(TranscriptSegment).where(
        TranscriptSegment.conversation_id == conversation_id, TranscriptSegment.state.in_(("final", "corrected")))
        .order_by(TranscriptSegment.started_at.desc()).limit(limit))).scalars().all()
    en = await _english(db, "segment", [x.id for x in segs if x.language != "en"])
    for x in segs:
        out.append((x.ended_at or x.started_at, {
            "id": str(x.id), "source": "call", "role": x.speaker_role, "text": x.text, "language": x.language,
            "english": x.text if x.language == "en" else en.get(x.id)}))
    q = (select(CompanionTurn, CompanionSession.language, CompanionSession.family_agent_id)
         .join(CompanionSession, CompanionSession.id == CompanionTurn.session_id)
         .where(CompanionSession.conversation_id == conversation_id))
    if not include_companion_kiro:
        q = q.where(CompanionTurn.role == "patient")
    for t, lang, family_agent_id in (await db.execute(q.order_by(CompanionTurn.created_at.desc()).limit(limit))).all():
        out.append((t.created_at, {"id": str(t.id), "source": "family_companion" if family_agent_id else "companion",
                                   "role": "patient" if t.role == "patient" else "kiro_companion", "text": t.text,
                                   "language": t.language or lang, "english": t.text if t.language == "en" else None}))
    out.sort(key=lambda p: p[0])
    return [d for _, d in out[-limit:]]
