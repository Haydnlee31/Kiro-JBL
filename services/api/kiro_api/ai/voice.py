"""Synthetic voices via Gemini 3.8 TTS (text -> streamed PCM16 mono 24 kHz). Never a clone of a real person.

Two separate uses with separate models and delivery styles:
1. Kiro Companion (`companion_voice`): `gemini-3.8-flash-tts` — warm, caring and sunny, like a loving grown-up
   daughter chatting on the phone with her parent.
2. Interpreter on nurse calls (`interpreter_voice`): `gemini-3.8-flash-lite-tts` — low-latency voice-agent TTS that
   speaks the final translated caption VERBATIM in a voice matching the SPEAKER's gender (users.voice_gender):
   female speaker -> `Aoede` (configurable), male speaker -> `Charon` (configurable).

Streaming requests to Gemini 3.8 TTS (`stream=True`) return headerless raw 16-bit signed little-endian linear PCM
(`audio/l16`, 24 kHz, mono) directly, matching Kiro's 24 kHz PCM16 pipeline without container transcoding.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import AsyncIterator
from typing import Any

from ..config import Settings, get_settings
from ..languages import text_language
from .adapters import AIUnavailable, _gemini_client

log = logging.getLogger("kiro.voice")
SAMPLE_RATE = 24000
CHUNK_BYTES = 1920  # 40 ms of PCM16 mono 24 kHz for minimal time-to-first-audio

COMPANION_STYLE = (
    "warm, bright, affectionate and unhurried like a caring grown-up daughter chatting with an older parent, "
    "clear natural pacing with gentle pauses, never formal or theatrical"
)
COMPANION_STYLE_LANG = {
    "zh": " in warm everyday Singapore Mandarin",
    "ms": " in warm conversational Singapore Malay",
    "en": " in warm friendly Singapore English",
}

INTERPRETER_STYLE = (
    "neutral, calm, clear and brisk professional live interpreter reading exact translated words verbatim, "
    "even tone, clear pronunciation of numbers, dates and medication names"
)
INTERPRETER_STYLE_LANG = {
    "zh": " in clear standard Mandarin Chinese",
    "ms": " in clear natural Malay",
    "en": " in clear neutral English",
}


def _lang_key(language: str) -> str:
    code = text_language(language.split("-")[0])
    return code if code in ("ms", "zh") else "en"


class GeminiVoice:
    """Streaming Gemini 3.8 TTS (`audio/l16`, 24 kHz mono PCM16)."""

    label = "Gemini TTS"

    def __init__(
        self,
        s: Settings,
        model: str,
        voice: str,
        style: str = COMPANION_STYLE,
        style_lang: dict[str, str] | None = None,
        role: str = "voice",
    ):
        self.s = s
        self.model = model
        self.voice = voice
        self.style = style
        self.style_lang = COMPANION_STYLE_LANG if style_lang is None else style_lang
        self.role = role
        self.name = f"gemini:{model}:{voice}"
        self.last_provider = self.name

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        if not self.s.gemini_api_key:
            raise AIUnavailable("GEMINI_API_KEY is not set")
        lk = _lang_key(language)
        full_style = self.style + self.style_lang.get(lk, "")
        client = _gemini_client(self.s, "v1beta")
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def _produce() -> None:
            try:
                stream = client.interactions.create(
                    model=self.model,
                    input=[{
                        "type": "user_input",
                        "content": [{
                            "type": "text",
                            "text": text,
                            "annotations": [{"type": "speech_metadata", "style": full_style}],
                        }],
                    }],
                    response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": SAMPLE_RATE},
                    generation_config={"speech_config": [{"voice": self.voice}]},
                    store=False,
                    stream=True,
                )
                for event in stream:
                    if getattr(event, "event_type", None) == "step.delta":
                        delta = getattr(event, "delta", None)
                        if delta is not None and getattr(delta, "type", None) == "audio" and getattr(delta, "data", None):
                            raw = base64.b64decode(delta.data)
                            if raw:
                                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", raw))
                loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
            except Exception as e:
                loop.call_soon_threadsafe(queue.put_nowait, ("err", e))

        producer = asyncio.create_task(asyncio.to_thread(_produce))
        pending = b""
        try:
            while True:
                kind, val = await asyncio.wait_for(queue.get(), self.s.ai_timeout_s)
                if kind == "err":
                    log.warning("gemini tts failed (%s): %s", self.role, type(val).__name__)
                    raise AIUnavailable(f"Gemini TTS error ({type(val).__name__})") from val
                if kind == "done":
                    if len(pending) >= 2:
                        cut = len(pending) - (len(pending) % 2)
                        yield pending[:cut]
                    break
                pending += val
                while len(pending) >= CHUNK_BYTES:
                    yield pending[:CHUNK_BYTES]
                    pending = pending[CHUNK_BYTES:]
        except TimeoutError as e:
            raise AIUnavailable("Gemini TTS timeout") from e
        finally:
            await asyncio.gather(producer, return_exceptions=True)


def companion_voice(settings: Settings | None = None, language: str = "en"):
    """Select the standard Kiro Companion voice (Gemini 3.8 Flash TTS)."""
    s = settings or get_settings()
    if s.companion_tts != "gemini":
        return None
    return GeminiVoice(
        s,
        model=s.gemini_tts_model,
        voice=s.gemini_companion_voice,
        style=COMPANION_STYLE,
        style_lang=COMPANION_STYLE_LANG,
        role="companion",
    )


def interpreter_voice(settings: Settings | None = None, gender: str | None = None):
    """Interpreter voice for a SPEAKER of `gender` ('female' | 'male' | None), or None in mock mode."""
    s = settings or get_settings()
    if not s.interpreter_enabled or not s.live_ai_configured or s.interpreter_tts_provider == "none":
        return None
    voice = s.interpreter_gemini_voice(gender)
    g = gender if gender in ("female", "male") else s.interpreter_unknown_gender
    return GeminiVoice(
        s,
        model=s.gemini_interpreter_tts_model,
        voice=voice,
        style=INTERPRETER_STYLE,
        style_lang=INTERPRETER_STYLE_LANG,
        role=f"interpreter-{g}",
    )
