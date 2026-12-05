"""Transcript segment persistence shared by the media worker and the API.

- utterance_seq is allocated from the call row at speech onset (VAD), so display order follows when people
  started speaking, not when provider responses arrived.
- Partial revisions are monotonic; a final never regresses to partial; duplicates are ignored.
- Translations are keyed by (segment, target) and carry source_revision: a translation for an older revision can
  never overwrite one for a newer revision.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..ai.adapters import AIUnavailable, text_ai, translate_checked
from ..ai.safety import critical_items
from ..config import get_settings
from ..core import append_event, now
from ..db import session_scope
from ..languages import text_language
from ..models import AuditEvent, Call, Readback, TranscriptSegment, Translation
from ..serial import readback_out, segment_out, translation_out

log = logging.getLogger("kiro.transcripts")

# Clinic glossary: names only (never the patient record) to help preserve terms.
GLOSSARY_VERSION = "demo-glossary-1"
GLOSSARY = ["Medicine A = 药品A", "Kiro Clinic = Kiro诊所", "follow-up review = 复诊", "polyclinic = 综合诊疗所"]


async def _emit(db: AsyncSession, seg: TranscriptSegment) -> None:
    out = await segment_out(db, seg, None, staff_view=False)  # audience "all": no staff annotations
    await append_event(db, seg.conversation_id, "transcript.segment.updated", {"segment": out.model_dump(mode="json")})


def _captions_authorized(call: Call | None) -> bool:
    return bool(call and call.status in ("accepted", "active", "reconnecting")
                and call.patient_consent and call.staff_consent)


async def _withdrawn_since(db: AsyncSession, call: Call, capture_version: int) -> bool:
    if call.version <= capture_version:
        return False
    # Ignore normal call version changes (room presence or assistance status).
    return bool(await db.scalar(select(AuditEvent.id).where(
        AuditEvent.entity_type == "call", AuditEvent.entity_id == call.id, AuditEvent.action == "call.consent",
        AuditEvent.outcome == "withdrawn", AuditEvent.entity_version > capture_version).limit(1)))


async def batch_capture_permitted(call_id: uuid.UUID, capture_version: int) -> bool:
    """Check whether the listener's original VAD buffer still belongs to the same consent period."""
    async with session_scope() as db:
        call = await db.get(Call, call_id)
        return _captions_authorized(call) and not await _withdrawn_since(db, call, capture_version)


async def batch_upload_permitted(segment_id: uuid.UUID) -> bool:
    """A withdrawn utterance remains ineligible even if both participants subsequently opt in again."""
    async with session_scope() as db:
        return bool(await db.scalar(select(TranscriptSegment.id).join(Call, TranscriptSegment.call_id == Call.id).where(
            TranscriptSegment.id == segment_id, TranscriptSegment.language == "nan", TranscriptSegment.state == "partial",
            Call.status.in_(("accepted", "active", "reconnecting")), Call.patient_consent.is_(True),
            Call.staff_consent.is_(True))))


async def stop_pending_batches(db: AsyncSession, call: Call) -> None:
    """The caller holds the call row lock. Invalidate buffered and in-flight Hokkien before committing withdrawal."""
    pending = (await db.scalars(select(TranscriptSegment).where(
        TranscriptSegment.call_id == call.id, TranscriptSegment.language == "nan",
        TranscriptSegment.state == "partial").order_by(TranscriptSegment.utterance_seq).with_for_update())).all()
    if pending:
        ended = await now(db)
        for seg in pending:
            seg.state, seg.text, seg.ended_at = "failed", "", ended
            seg.uncertainty_reasons = ["transcription_stopped"]
            seg.revision += 1
            await _emit(db, seg)


async def open_segment(call_id: uuid.UUID, speaker_user_id: uuid.UUID, speaker_role: str, track_sid: str | None,
                       language: str, provider: str, started_at: datetime | None = None, *,
                       capture_version: int | None = None) -> uuid.UUID | None:
    async with session_scope() as db:
        if language == "nan":
            call = await db.scalar(select(Call).where(Call.id == call_id).with_for_update())
            if (not _captions_authorized(call)
                    or (capture_version is not None and await _withdrawn_since(db, call, capture_version))):
                return None
        seq = (await db.execute(
            update(Call).where(Call.id == call_id, Call.status.in_(("accepted", "active", "reconnecting")))
            .values(next_utterance_seq=Call.next_utterance_seq + 1).returning(Call.next_utterance_seq)
        )).scalar_one_or_none()
        if seq is None:
            return None
        call = await db.get(Call, call_id)
        seg = TranscriptSegment(
            id=uuid.uuid4(), call_id=call_id, conversation_id=call.conversation_id, speaker_user_id=speaker_user_id,
            speaker_role=speaker_role, track_sid=track_sid, utterance_seq=seq - 1, revision=1, state="partial", text="",
            language=language, started_at=started_at or await now(db), provider=provider,
        )
        db.add(seg)
        await db.flush()
        await _emit(db, seg)
        return seg.id


async def update_partial(segment_id: uuid.UUID, text: str) -> bool:
    async with session_scope() as db:
        seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one_or_none()
        if seg is None or seg.state != "partial" or seg.text == text:
            return False
        seg.text = text
        seg.revision += 1
        await _emit(db, seg)
        return True


async def finalize_segment(segment_id: uuid.UUID, text: str, provider_item_id: str | None = None,
                           uncertainty: list[str] | None = None, confidence: float | None = None) -> bool:
    async with session_scope() as db:
        # A withdrawal takes the call lock before invalidating its Hokkien segments. Use the same lock order.
        call = None
        if text.strip():
            call = await db.scalar(select(Call).join(TranscriptSegment, TranscriptSegment.call_id == Call.id).where(
                TranscriptSegment.id == segment_id, TranscriptSegment.language == "nan").with_for_update(of=Call))
        seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one_or_none()
        if seg is None or seg.state != "partial":
            return False  # duplicate/late final: ignore, never duplicate
        text = text.strip()
        if text and seg.language == "nan" and not _captions_authorized(call):
            seg.state, seg.text = "failed", ""
            seg.uncertainty_reasons = ["transcription_stopped"]
            seg.ended_at = await now(db)
            seg.revision += 1
            await _emit(db, seg)
            return False
        if not text:
            # Nothing intelligible: remove the empty partial from view instead of inventing words.
            seg.state, seg.text = "failed", ""
            seg.uncertainty_reasons = ["no_speech_recognized"]
        else:
            seg.state, seg.text, seg.machine_text = "final", text, text
            seg.uncertainty_reasons = uncertainty or []
        seg.provider_item_id = provider_item_id
        seg.provider_confidence = confidence  # stays None unless the provider really supplied one
        seg.ended_at = await now(db)
        seg.revision += 1
        await _emit(db, seg)
        return seg.state == "final"


async def fail_segment(segment_id: uuid.UUID, reason: str) -> None:
    async with session_scope() as db:
        seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one_or_none()
        if seg is None or seg.state != "partial":
            return
        seg.state = "gap"
        seg.uncertainty_reasons = [reason]
        seg.ended_at = await now(db)
        seg.revision += 1
        await _emit(db, seg)


async def insert_gap(call_id: uuid.UUID, speaker_user_id: uuid.UUID | None, role: str, language: str, reason: str) -> None:
    sid = await open_segment(call_id, speaker_user_id, role, None, language, "system")
    if sid:
        await fail_segment(sid, reason)


async def create_readback(db: AsyncSession, seg: TranscriptSegment, shown_text: str, shown_language: str,
                          force: bool = False) -> Readback | None:
    """Read-back handshake: ask the LISTENER to confirm a caption that carries critical items (numbers, times,
    dates, weekdays, medicines) or that failed a cross-check. One per segment revision."""
    if not get_settings().readbacks_enabled or not shown_text.strip():
        return None
    call = await db.get(Call, seg.call_id)
    if call is None or call.status not in ("accepted", "active", "reconnecting") or seg.speaker_user_id is None:
        return None
    items = critical_items(shown_text, shown_language)
    if not items and not force:
        return None
    listener = call.callee_user_id if seg.speaker_user_id == call.caller_user_id else call.caller_user_id
    rid = (await db.execute(pg_insert(Readback).values(
        id=uuid.uuid4(), call_id=call.id, conversation_id=seg.conversation_id, segment_id=seg.id,
        segment_revision=seg.revision, speaker_user_id=seg.speaker_user_id, listener_user_id=listener, items=items,
        shown_text=shown_text, shown_language=shown_language, status="pending",
    ).on_conflict_do_nothing(index_elements=["segment_id", "segment_revision"]).returning(Readback.id))).scalar_one_or_none()
    if rid is None:
        return None
    rb = await db.get(Readback, rid)
    await append_event(db, seg.conversation_id, "readback.updated", {"readback": readback_out(rb).model_dump(mode="json")})
    return rb


async def supersede_readbacks(db: AsyncSession, segment_id: uuid.UUID) -> None:
    for rb in (await db.execute(select(Readback).where(Readback.segment_id == segment_id, Readback.status == "pending")
                                .with_for_update())).scalars():
        rb.status = "superseded"
        await db.flush()
        await append_event(db, rb.conversation_id, "readback.updated", {"readback": readback_out(rb).model_dump(mode="json")})


async def suppress_segment(segment_id: uuid.UUID, reason: str) -> None:
    """Hide a final that is the other speaker's voice leaking into this microphone (speakerphone echo)."""
    async with session_scope() as db:
        seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one_or_none()
        if seg is None or seg.state != "final":
            return
        seg.state = "suppressed"
        seg.uncertainty_reasons = [reason]
        seg.revision += 1
        await _emit(db, seg)


def _translation_values(res) -> dict:
    values = dict(text=res.text, status="ready", provider=res.provider, uncertain_spans=list(res.uncertain_spans),
                  critical_entities=list(res.critical_entities), clarification_needed=res.clarification_needed)
    if res.checks:
        values["uncertain_spans"] = values["uncertain_spans"] + [f"check:{c}" for c in res.checks]
    return values


class TranslationJob:
    """One in-flight caption translation. It can start before the caption is final (the worker's speculative commit
    at the first pause) and is adopted by `translate_segment` only if the final caption text is exactly the text it
    translated. `early` resolves with the provisional values (final translated text + deterministic checks) as soon as
    the text has streamed; `task` resolves with the full values (plus model annotations) or an unavailable marker."""

    def __init__(self, text: str, source: str, target: str):
        self.text, self.source, self.target = text, source, target
        self.early: asyncio.Future = asyncio.get_running_loop().create_future()
        self.task: asyncio.Task = asyncio.create_task(self._run())

    async def _run(self) -> dict:
        ai = text_ai()

        async def on_early(r) -> None:
            if not self.early.done():
                self.early.set_result(_translation_values(r))

        try:
            res = await translate_checked(self.text, self.source, self.target, GLOSSARY, ai=ai, on_early=on_early)
            return _translation_values(res)
        except (AIUnavailable, TimeoutError):
            return dict(text=None, status="unavailable", provider=getattr(ai.translator, "name", "none"),
                        uncertain_spans=[], critical_entities=[], clarification_needed=False)

    async def first(self) -> tuple[dict, bool]:
        """(values, provisional): the early values if they arrive before the full result, else the full result."""
        await asyncio.wait({self.early, self.task}, return_when=asyncio.FIRST_COMPLETED)
        if self.early.done():
            return self.early.result(), not self.task.done()
        return self.task.result(), False

    def cancel(self) -> None:
        self.task.cancel()


async def translation_target(segment_id: uuid.UUID) -> tuple[str, str] | None:
    """(source, target) language for a caption segment, or None when no translation is needed."""
    async with session_scope() as db:
        seg = await db.get(TranscriptSegment, segment_id)
        if seg is None:
            return None
        call = await db.get(Call, seg.call_id)
        src = seg.language
        target = "en" if src != "en" else text_language(call.patient_language)
        return (src, target) if target != src else None


async def _store_translation(segment_id: uuid.UUID, rev: int, text: str, src: str, target: str, values: dict,
                             annotate_only: bool, finish: bool, observe: bool) -> bool:
    async with session_scope() as db:
        seg = (await db.execute(select(TranscriptSegment).where(TranscriptSegment.id == segment_id).with_for_update())).scalar_one()
        t = (await db.execute(select(Translation).where(
            Translation.source_kind == "segment", Translation.source_id == segment_id,
            Translation.target_language == target).with_for_update())).scalar_one_or_none()
        if annotate_only:
            # Second phase: add the model's annotations to the text already stored for this exact source text.
            if t is None or t.source_revision != rev or seg.text != text or seg.state not in ("final", "corrected"):
                return False
            if values.get("status") != "ready" or values.get("text") != t.text:
                return False  # stream failed after the text arrived, or text differs: keep the stored caption as is
            for k in ("uncertain_spans", "critical_entities", "clarification_needed"):
                setattr(t, k, values[k])
        else:
            if seg.revision != rev:
                return False  # source changed while translating: discard stale translation
            if t is not None and t.source_revision > rev:
                return False
            if t is None:
                t = Translation(source_kind="segment", source_id=segment_id, source_revision=rev,
                                conversation_id=seg.conversation_id, source_language=src, target_language=target,
                                glossary_version=GLOSSARY_VERSION, **values)
                db.add(t)
            else:
                t.source_revision = rev
                t.glossary_version = GLOSSARY_VERSION
                for k, v in values.items():
                    setattr(t, k, v)
        await db.flush()
        await append_event(db, seg.conversation_id, "translation.updated", {
            "source_kind": "segment", "source_id": str(segment_id),
            "translation": translation_out(t).model_dump(mode="json"),
        })
        if finish and t.status == "ready" and t.text:
            await create_readback(db, seg, t.text, target, force=bool(t.clarification_needed))
        if observe:
            _observe_segment(seg, seg.text if src == "en" else (t.text if target == "en" and t.status == "ready" else None))
        return True


async def translate_segment(segment_id: uuid.UUID, job: TranslationJob | None = None, on_ready=None) -> None:
    """Translate a final/corrected caption. `job`: a translation already started for this text (adopted only when the
    segment's text and target match exactly; otherwise cancelled). `on_ready()`: awaited right after the translated
    text is stored, before the model's annotations finish (the interpreter voice starts from here)."""
    async with session_scope() as db:
        seg = await db.get(TranscriptSegment, segment_id)
        if seg is None or seg.state not in ("final", "corrected"):
            if job:
                job.cancel()
            return
        call = await db.get(Call, seg.call_id)
        text, src, rev = seg.text, seg.language, seg.revision
        target = "en" if src != "en" else text_language(call.patient_language)
        if target == src:
            if job:
                job.cancel()
            await create_readback(db, seg, seg.text, src)  # same language: the listener reads the original
            _observe_segment(seg, seg.text if src == "en" else None)
            return
    if job is None or job.text != text or job.source != src or job.target != target:
        if job:
            job.cancel()
        job = TranslationJob(text, src, target)
    values, provisional = await job.first()
    stored = await _store_translation(segment_id, rev, text, src, target, values, annotate_only=False,
                                      finish=not provisional, observe=True)
    if stored and on_ready is not None and values.get("status") == "ready":
        await on_ready()
    if provisional:
        full = await job.task
        if stored:
            await _store_translation(segment_id, rev, text, src, target, full, annotate_only=True, finish=True,
                                     observe=False)
        else:
            await _store_translation(segment_id, rev, text, src, target, full, annotate_only=False, finish=True,
                                     observe=True)


def _observe_segment(seg: TranscriptSegment, english: str | None) -> None:
    """Amendment B: final captions feed staff-only insights and appointment suggestions (background)."""
    if seg.speaker_role not in ("patient", "nurse", "doctor"):
        return
    from .watch import observe

    observe(seg.conversation_id, source="call", ref_id=seg.id, role=seg.speaker_role, text=seg.text,
            language=seg.language, english=english)
