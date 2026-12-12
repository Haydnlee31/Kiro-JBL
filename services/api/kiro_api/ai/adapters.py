"""Text AI adapters: Translator, ReplyDrafter, Summarizer, SpeechSynthesizer.

The live adapters share prompts, output schemas, and local checks across Gemini and OpenAI.
Missing credentials yield an explicit `UnavailableAdapter`: callers surface that state rather than fabricating output.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from ..config import Settings, get_settings
from . import AIUnavailable, prompts
from .checks import crosscheck

log = logging.getLogger("kiro.ai")


def validated_json(text: str, schema: dict) -> dict:
    try:
        value = json.loads(text)
    except (ValueError, TypeError, RecursionError) as exc:
        raise AIUnavailable("Provider returned invalid JSON") from exc
    if not Draft202012Validator(schema).is_valid(value):
        raise AIUnavailable("Provider response did not match the required schema")
    return value


# ---------------------------------------------------------------- result types


@dataclass
class TranslationResult:
    text: str
    source_language: str
    target_language: str
    uncertain_spans: list[str] = field(default_factory=list)
    critical_entities: list[str] = field(default_factory=list)
    clarification_needed: bool = False
    checks: list[str] = field(default_factory=list)
    provider: str = ""


@dataclass
class DraftResult:
    text: str
    evidence: list[dict]
    missing_information: list[str]
    review_flags: list[str]
    proposed_action: dict | None
    generator: str


@dataclass
class SummaryResult:
    text: str
    sections: dict
    evidence: list[dict]
    review_flags: list[str]
    generator: str


class Translator(Protocol):
    name: str

    async def translate(self, text: str, source: str, target: str, glossary: list[str] | None = None) -> TranslationResult: ...


class ReplyDrafter(Protocol):
    name: str

    async def draft(self, context: dict) -> DraftResult: ...


class Summarizer(Protocol):
    name: str

    async def summarize(self, context: dict) -> SummaryResult: ...


class SpeechSynthesizer(Protocol):
    name: str

    async def synthesize(self, text: str, language: str) -> bytes: ...


LANG_NAMES = {
    "ms": "Malay (Bahasa Melayu, Singapore usage)",
    "en": "English",
    "zh": "Simplified Chinese (Mandarin)",
}


# ---------------------------------------------------------------- mock implementations (deterministic, no network)

_SAMPLE_PHRASES = (
    {
        "en": "Could I reschedule my appointment?",
        "zh": "请问我的预约可以改期吗？",
        "ms": "Boleh saya tukar tarikh janji temu saya?",
    },
    {
        "en": "Thank you for your message. A nurse will review your question and reply soon.",
        "zh": "谢谢您的留言。护士会查看您的问题，并尽快回复您。",
        "ms": "Terima kasih atas mesej anda. Jururawat akan menyemak soalan anda dan membalasnya tidak lama lagi.",
    },
    {
        "en": "What time works for you?",
        "zh": "您什么时间方便？",
        "ms": "Pukul berapa yang sesuai untuk anda?",
    },
    {"en": "Thank you!", "zh": "谢谢！", "ms": "Terima kasih!"},
)


class MockTranslator:
    name = "mock-translator"

    def __init__(self, samples_only: bool = False):
        self.samples_only = samples_only

    async def translate(self, text, source, target, glossary=None):
        if source == target:
            return TranslationResult(text, source, target, provider=self.name)
        out = next((phrase.get(target) for phrase in _SAMPLE_PHRASES if phrase.get(source) == text), None)
        if out is None:
            if self.samples_only:
                raise AIUnavailable("Practice only translates sample phrases.")
            out = text
        return TranslationResult(
            text=out,
            source_language=source,
            target_language=target,
            uncertain_spans=[],
            critical_entities=re.findall(r"\d+(?::\d+)?", text),
            clarification_needed=False,
            provider=self.name,
        )


class MockDrafter:
    name = "mock-drafter"

    async def draft(self, ctx: dict) -> DraftResult:
        q = (ctx.get("question") or {}).get("text", "")
        facts = ctx.get("facts", [])
        appts = ctx.get("appointments", [])
        low = q.lower()
        evidence: list[dict] = []
        flags: list[str] = []
        missing: list[str] = []
        action = None
        if any(k in low for k in ("medicine", "medication", "tablet", "pill", "dose")) or any(
            k in q for k in ("药", "藥", "吃")
        ):
            meds = [f for f in facts if f["fact_type"] == "medication_instruction" and f["status"] == "active"]
            if meds:
                f = meds[0]
                evidence.append({"kind": "record_fact", "id": f["id"], "version": f["version"]})
                text = (
                    f"Thank you for asking. According to your current record ({f['title']}), the instruction is: "
                    f"{f['content']} If anything is unclear, please tell us and the nurse will explain."
                )
                if any(x["fact_key"] == f["fact_key"] and x["status"] == "superseded" for x in facts):
                    flags.append("superseded_instruction_exists")
            else:
                text = "Thank you for asking. The nurse will check your record and reply."
                missing.append("No active medication instruction on record.")
                flags.append("needs_clinical_review")
        elif any(k in low for k in ("appointment", "reschedule", "book")) or any(
            k in q for k in ("预约", "預約", "复诊", "覆診", "改", "约")
        ):
            booked = [a for a in appts if a["status"] == "booked"]
            if booked:
                a = booked[0]
                evidence.append({"kind": "appointment", "id": a["id"], "version": a["version"]})
                text = (
                    f"Thank you. We can help you change your {a['kind']} appointment. "
                    "Which day and time would suit you better?"
                )
                action = {"tool": "reschedule", "appointment_id": a["id"], "reason": "Patient asked to reschedule"}
                missing.append("Preferred new date and time")
            else:
                text = "Thank you. The nurse will check available appointment times for you."
                missing.append("No booked appointment found")
        else:
            text = "Thank you for your message. A nurse will review your question and reply soon."
            flags.append("needs_clinical_review")
        return DraftResult(text, evidence, missing, flags, action, self.name)


class MockSummarizer:
    name = "mock-summarizer"

    async def summarize(self, ctx: dict) -> SummaryResult:
        segs = ctx.get("segments", [])
        actions = ctx.get("actions", [])
        concerns = [s for s in segs if s["speaker_role"] == "patient"]
        nurse = [s for s in segs if s["speaker_role"] != "patient" and s["speaker_role"] != "system"]
        gaps = [s for s in segs if s["state"] == "gap"]
        done = [a for a in actions if a["status"] == "succeeded"]
        sections = {
            "patient_concerns": [f"Patient said: {s['text']}" for s in concerns[:5]],
            "nurse_statements": [f"Nurse said: {s['text']}" for s in nurse[:5]],
            "completed_actions": [a["description"] for a in done],
            "agreed_follow_up": [],
            "unresolved_questions": [],
            "gaps": ["Part of the call was not transcribed."] if gaps else [],
        }
        lines = ["Summary of your call with the nurse:"]
        if done:
            lines += [f"- {a['description']}" for a in done]
        else:
            lines.append("- No appointment changes were completed during this call.")
        lines.append("Please message us if anything is unclear.")
        evidence = [{"kind": "segment", "id": s["id"], "version": s["revision"]} for s in segs if s["state"] != "gap"][:8]
        evidence += [{"kind": "action", "id": a["id"], "version": a["version"]} for a in done]
        flags = ["transcript_gap"] if gaps else []
        return SummaryResult("\n".join(lines), sections, evidence, flags, self.name)


class UnavailableAdapter:
    name = "unavailable"

    def __init__(self, reason: str):
        self.reason = reason

    async def translate(self, *a, **k):
        raise AIUnavailable(self.reason)

    async def draft(self, *a, **k):
        raise AIUnavailable(self.reason)

    async def summarize(self, *a, **k):
        raise AIUnavailable(self.reason)

    async def synthesize(self, *a, **k):
        raise AIUnavailable(self.reason)


# ---------------------------------------------------------------- Gemini 4 Neon (Interactions API) implementations

_genai_clients: dict[tuple[str, str, float], Any] = {}


def _gemini_client(settings: Settings, api_version: str = "v1"):
    """Pooled Google GenAI SDK client per (api_key, api_version)."""
    from google import genai

    key = (settings.gemini_api_key, api_version, settings.ai_timeout_s)
    c = _genai_clients.get(key)
    if c is None:
        http_opts = {"timeout": int(settings.ai_timeout_s * 1000)}
        if api_version != "v1":
            http_opts["api_version"] = api_version
        c = _genai_clients[key] = genai.Client(api_key=settings.gemini_api_key, http_options=http_opts)
    return c


async def warm_connection(settings: Settings | None = None) -> None:
    """Pre-open pooled HTTPS/TLS connections to Gemini (v1 + v1beta) so the very first turn has no cold start."""
    s = settings or get_settings()
    if s.ai_provider != "gemini" or not s.live_ai_configured:
        return

    def _ping() -> None:
        c1 = _gemini_client(s, "v1")
        _gemini_client(s, "v1beta")
        # Lightweight metadata call opens the TLS + HTTP/2 connection pool to generativelanguage.googleapis.com.
        next(iter(c1.models.list(config={"page_size": 1})), None)

    try:
        await asyncio.wait_for(asyncio.to_thread(_ping), 6)
    except Exception:
        pass


def _early_string_field(buf: str, name: str) -> str | None:
    """Value of a top-level JSON string field once its closing quote has streamed in (None until then)."""
    k = buf.find(f'"{name}"')
    if k < 0:
        return None
    colon = buf.find(":", k + len(name) + 2)
    q = buf.find('"', colon + 1) if colon >= 0 else -1
    if q < 0:
        return None
    i = q + 1
    while i < len(buf):
        if buf[i] == "\\":
            i += 2
            continue
        if buf[i] == '"':
            try:
                return json.loads(buf[q:i + 1])
            except json.JSONDecodeError:
                return None
        i += 1
    return None


async def _structured_stream(
    settings: Settings,
    model: str,
    system: str,
    user: dict,
    schema: dict,
    name: str,
    early_field: str,
    on_early,
    thinking_level: str | None = None,
) -> dict:
    """Deliver the first complete caption string, then validate the full provider response."""
    buf, fired = "", False

    async def consume(delta: str) -> None:
        nonlocal buf, fired
        buf += delta
        if not fired:
            value = _early_string_field(buf, early_field)
            if value is not None:
                fired = True
                await on_early(value)

    if settings.ai_provider == "openai":
        from .openai_provider import structured_text

        text = await structured_text(settings, model, system, user, schema, name, consume)
        return validated_json(text, schema)
    client = _gemini_client(settings, "v1")
    payload = json.dumps(user, ensure_ascii=False, default=str)
    gen_cfg = {"thinking_level": thinking_level or settings.gemini_translation_thinking_level}
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    def _produce() -> None:
        try:
            stream = client.interactions.create(
                model=model,
                system_instruction=system,
                input=payload,
                response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                generation_config=gen_cfg,
                store=False,
                stream=True,
            )
            for event in stream:
                if getattr(event, "event_type", None) == "step.delta":
                    delta = getattr(event, "delta", None)
                    if delta is not None and getattr(delta, "type", None) == "text" and getattr(delta, "text", None):
                        loop.call_soon_threadsafe(queue.put_nowait, ("chunk", delta.text))
            loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
        except Exception as e:
            loop.call_soon_threadsafe(queue.put_nowait, ("err", e))

    producer = asyncio.create_task(asyncio.to_thread(_produce))
    try:
        while True:
            kind, val = await asyncio.wait_for(queue.get(), settings.ai_timeout_s)
            if kind == "err":
                log.warning("gemini stream failed (%s): %s", name, type(val).__name__)
                raise AIUnavailable(f"Provider error ({type(val).__name__})") from val
            if kind == "done":
                break
            await consume(val)
    except AIUnavailable:
        raise
    except TimeoutError as e:
        raise AIUnavailable("Provider timeout") from e
    finally:
        await asyncio.gather(producer, return_exceptions=True)

    return validated_json(buf, schema)


async def _structured(
    settings: Settings,
    model: str,
    system: str,
    user: dict,
    schema: dict,
    name: str,
    thinking_level: str | None = None,
) -> dict:
    """Render identical strict JSON contracts through the selected provider."""
    if settings.ai_provider == "openai":
        from .openai_provider import structured_text

        text = await structured_text(settings, model, system, user, schema, name)
        return validated_json(text, schema)
    client = _gemini_client(settings, "v1")
    payload = json.dumps(user, ensure_ascii=False, default=str)
    gen_cfg = {"thinking_level": thinking_level or settings.gemini_orchestrator_thinking_level}

    def _call():
        return client.interactions.create(
            model=model,
            system_instruction=system,
            input=payload,
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            generation_config=gen_cfg,
            store=False,
        )

    try:
        interaction = await asyncio.wait_for(asyncio.to_thread(_call), settings.ai_timeout_s)
    except Exception as e:
        log.warning("gemini call failed (%s): %s", name, type(e).__name__)
        raise AIUnavailable(f"Provider error ({type(e).__name__})") from e
    text = getattr(interaction, "output_text", None)
    if not text:
        raise AIUnavailable("Empty provider response")
    return validated_json(text, schema)


_STR_LIST = {"type": "array", "items": {"type": "string"}}

TRANSLATION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["translated_text", "source_language", "target_language", "uncertain_spans", "critical_entities",
                 "clarification_needed"],
    "properties": {
        "translated_text": {"type": "string"},
        "source_language": {"type": "string"},
        "target_language": {"type": "string"},
        "uncertain_spans": _STR_LIST,
        "critical_entities": _STR_LIST,
        "clarification_needed": {"type": "boolean"},
    },
}

_EVIDENCE_ITEM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "id", "version"],
    "properties": {
        "kind": {"type": "string", "enum": ["record_fact", "message", "segment", "appointment", "action"]},
        "id": {"type": "string"},
        "version": {"type": "integer"},
    },
}

DRAFT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["draft_text", "evidence", "missing_information", "review_flags", "proposed_administrative_action"],
    "properties": {
        "draft_text": {"type": "string"},
        "evidence": {"type": "array", "items": _EVIDENCE_ITEM},
        "missing_information": _STR_LIST,
        "review_flags": _STR_LIST,
        "proposed_administrative_action": {
            "anyOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["tool", "appointment_id", "reason"],
                    "properties": {
                        "tool": {"type": "string", "enum": ["book", "reschedule", "cancel"]},
                        "appointment_id": {"type": ["string", "null"]},
                        "reason": {"type": "string"},
                    },
                },
            ]
        },
    },
}

SUMMARY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["patient_summary_text", "sections", "evidence", "review_flags"],
    "properties": {
        "patient_summary_text": {"type": "string"},
        "sections": {
            "type": "object",
            "additionalProperties": False,
            "required": ["patient_concerns", "nurse_statements", "completed_actions", "agreed_follow_up",
                         "unresolved_questions", "gaps"],
            "properties": {k: _STR_LIST for k in ["patient_concerns", "nurse_statements", "completed_actions",
                                                  "agreed_follow_up", "unresolved_questions", "gaps"]},
        },
        "evidence": {"type": "array", "items": _EVIDENCE_ITEM},
        "review_flags": _STR_LIST,
    },
}


class LiveTranslator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = settings.model_label("translation")

    supports_early_text = True

    async def translate(self, text, source, target, glossary=None, on_text=None):
        if source == target:
            return TranslationResult(text, source, target, provider=self.name)
        args = (
            self.settings,
            self.settings.ai_model("translation"),
            prompts.TRANSLATION_PROMPT,
            {
                "source_language": LANG_NAMES.get(source, source),
                "target_language": LANG_NAMES.get(target, target),
                "glossary": glossary or [],
                "utterance": text,
            },
            TRANSLATION_SCHEMA,
            "translation",
        )
        if on_text is not None:
            data = await _structured_stream(
                *args,
                early_field="translated_text",
                on_early=on_text,
                thinking_level=self.settings.gemini_translation_thinking_level,
            )
        else:
            data = await _structured(*args, thinking_level=self.settings.gemini_translation_thinking_level)
        return TranslationResult(
            text=data["translated_text"],
            source_language=source,
            target_language=target,
            uncertain_spans=data["uncertain_spans"][:10],
            critical_entities=data["critical_entities"][:20],
            clarification_needed=bool(data["clarification_needed"]),
            provider=self.name,
        )


class LiveDrafter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = settings.model_label("draft")

    async def draft(self, ctx: dict) -> DraftResult:
        ctx = {k: v for k, v in ctx.items() if k != "facts"}
        data = await _structured(
            self.settings,
            self.settings.ai_model("draft"),
            prompts.DRAFT_PROMPT,
            ctx,
            DRAFT_SCHEMA,
            "reply_draft",
        )
        return DraftResult(
            text=data["draft_text"],
            evidence=data["evidence"],
            missing_information=data["missing_information"],
            review_flags=data["review_flags"],
            proposed_action=data["proposed_administrative_action"],
            generator=self.name,
        )


class LiveSummarizer:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = settings.model_label("draft")

    async def summarize(self, ctx: dict) -> SummaryResult:
        data = await _structured(
            self.settings,
            self.settings.ai_model("draft"),
            prompts.SUMMARY_PROMPT,
            ctx,
            SUMMARY_SCHEMA,
            "call_summary",
        )
        return SummaryResult(
            data["patient_summary_text"],
            data["sections"],
            data["evidence"],
            data["review_flags"],
            self.name,
        )


class GeminiSpeech:
    """Unary Gemini 3.8 TTS returning WAV audio (`audio/wav`) for approved message read-aloud."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = f"gemini:{settings.gemini_tts_model}:{settings.gemini_readaloud_voice}"

    async def synthesize(self, text: str, language: str) -> bytes:
        style = "slow, clear, warm and easy to follow for an older adult"
        if language == "ms":
            style += ", in natural Singapore Malay"
        elif language == "zh":
            style += ", in clear neutral Singapore Mandarin"
        client = _gemini_client(self.settings, "v1beta")

        def _call():
            return client.interactions.create(
                model=self.settings.gemini_tts_model,
                input=[{
                    "type": "user_input",
                    "content": [{
                        "type": "text",
                        "text": text,
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }],
                }],
                response_format={"type": "audio", "mime_type": "audio/wav"},
                generation_config={"speech_config": [{"voice": self.settings.gemini_readaloud_voice}]},
                store=False,
            )

        try:
            interaction = await asyncio.wait_for(asyncio.to_thread(_call), self.settings.ai_timeout_s)
            audio = getattr(interaction, "output_audio", None)
            if audio is None or not getattr(audio, "data", None):
                raise AIUnavailable("Empty TTS audio response")
            return base64.b64decode(audio.data)
        except AIUnavailable:
            raise
        except Exception as e:
            raise AIUnavailable(f"Gemini TTS error ({type(e).__name__})") from e


# ---------------------------------------------------------------- factory & helpers


@dataclass
class TextAI:
    translator: Any
    drafter: Any
    summarizer: Any
    speech: Any
    mode: str
    detail: str


_override: TextAI | None = None


def set_override(ai: TextAI | None) -> None:
    """Tests inject deterministic/faulty adapters here."""
    global _override
    _override = ai


def text_ai(settings: Settings | None = None) -> TextAI:
    if _override is not None:
        return _override
    s = settings or get_settings()
    if s.ai_mode == "mock":
        return TextAI(
            MockTranslator(samples_only=s.app_env == "practice"),
            MockDrafter(),
            MockSummarizer(),
            UnavailableAdapter("TTS disabled in mock mode"),
            "mock",
            "Mock AI: deterministic placeholder output, no provider calls.",
        )
    if not s.live_ai_configured:
        detail = f"{s.ai_provider.upper()}_API_KEY is missing. AI assistance unavailable."
        unavailable = UnavailableAdapter(detail)
        return TextAI(unavailable, unavailable, unavailable, unavailable, "live", detail)
    speech: SpeechSynthesizer = UnavailableAdapter("TTS_ENABLED=false")
    if s.tts_enabled:
        if s.ai_provider == "openai":
            from .voice import OpenAIVoice

            speech = OpenAIVoice(s, s.ai_model("tts"), s.voice_for("readaloud"), "readaloud")
        else:
            speech = GeminiSpeech(s)
    return TextAI(
        LiveTranslator(s),
        LiveDrafter(s),
        LiveSummarizer(s),
        speech,
        "live",
        f"Live AI via {'OpenAI' if s.ai_provider == 'openai' else 'Gemini'} ({s.ai_model('orchestrator')}).",
    )


async def translate_checked(
    text: str,
    source: str,
    target: str,
    glossary: list[str] | None = None,
    ai: TextAI | None = None,
    on_early=None,
) -> TranslationResult:
    """Translate and run deterministic number/negation cross-checks. Mismatch -> clarification flag, never auto-fix."""
    ai = ai or text_ai()
    kw = {}
    if on_early is not None and getattr(ai.translator, "supports_early_text", False):
        async def _on_text(t: str) -> None:
            early = TranslationResult(t, source, target, provider=getattr(ai.translator, "name", ""))
            if ai.mode != "mock":
                early.checks = crosscheck(text, source, t, target)
                early.clarification_needed = bool(early.checks)
            await on_early(early)
        kw["on_text"] = _on_text
    res = await asyncio.wait_for(
        ai.translator.translate(text, source, target, glossary, **kw),
        get_settings().ai_timeout_s + 5,
    )
    if ai.mode != "mock":
        res.checks = crosscheck(text, source, res.text, target)
        if res.checks:
            res.clarification_needed = True
    return res
