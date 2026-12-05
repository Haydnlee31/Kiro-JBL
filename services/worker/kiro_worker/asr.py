"""SpeechRecognizer adapters: audio frames -> original-language transcript events.

`GeminiLiveASR` streams per-speaker PCM audio to the Gemini Live API (`gemini-3.5-transcribe-live`) with
`input_audio_transcription` and Hybrid VAD (`audio_stream_end=True` on turn commit).
Input PCM16 24 kHz is resampled to 16 kHz mono (`audio/pcm;rate=16000`), which is native to the Live API.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Protocol

import numpy as np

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
    out_len = max(1, int(round(samples.size * 16000 / 24000)))
    x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    out = np.interp(x_new, x_old, samples).clip(-32768, 32767).astype(np.int16)
    return out.tobytes()


class GeminiLiveASR:
    """Real-time streaming transcription via Gemini Live API (`gemini-3.5-transcribe-live`)."""

    def __init__(
        self,
        api_key: str,
        model: str,
        languages: list[str],
        on_partial: PartialCb,
        on_final: FinalCb,
        on_fail: FailCb,
        keywords: list[str] | None = None,
    ):
        self.name = f"gemini:{model}"
        self.api_key, self.model, self.languages = api_key, model, languages
        self.keywords = keywords or []
        self.on_partial, self.on_final, self.on_fail = on_partial, on_final, on_fail
        self._ctx_mgr = None
        self._session = None
        self._reader: asyncio.Task | None = None
        self._current: str | None = None
        self._awaiting_commit: deque[str] = deque()
        self._accumulated: dict[str, str] = {}
        self._seq = 0
        self._closed = False
        self.audio_bytes_sent = 0

    async def start(self) -> None:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(),
        )
        self._ctx_mgr = client.aio.live.connect(model=self.model, config=config)
        self._session = await self._ctx_mgr.__aenter__()
        self._reader = asyncio.create_task(self._read_loop())

    async def begin(self, key: str) -> None:
        self._current = key
        self._accumulated[key] = ""

    async def append(self, pcm: bytes) -> None:
        if self._closed or self._session is None or self._current is None or not pcm:
            return
        from google.genai import types

        pcm16 = _resample_24k_to_16k(pcm)
        if not pcm16:
            return
        self.audio_bytes_sent += len(pcm16)
        await self._session.send_realtime_input(
            audio=types.Blob(data=pcm16, mime_type="audio/pcm;rate=16000")
        )

    async def commit(self, key: str | None = None) -> None:
        if self._closed or self._session is None or self._current is None:
            return
        final_key = key or self._current
        if final_key != self._current and self._current in self._accumulated:
            self._accumulated[final_key] = self._accumulated.pop(self._current)
        self._current = None
        self._awaiting_commit.append(final_key)
        # Hybrid VAD: notify Gemini Live immediately that the speaker finished this segment.
        await self._session.send_realtime_input(audio_stream_end=True)

    async def discard(self) -> None:
        if self._current:
            self._accumulated.pop(self._current, None)
        self._current = None

    async def close(self) -> None:
        self._closed = True
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
            self._reader = None
        if self._ctx_mgr is not None:
            try:
                await self._ctx_mgr.__aexit__(None, None, None)
            except Exception:
                pass
            self._ctx_mgr = None
            self._session = None

    async def _read_loop(self) -> None:
        try:
            async for response in self._session.receive():
                sc = getattr(response, "server_content", None)
                if sc is None:
                    continue
                interim = getattr(sc, "interim_input_transcription", None)
                if interim and getattr(interim, "text", None):
                    key = self._current or (self._awaiting_commit[0] if self._awaiting_commit else None)
                    if key:
                        text = interim.text.strip()
                        if text:
                            await self.on_partial(key, text)
                final = getattr(sc, "input_transcription", None)
                if final and getattr(final, "text", None):
                    chunk_text = final.text.strip()
                    if not chunk_text:
                        continue
                    if self._awaiting_commit:
                        key = self._awaiting_commit.popleft()
                        prev = self._accumulated.pop(key, "")
                        full = f"{prev} {chunk_text}".strip() if prev else chunk_text
                        self._seq += 1
                        await self.on_final(key, full, f"gemini-live-{self._seq}")
                    elif self._current:
                        prev = self._accumulated.get(self._current, "")
                        full = f"{prev} {chunk_text}".strip() if prev else chunk_text
                        self._accumulated[self._current] = full
                        await self.on_partial(self._current, full)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if self._closed:
                return
            log.warning("gemini live asr stream closed: %s", type(e).__name__)
            pending = list(self._awaiting_commit)
            self._awaiting_commit.clear()
            if self._current:
                pending.append(self._current)
                self._current = None
            for k in pending:
                await self.on_fail(k, f"ASR stream error ({type(e).__name__})")
