"""OpenAI Realtime transcription with app-controlled VAD and per-utterance ordering."""

from __future__ import annotations

import asyncio
import base64
import logging
from collections import deque
from dataclasses import dataclass

from kiro_api.ai import openai_provider
from kiro_api.config import Settings
from openai import OpenAIError
from websockets.exceptions import WebSocketException

from .asr import ASRError, FailCb, FinalCb, PartialCb

log = logging.getLogger("kiro.asr.openai")
MAX_TURNS = 8
MAX_TEXT = 8000


@dataclass(slots=True)
class _Turn:
    key: str
    item_id: str | None = None
    partial: str = ""
    partial_ready: bool = False
    transcript: str | None = None
    failure: str | None = None
    timeout: asyncio.TimerHandle | None = None


async def _close_socket(connection) -> None:
    try:
        async with asyncio.timeout(3):
            await connection.close()
    except (OSError, RuntimeError, WebSocketException, OpenAIError) as exc:
        log.info("Transcription connection cleanup: %s", type(exc).__name__)


class OpenAILiveASR:
    def __init__(
        self, settings: Settings, language: str, on_partial: PartialCb, on_final: FinalCb, on_fail: FailCb
    ):
        self.settings = settings
        self.language = language
        self.name = settings.model_label("transcription")
        self.on_partial, self.on_final, self.on_fail = on_partial, on_final, on_fail
        self._connection = None
        self._reader: asyncio.Task | None = None
        self._dispatcher: asyncio.Task | None = None
        self._callback: asyncio.Future | None = None
        self._closing: asyncio.Task | None = None
        self._changed = asyncio.Event()
        self._current: str | None = None
        self._bytes = 0
        self._turns: deque[_Turn] = deque()
        self._early: dict[str, str] = {}
        self._last_item_id: str | None = None

    async def start(self) -> None:
        if self._reader is not None or self._connection is not None:
            raise ASRError("Transcription already started")
        model = self.settings.ai_model("transcription")
        client = openai_provider.client(self.settings)
        language = (
            {"languages": [self.language]} if model.startswith(("gpt-live-transcribe", "gpt-transcribe"))
            else {"language": self.language}
        )
        audio_input = {
            "format": {"type": "audio/pcm", "rate": 24000},
            "transcription": {"model": model, **language},
        }
        if not model.startswith(("gpt-live-transcribe", "gpt-realtime-whisper")):
            audio_input["turn_detection"] = None
        session = {"type": "transcription", "audio": {"input": audio_input}}
        try:
            async with asyncio.timeout(self.settings.ai_timeout_s):
                self._connection = await client.realtime.connect(
                    extra_query={"intent": "transcription"}, max_retries=0
                ).enter()
                await self._connection.send({"type": "session.update", "session": session})
                while True:
                    event = await self._connection.recv()
                    if event.type in ("session.updated", "transcription_session.updated"):
                        confirmed = getattr(event, "session", None)
                        confirmed_input = getattr(getattr(confirmed, "audio", None), "input", confirmed)
                        if getattr(confirmed_input, "turn_detection", None) is not None:
                            raise ASRError("Provider turn detection is still active")
                        break
                    if event.type == "error":
                        raise ASRError("Transcription configuration rejected")
        except BaseException:
            await self.close()
            raise
        self._dispatcher = asyncio.create_task(self._dispatch())
        self._reader = asyncio.create_task(self._read())

    async def _send(self, event: dict) -> None:
        if self._connection is None or self._reader is None or self._reader.done():
            raise ASRError("Transcription is offline")
        try:
            async with asyncio.timeout(self.settings.ai_timeout_s):
                await self._connection.send(event)
        except BaseException:
            self._stop()
            raise

    async def begin(self, key: str) -> None:
        if self._connection is None:
            raise ASRError("Transcription is offline")
        if self._current is not None or len(self._turns) >= MAX_TURNS:
            raise ASRError("Too many unfinished utterances")
        self._current, self._bytes = key, 0

    async def append(self, pcm: bytes) -> None:
        if self._current is None or not pcm:
            return
        await self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode("ascii")})
        self._bytes += len(pcm)

    async def commit(self, key: str | None = None) -> None:
        if self._current is None:
            return
        final_key = key or self._current
        if self._bytes < 4800:
            self._turns.append(_Turn(final_key, failure="utterance_too_short"))
            self._changed.set()
            await self.discard()
            return
        turn = _Turn(final_key)
        self._turns.append(turn)
        turn.timeout = asyncio.get_running_loop().call_later(self.settings.ai_timeout_s, self._expire, turn)
        self._current = None
        await self._send({"type": "input_audio_buffer.commit"})

    async def discard(self) -> None:
        if self._current is not None:
            self._current = None
            if self._unbound() is None:
                self._early.clear()
            await self._send({"type": "input_audio_buffer.clear"})

    def _unbound(self) -> _Turn | None:
        return next((turn for turn in self._turns if turn.timeout and turn.item_id is None), None)

    def _finish(self, turn: _Turn, *, transcript: str | None = None, failure: str | None = None) -> None:
        if turn.timeout is not None:
            turn.timeout.cancel()
            turn.timeout = None
        turn.transcript, turn.failure = transcript, failure
        if failure:
            turn.partial_ready = False
        self._changed.set()

    def _expire(self, turn: _Turn) -> None:
        """A missing acknowledgement makes further FIFO assignments unsafe; a bound item can expire alone."""
        self._finish(turn, failure="transcription_timeout")
        if turn.item_id is None:
            self._stop()

    def _bind(self, event) -> None:
        turn = self._unbound()
        previous = getattr(event, "previous_item_id", None)
        if (turn is None or not event.item_id or event.item_id == self._last_item_id
                or (previous is not None and previous != self._last_item_id)):
            raise ASRError("Unexpected transcription commit")
        turn.item_id = self._last_item_id = event.item_id
        turn.partial = self._early.pop(event.item_id, "")
        if self._current is None and self._unbound() is None:
            self._early.clear()
        if turn.partial:
            turn.partial_ready = True
            self._changed.set()

    def _transcription(self, event) -> None:
        item_id = event.item_id
        if not item_id:
            raise ASRError("Missing transcription item ID")
        turn = next((entry for entry in self._turns if entry.item_id == item_id), None)
        if turn is not None and turn.timeout is None:
            return
        if event.type.endswith(".delta") and event.delta:
            if turn is None and self._current is None and self._unbound() is None:
                return
            partial = (turn.partial if turn else self._early.get(item_id, "")) + event.delta
            if len(partial) > MAX_TEXT:
                raise ASRError("Transcription too long")
            if turn is None:
                if item_id not in self._early and len(self._early) >= MAX_TURNS:
                    raise ASRError("Too many unbound transcripts")
                self._early[item_id] = partial
            else:
                turn.partial, turn.partial_ready = partial, True
                self._changed.set()
        elif turn and event.type.endswith((".completed", ".failed")):
            if event.type.endswith(".completed") and len(event.transcript) <= MAX_TEXT:
                self._finish(turn, transcript=event.transcript.strip())
            else:
                self._finish(turn, failure="transcription_failed")

    async def _dispatch(self) -> None:
        """Coalesce partials and serialize terminal callbacks without blocking the socket reader."""
        while self._connection is not None or self._turns:
            await self._changed.wait()
            self._changed.clear()
            while self._turns:
                turn = self._turns[0]
                if turn.partial_ready:
                    turn.partial_ready = False
                    callback = self.on_partial(turn.key, turn.partial)
                elif turn.timeout is not None:
                    break
                else:
                    self._turns.popleft()
                    if turn.failure:
                        callback = self.on_fail(turn.key, turn.failure)
                    else:
                        callback = self.on_final(turn.key, turn.transcript, turn.item_id)
                self._callback = asyncio.ensure_future(callback)
                await asyncio.wait({self._callback})
                if not self._callback.cancelled() and (error := self._callback.exception()) is not None:
                    log.warning("Transcription callback failed: %s", type(error).__name__)
                self._callback = None

    async def _read(self) -> None:
        try:
            async for event in self._connection:
                if event.type == "error":
                    raise ASRError("Transcription unavailable")
                if event.type == "input_audio_buffer.committed":
                    self._bind(event)
                elif event.type.startswith("conversation.item.input_audio_transcription."):
                    self._transcription(event)
        except (ASRError, OSError, RuntimeError, ValueError, WebSocketException, OpenAIError) as exc:
            log.warning("OpenAI transcription interrupted: %s", type(exc).__name__)
        finally:
            self._stop()

    def _stop(self) -> None:
        if self._connection is None:
            return
        connection, self._connection = self._connection, None
        self._closing = asyncio.create_task(_close_socket(connection))
        if self._reader is not None and self._reader is not asyncio.current_task():
            self._reader.cancel()
        for turn in self._turns:
            if turn.timeout is not None:
                self._finish(turn, failure="transcription_interrupted")
        if self._current:
            self._turns.append(_Turn(self._current, failure="transcription_interrupted"))
        self._current = None
        self._early.clear()
        self._changed.set()

    async def close(self) -> None:
        self._stop()
        tasks = [task for task in (self._reader, self._dispatcher, self._callback)
                 if task is not None and task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if self._closing is not None:
            tasks.append(asyncio.shield(self._closing))
        await asyncio.gather(*tasks, return_exceptions=True)
        self._reader = self._dispatcher = self._callback = self._closing = None
        self._turns.clear()
        self._last_item_id = None
        self._changed.clear()
