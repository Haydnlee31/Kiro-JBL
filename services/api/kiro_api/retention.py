"""Transcript retention: purge transcript segments and their translations older than TRANSCRIPT_RETENTION_DAYS.

Run: uv run python -m kiro_api.retention [--days N] [--dry-run]
The worker also runs this once per hour. Sent chat messages and approvals are audit records and are not purged here
(use `python -m kiro_api.seed --reset` to wipe all synthetic demo data).
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta

from sqlalchemy import String, cast, delete, func, select, text, update

from .config import get_settings
from .core import now
from .db import session_scope
from .models import (
    Call,
    CompanionAlert,
    CompanionSession,
    CompanionTurn,
    Event,
    FamilySessionShare,
    Readback,
    Suggestion,
    TranscriptSegment,
    Translation,
)


async def purge(days: int | None = None, dry_run: bool = False) -> int:
    days = days if days is not None else get_settings().transcript_retention_days
    async with session_scope() as db:
        cutoff = (await now(db)) - timedelta(days=days)
        old_calls = select(Call.id).where(Call.ended_at.is_not(None), Call.ended_at < cutoff)
        seg_ids = select(TranscriptSegment.id).where(TranscriptSegment.call_id.in_(old_calls))
        n = (await db.execute(select(func.count()).select_from(seg_ids.subquery()))).scalar_one()
        if not dry_run and n:
            await db.execute(delete(Translation).where(Translation.source_kind == "segment",
                                                       Translation.source_id.in_(seg_ids)))
            await db.execute(delete(Readback).where(Readback.segment_id.in_(seg_ids)))
            await db.execute(delete(TranscriptSegment).where(TranscriptSegment.call_id.in_(old_calls)))
        # Kiro Companion conversation text follows the same retention window (check-ins and alerts are kept).
        old_sessions = select(CompanionSession.id).where(CompanionSession.ended_at.is_not(None),
                                                         CompanionSession.ended_at < cutoff)
        old_turns = select(CompanionTurn.id).where(CompanionTurn.session_id.in_(old_sessions))
        t = (await db.execute(select(func.count()).select_from(old_turns.subquery()))).scalar_one()
        if not dry_run:
            expired = (CompanionSession.ended_at < cutoff, CompanionSession.family_link_id.is_not(None))
            expired_ids = select(CompanionSession.id).where(*expired)
            expired_keys = select(cast(CompanionSession.id, String)).where(*expired)
            await db.execute(delete(FamilySessionShare).where(FamilySessionShare.session_id.in_(expired_ids)))
            # Keep the staff safety alert replayable after the underlying patient quotation expires.
            await db.execute(update(Event).where(
                Event.type == "companion.alert.updated",
                Event.payload["alert"]["session_id"].as_string().in_(expired_keys),
            ).values(payload=func.jsonb_set(
                func.jsonb_set(Event.payload, text("'{alert,quote}'"), text("'null'::jsonb")),
                text("'{alert,turn_id}'"), text("'null'::jsonb")),
            ).execution_options(synchronize_session=False))
            await db.execute(delete(Event).where(
                Event.type == "companion.turn",
                Event.payload["turn"]["session_id"].as_string().in_(expired_keys),
            ).execution_options(synchronize_session=False))
        if not dry_run and t:
            await db.execute(update(CompanionAlert).where(CompanionAlert.turn_id.in_(old_turns)).values(turn_id=None))
            await db.execute(delete(CompanionTurn).where(CompanionTurn.session_id.in_(old_sessions)))
        # Amendment B: closed suggestions keep their decision record but drop quoted conversation text.
        if not dry_run:
            await db.execute(update(Suggestion).where(Suggestion.closed_at.is_not(None), Suggestion.closed_at < cutoff,
                                                      Suggestion.trigger_quote.is_not(None))
                             .values(trigger_quote=None, evidence=[], newer_request=None))
        return n + t


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    print(f"transcript segments {'to purge' if a.dry_run else 'purged'}: {asyncio.run(purge(a.days, a.dry_run))}")
