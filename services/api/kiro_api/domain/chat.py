"""Human-authored chat and provisional machine translation previews."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..ai.adapters import AIUnavailable, text_ai, translate_checked
from ..auth import Actor
from ..core import append_event, audit
from ..db import session_scope
from ..languages import text_language
from ..models import ChatMessage, Conversation, Patient, Translation
from ..serial import message_out, translation_out
from ..tasks import spawn


def guess_language(text: str, fallback: str) -> str:
    """Script-based hint only (Han characters -> zh). The sender's declared/profile language wins when given."""
    han = sum(1 for ch in text if "一" <= ch <= "鿿")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    if han and han >= latin / 3:
        return "yue" if fallback == "yue" else "zh"
    if latin and not han:
        return "ms" if fallback == "ms" else "en"
    return fallback


async def send_human_message(db: AsyncSession, actor: Actor, conv: Conversation, text: str, language: str | None,
                             client_id: str | None) -> tuple[ChatMessage, bool]:
    key = f"human:{actor.id}:{client_id}" if client_id else None
    if key:
        existing = (await db.execute(select(ChatMessage).where(ChatMessage.delivery_key == key))).scalar_one_or_none()
        if existing is not None:
            return existing, True
    patient = await db.get(Patient, conv.patient_id)
    fallback = text_language(patient.preferred_language) if actor.role == "patient" else "en"
    lang = language or guess_language(text, fallback)
    m = ChatMessage(
        conversation_id=conv.id, sender_user_id=actor.id, sender_role=actor.role, origin="human", text=text.strip(),
        language=lang, delivery_key=key,
    )
    db.add(m)
    await db.flush()
    await db.refresh(m)
    await append_event(db, conv.id, "message.created", {"message": (await message_out(db, m)).model_dump(mode="json")})
    await audit(db, actor.id, "message.send", "message", m.id)
    return m, False


def after_message_commit(message: ChatMessage, patient_language: str) -> None:
    from .watch import observe

    language = message.language
    target = "en" if language != "en" else text_language(patient_language)
    if target != language and target in ("en", "zh", "ms", "yue"):
        spawn(translate_message(message.id, language, target))
    observe(message.conversation_id, source="chat", ref_id=message.id, role=message.sender_role,
            text=message.text, language=language, english=message.text if language == "en" else None)


async def translate_message(message_id: uuid.UUID, source: str, target: str) -> None:
    async with session_scope() as db:
        m = await db.get(ChatMessage, message_id)
        if m is None:
            return
        text = m.text
    ai = text_ai()
    try:
        res = await translate_checked(text, source, target, ai=ai)
        values = dict(text=res.text, status="ready", provider=res.provider, uncertain_spans=res.uncertain_spans,
                      critical_entities=res.critical_entities, clarification_needed=res.clarification_needed)
    except (AIUnavailable, TimeoutError) as e:
        values = dict(text=None, status="unavailable", provider=getattr(ai.translator, "name", "none"),
                      uncertain_spans=[], critical_entities=[], clarification_needed=False)
        _ = e
    async with session_scope() as db:
        m = await db.get(ChatMessage, message_id)
        if m is None:
            return
        t = (await db.execute(select(Translation).where(
            Translation.source_kind == "message", Translation.source_id == message_id,
            Translation.target_language == target).with_for_update())).scalar_one_or_none()
        if t is None:
            t = Translation(source_kind="message", source_id=message_id, source_revision=1, conversation_id=m.conversation_id,
                            source_language=source, target_language=target, **values)
            db.add(t)
        else:
            for k, v in values.items():
                setattr(t, k, v)
        await db.flush()
        await append_event(db, m.conversation_id, "translation.updated", {
            "source_kind": "message", "source_id": str(message_id),
            "translation": translation_out(t).model_dump(mode="json"),
        })
