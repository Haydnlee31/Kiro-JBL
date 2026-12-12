"""SpeechRecognizer adapters: audio frames -> original-language transcript events.

`GeminiLiveASR` streams per-speaker PCM audio to Gemini Live Transcribe with manual activity boundaries
so that the worker's VAD, not a second silence detector, determines the utterance keys.
Input PCM16 24 kHz is resampled to 16 kHz mono (`audio/pcm;rate=16000`), which is native to the Live API.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import numpy as np
from kiro_api.config import Settings
from kiro_api.languages import ASR_LANGUAGE_CODES
from websockets.exceptions import WebSocketException

if TYPE_CHECKING:
    from google.genai.types import LiveServerContent

log = logging.getLogger("kiro.asr")

PartialCb = Callable[[str, str], Awaitable[None]]             # (utterance_key, accumulated_text)
FinalCb = Callable[[str, str, str | None], Awaitable[None]]   # (utterance_key, text, provider_item_id)
FailCb = Callable[[str, str], Awaitable[None]]                # (utterance_key, reason)


class ASRError(Exception):
    pass


class ASRStream(Protocol):
    name: str

    async def start(self) -> None: ...
    async def begin(self, key: str) -> None: ...
    async def append(self, pcm: bytes) -> None: ...
    async def commit(self, key: str | None = None) -> None: ...
    async def discard(self) -> None: ...
    async def close(self) -> None: ...


def speech_recognizer(
    settings: Settings, language: str, role: str, on_partial: PartialCb, on_final: FinalCb, on_fail: FailCb
) -> ASRStream:
    if settings.ai_mode == "mock":
        return MockASR(language, on_partial, on_final, on_fail, role)
    if not settings.live_ai_configured or language not in ASR_LANGUAGE_CODES:
        raise ASRError("Speech recognition is not configured")
    code = ASR_LANGUAGE_CODES[language]
    if settings.ai_provider == "openai":
        from .openai_asr import OpenAILiveASR

        return OpenAILiveASR(settings, code, on_partial, on_final, on_fail)
    return GeminiLiveASR(
        settings.gemini_api_key, settings.ai_model("transcription"), [code], on_partial, on_final, on_fail,
        timeout_s=settings.ai_timeout_s,
    )


class MockASR:
    """Deterministic placeholder recognizer for AI_MODE=mock. Output is explicitly labelled as mock."""

    def __init__(self, language: str, on_partial: PartialCb, on_final: FinalCb, on_fail: FailCb, role: str):
        self.name = "mock-asr"
        self.language, self.role = language, role
        self.on_partial, self.on_final, self.on_fail = on_partial, on_final, on_fail
        self._key: str | None = None
        self._bytes = 0
        self._n = 0

    async def start(self) -> None:
        return None

    async def begin(self, key: str) -> None:
        self._key, self._bytes = key, 0

    async def append(self, pcm: bytes) -> None:
        self._bytes += len(pcm)

    async def commit(self, key: str | None = None) -> None:
        if self._key is None:
            return
        if key is not None:
            self._key = key
        self._n += 1
        secs = self._bytes / 2 / 24000
        if self.language == "zh":
            text = f"【模拟字幕】第{self._n}句，约{secs:.1f}秒语音（未使用真实语音识别）"
        elif self.language == "ms":
            text = f"[Sari kata simulasi] Ucapan {self.role} {self._n}, kira-kira {secs:.1f}s"
        else:
            text = f"[Mock caption] {self.role} utterance {self._n}, about {secs:.1f}s of speech (no real recognition)"
        key, self._key = self._key, None
        await self.on_final(key, text, f"mock-{self._n}")

    async def discard(self) -> None:
        self._key = None

    async def close(self) -> None:
        return None


def _resample_24k_to_16k(pcm24: bytes) -> bytes:
    """Downsample 24 kHz PCM16 mono to 16 kHz PCM16 mono (3:2 ratio) for Gemini Live API."""
    if len(pcm24) < 2:
        return b""
    samples = np.frombuffer(pcm24[: len(pcm24) - (len(pcm24) % 2)], dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return b""
    out_len = max(1, round(samples.size * 16000 / 24000))
    x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    out = np.interp(x_new, x_old, samples).clip(-32768, 32767).astype(np.int16)
    return out.tobytes()


_GEMINI_LANGUAGES = {"en": "en-US", "zh": "cmn-Hans-CN", "ms": "ms-MY"}
_GEMINI_RENEW_AFTER_S = 9 * 60
_GEMINI_IDLE_AFTER_S = 105
_MAX_TURNS = 8
_MAX_TEXT = 8000


@dataclass(slots=True)
class _GeminiTurn:
    key: str
    text: str = ""
    partial: str = ""
    finished: bool = False
    discarded: bool = False
    failure: str | None = None
    timeout: asyncio.TimerHandle | None = None


class GeminiLiveASR:
    """One manual activity per VAD utterance. Gemini returns transcripts in order without item IDs."""

    def __init__(
        self,
        api_key: str,
        model: str,
        languages: list[str],
        on_partial: PartialCb,
        on_final: FinalCb,
        on_fail: FailCb,
        keywords: list[str] | None = None,
        *,
        timeout_s: float = 45.0,
    ):
        self.name = f"gemini:{model}"
        self.api_key, self.model, self.languages = api_key, model, languages
        self.keywords = keywords or []
        self.timeout_s = timeout_s
        self.on_partial, self.on_final, self.on_fail = on_partial, on_final, on_fail
        self._resources = AsyncExitStack()
        self._session = None
        self._opening: asyncio.Task | None = None
        self._closed = False
        self._retired = False
        self._renew_at = 0.0
        self._retirement: asyncio.TimerHandle | None = None
        self._reader: asyncio.Task | None = None
        self._dispatcher: asyncio.Task | None = None
        self._callback: asyncio.Future | None = None
        self._closing: asyncio.Task | None = None
        self._changed = asyncio.Event()
        self._current: _GeminiTurn | None = None
        self._turns: deque[_GeminiTurn] = deque()
        self._trailing_boundary = False
        self._seq = 0
        self.audio_bytes_sent = 0

    async def start(self) -> None:
        if self._reader is not None or self._opening is not None:
            raise ASRError("Transcription already started")
        await self._open()

    async def _open(self) -> None:
        if self._closed:
            raise ASRError("Transcription is offline")
        self._opening = asyncio.create_task(self._connect())
        try:
            await self._opening
        except asyncio.CancelledError:
            if self._closed and not asyncio.current_task().cancelling():
                raise ASRError("Transcription is offline") from None
            raise
        finally:
            self._opening = None
        if self._session is None:
            raise ASRError("Transcription is offline")

    async def _connect(self) -> None:
        from google import genai
        from google.genai import types

        if self._closing is not None:
            previous = (self._reader, self._dispatcher, self._closing)
            try:
                async with asyncio.timeout(self.timeout_s):
                    await asyncio.wait(previous)
                for task in previous:
                    if not task.cancelled():
                        task.result()
                if self._closed or not self._retired:
                    raise ASRError("Transcription is offline")
            finally:
                self._retired = False
            self._closing = None
            self._changed.clear()
            self._trailing_boundary = False
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(
                language_codes=[_GEMINI_LANGUAGES.get(code, code) for code in self.languages] or None,
                custom_vocabulary=self.keywords or None,
            ),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True),
                activity_handling="NO_INTERRUPTION",
            ),
        )
        started = asyncio.get_running_loop().time()
        async with AsyncExitStack() as stack, asyncio.timeout(self.timeout_s):
            client = stack.enter_context(
                genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
            )
            aio = await stack.enter_async_context(client.aio)
            session = await stack.enter_async_context(aio.live.connect(model=self.model, config=config))
            if self._closed:
                raise ASRError("Transcription is offline")
            if session.setup_complete is None:
                raise ASRError("Transcription configuration rejected")
            self._resources = stack.pop_all()
            self._session = session
        self._renew_at = started + _GEMINI_RENEW_AFTER_S
        self._schedule_retirement()
        self._dispatcher = asyncio.create_task(self._dispatch())
        self._reader = asyncio.create_task(self._read_loop())

    def _schedule_retirement(self) -> None:
        if self._retirement is not None:
            self._retirement.cancel()
        loop = asyncio.get_running_loop()
        deadline = min(self._renew_at, loop.time() + _GEMINI_IDLE_AFTER_S)
        self._retirement = loop.call_at(deadline, self._retire_if_idle)

    def _retire_if_idle(self) -> None:
        """Never move an unlabelled response or a callback across sockets."""
        if self._retirement is None or self._current is not None or self._turns:
            return
        if self._callback is not None and not self._callback.done():
            return
        if asyncio.get_running_loop().time() >= min(self._renew_at, self._retirement.when()):
            self._retired = True
            self._stop()

    async def _send(self, **kwargs) -> None:
        if self._session is None:
            raise ASRError("Transcription is offline")
        try:
            async with asyncio.timeout(self.timeout_s):
                await self._session.send_realtime_input(**kwargs)
            if self._closed:
                raise ASRError("Transcription is offline")
        except BaseException:
            self._stop()
            raise

    async def begin(self, key: str) -> None:
        from google.genai import types

        if self._closed or self._opening is not None:
            raise ASRError("Transcription is offline")
        self._retire_if_idle()
        if self._retired:
            await self._open()
        if self._session is None:
            raise ASRError("Transcription is offline")
        if self._current is not None or len(self._turns) >= _MAX_TURNS:
            raise ASRError("Too many unfinished utterances")
        self._current = _GeminiTurn(key)
        self._turns.append(self._current)
        await self._send(activity_start=types.ActivityStart())

    async def append(self, pcm: bytes) -> None:
        if not pcm:
            return
        if self._session is None:
            raise ASRError("Transcription is offline")
        if self._current is None:
            return
        from google.genai import types

        pcm16 = _resample_24k_to_16k(pcm)
        if not pcm16:
            return
        await self._send(audio=types.Blob(data=pcm16, mime_type="audio/pcm;rate=16000"))
        self.audio_bytes_sent += len(pcm16)

    async def commit(self, key: str | None = None) -> None:
        from google.genai import types

        turn = self._current
        if turn is None:
            return
        turn.key = key or turn.key
        await self._send(activity_end=types.ActivityEnd())
        if self._session is None:
            return
        self._current = None
        self._schedule_retirement()
        if turn.finished:
            self._changed.set()
        else:
            turn.timeout = asyncio.get_running_loop().call_later(self.timeout_s, self._stop, turn)

    async def discard(self) -> None:
        """Drain the matching server response, but never publish it under a subsequent key."""
        if self._current is not None:
            self._current.discarded = True
            self._current.partial = ""
            await self.commit()

    def _transcription(self, content: LiveServerContent) -> None:
        """Match the oldest unfinished activity, ignoring a separate boundary after its final."""
        if content.interrupted:
            raise ASRError("Transcription interrupted")
        final = content.input_transcription
        interim = content.interim_input_transcription
        status = content.interaction_status
        boundary = status == "IDLE" or (
            content.turn_complete and status in (None, "INTERACTION_STATUS_UNSPECIFIED")
        )
        if final is None and interim is None and not boundary:
            return
        if boundary and final is None and interim is None and self._trailing_boundary:
            self._trailing_boundary = False
            return
        turn = next((entry for entry in self._turns if not entry.finished), self._current)
        if turn is None:
            return
        text, finished = turn.text, bool(boundary)
        if final is not None:
            text += final.text or ""
            finished = finished or (final.finished if final.finished is not None else status != "IN_PROGRESS")
        preview = text
        if interim and not finished:
            preview += interim.text or ""
        if len(preview) > _MAX_TEXT:
            raise ASRError("Transcription too long")
        turn.text, turn.finished = text, finished
        self._trailing_boundary = finished and not boundary
        if turn.finished and turn.timeout is not None:
            turn.timeout.cancel()
            turn.timeout = None
        if not turn.discarded and (not turn.finished or turn is self._current):
            turn.partial = preview.strip()
        self._changed.set()

    async def _dispatch(self) -> None:
        """Coalesce partials and serialize callbacks without blocking the socket reader."""
        while self._session is not None or self._turns:
            await self._changed.wait()
            self._changed.clear()
            while self._turns:
                turn = self._turns[0]
                if turn.finished and turn is not self._current:
                    self._turns.popleft()
                    if turn.discarded:
                        continue
                    if turn.failure:
                        callback = self.on_fail(turn.key, turn.failure)
                    else:
                        self._seq += 1
                        callback = self.on_final(turn.key, turn.text.strip(), f"gemini-live-{self._seq}")
                elif turn.partial:
                    callback = self.on_partial(turn.key, turn.partial)
                    turn.partial = ""
                else:
                    break
                self._callback = asyncio.ensure_future(callback)
                await asyncio.wait({self._callback})
                if not self._callback.cancelled() and (error := self._callback.exception()) is not None:
                    log.warning("Gemini transcription callback failed: %s", type(error).__name__)
                self._callback = None
            self._retire_if_idle()

    async def _read_loop(self) -> None:
        from google.genai.errors import APIError

        try:
            while self._session is not None:
                received = False
                async for response in self._session.receive():
                    received = True
                    if response.server_content is not None:
                        self._transcription(response.server_content)
                    if response.go_away is not None:
                        self._renew_at = 0.0
                        self._retire_if_idle()
                        if self._session is None:
                            return
                if not received:
                    raise ASRError("Transcription stream ended")
        except (ASRError, APIError, OSError, RuntimeError, ValueError, WebSocketException) as exc:
            if (isinstance(exc, APIError) and exc.code == 1008
                    and exc.details == "Session closed due to client inactivity."):
                self._renew_at = 0.0
                self._retire_if_idle()
            else:
                self._retired = False
            if not self._retired:
                log.warning("Gemini transcription interrupted: %s", type(exc).__name__)
        finally:
            self._stop()

    def _stop(self, expired: _GeminiTurn | None = None) -> None:
        """A missing response makes all later unlabelled transcripts unsafe to assign."""
        if self._session is None:
            return
        self._session = None
        if self._retirement is not None:
            self._retirement.cancel()
            self._retirement = None
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
        self._closing = asyncio.create_task(self._cleanup())
        for turn in self._turns:
            if turn.timeout is not None:
                turn.timeout.cancel()
                turn.timeout = None
            if not turn.finished or turn is self._current:
                turn.failure = "transcription_timeout" if turn is expired else "transcription_interrupted"
                turn.finished = True
        self._current = None
        self._changed.set()

    async def _cleanup(self) -> None:
        from google.genai.errors import APIError

        try:
            async with asyncio.timeout(3):
                await self._resources.aclose()
        except (APIError, OSError, RuntimeError, ValueError, WebSocketException) as exc:
            self._retired = False
            log.info("Gemini transcription cleanup: %s", type(exc).__name__)

    async def close(self) -> None:
        self._closed = True
        self._retired = False
        self._stop()
        tasks = [task for task in (self._opening, self._reader, self._dispatcher, self._callback)
                 if task is not None and task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if self._closing is not None:
            tasks.append(asyncio.shield(self._closing))
        await asyncio.gather(*tasks, return_exceptions=True)
        self._reader = self._dispatcher = self._callback = self._closing = None
        self._turns.clear()
        self._changed.clear()
        self._trailing_boundary = False
