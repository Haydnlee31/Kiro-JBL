"""Exercise the locked Gemini Live SDK against a synthetic, in-memory WebSocket."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from google import genai
from google.genai import live
from kiro_api.config import Settings
from kiro_worker.asr import ASRError, GeminiLiveASR, speech_recognizer


class LiveSocket:
    def __init__(self):
        self.setup = {"setupComplete": {}}
        self.sent = []
        self.incoming = asyncio.Queue()
        self.calls = asyncio.Queue()
        self.closed = asyncio.Event()
        self.close_count = 0

    @asynccontextmanager
    async def connect(self, uri, **kwargs):
        assert "v1beta" in uri
        try:
            yield self
        finally:
            self.close_count += 1
            self.closed.set()

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self, **kwargs):
        if self.setup is not None:
            setup, self.setup = self.setup, None
            return json.dumps(setup).encode()
        message = await self.incoming.get()
        self.incoming.task_done()
        if isinstance(message, Exception):
            raise message
        return json.dumps({"serverContent": message}).encode()

    async def feed(self, **content):
        self.incoming.put_nowait(content)
        await asyncio.wait_for(self.incoming.join(), 1)

    def callback(self, kind):
        return AsyncMock(side_effect=lambda *args: self.calls.put_nowait((kind, *args)))

    async def next_call(self):
        return await asyncio.wait_for(self.calls.get(), 1)


@pytest.fixture
def socket(monkeypatch):
    connection = LiveSocket()
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "false")
    monkeypatch.setattr(live, "ws_connect", connection.connect)
    return connection


def _recognizer(socket, language="en"):
    settings = Settings(
        _env_file=None, ai_mode="live", ai_provider="gemini", gemini_api_key="fake-google", ai_timeout_s=2,
    )
    return speech_recognizer(
        settings, language, "patient",
        socket.callback("partial"), socket.callback("final"), socket.callback("fail"),
    )


@pytest.fixture
async def stream(socket):
    recognizer = _recognizer(socket)
    await recognizer.start()
    try:
        yield recognizer
    finally:
        await recognizer.close()


async def _commit(stream, key):
    await stream.begin(key)
    await stream.append(bytes(4800))
    await stream.commit()


@pytest.mark.parametrize("language,hint", [("en", "en-US"), ("zh", "cmn-Hans-CN"), ("ms", "ms-MY")])
async def test_setup_language_and_manual_vad_audio(socket, language, hint):
    recognizer = _recognizer(socket, language)
    assert isinstance(recognizer, GeminiLiveASR) and recognizer.timeout_s == 2
    recognizer.keywords = ["Kiro"]
    await recognizer.start()
    try:
        await _commit(recognizer, "first")
        await recognizer.commit()
        setup, start, chunk, end = socket.sent
        config = setup["setup"]
        assert config["model"] == "models/gemini-transcribe-live-1"
        assert config["generationConfig"]["responseModalities"] == ["TEXT"]
        assert config["inputAudioTranscription"] == {"language_codes": [hint], "custom_vocabulary": ["Kiro"]}
        assert config["realtimeInputConfig"]["automatic_activity_detection"] == {"disabled": True}
        assert config["realtimeInputConfig"]["activity_handling"] == "NO_INTERRUPTION"
        assert start == {"realtime_input": {"activityStart": {}}}
        assert end == {"realtime_input": {"activityEnd": {}}}
        audio = chunk["realtime_input"]["audio"]
        assert audio["mime_type"] == "audio/pcm;rate=16000"
        assert len(base64.b64decode(audio["data"])) == recognizer.audio_bytes_sent == 3200
    finally:
        await recognizer.close()
    assert socket.close_count == 1 and socket.calls.empty()


async def test_queued_finals_survive_sdk_turn_boundaries_and_overlapping_speech(stream, socket):
    await _commit(stream, "one")
    await _commit(stream, "two")
    await stream.begin("three")
    await socket.feed(interimInputTranscription={"text": "Uncertain"})
    assert await socket.next_call() == ("partial", "one", "Uncertain")
    await socket.feed(inputTranscription={"text": "First."})
    assert await socket.next_call() == ("final", "one", "First.", "gemini-live-1")
    await socket.feed(turnComplete=True)
    await socket.feed(inputTranscription={"text": "Second.", "finished": True}, turnComplete=True)
    assert await socket.next_call() == ("final", "two", "Second.", "gemini-live-2")
    await socket.feed(interimInputTranscription={"text": "Thir"})
    assert await socket.next_call() == ("partial", "three", "Thir")
    await stream.commit("renamed")
    await socket.feed(inputTranscription={"text": "Third."}, interactionStatus="IDLE")
    assert await socket.next_call() == ("final", "renamed", "Third.", "gemini-live-3")


async def test_fragmented_transcript_replaces_interims_and_never_promotes_unconfirmed_text(stream, socket):
    await _commit(stream, "first")
    await _commit(stream, "second")
    await socket.feed(inputTranscription={"text": "Please ", "finished": False})
    assert await socket.next_call() == ("partial", "first", "Please")
    await socket.feed(interimInputTranscription={"text": "wait"})
    assert await socket.next_call() == ("partial", "first", "Please wait")
    await socket.feed(inputTranscription={"text": "call.", "finished": True}, turnComplete=True)
    assert await socket.next_call() == ("final", "first", "Please call.", "gemini-live-1")
    await socket.feed(interimInputTranscription={"text": "not confirmed"})
    assert await socket.next_call() == ("partial", "second", "not confirmed")
    await socket.feed(turnComplete=True)
    assert await socket.next_call() == ("final", "second", "", "gemini-live-2")


async def test_final_before_local_commit_and_discarded_reply_are_consumed_once(stream, socket):
    await stream.begin("temporary")
    await socket.feed(inputTranscription={"text": "你好", "finished": True}, turnComplete=True)
    assert await socket.next_call() == ("partial", "temporary", "你好")
    await stream.commit("greeting")
    assert await socket.next_call() == ("final", "greeting", "你好", "gemini-live-1")
    await stream.begin("noise")
    await stream.append(bytes(4800))
    await stream.discard()
    await _commit(stream, "next")
    await socket.feed(interimInputTranscription={"text": "ignore"})
    await socket.feed(inputTranscription={"text": "discard this"}, turnComplete=True)
    await socket.feed(inputTranscription={"text": "谢谢"}, turnComplete=True)
    assert await socket.next_call() == ("final", "next", "谢谢", "gemini-live-2")


async def test_timeout_fails_closed_instead_of_shifting_unlabelled_replies(stream, socket):
    stream.timeout_s = 0.05
    await _commit(stream, "lost")
    await _commit(stream, "queued")
    await stream.begin("speaking")
    assert await socket.next_call() == ("fail", "lost", "transcription_timeout")
    assert await socket.next_call() == ("fail", "queued", "transcription_interrupted")
    assert await socket.next_call() == ("fail", "speaking", "transcription_interrupted")
    await asyncio.wait_for(socket.closed.wait(), 1)
    with pytest.raises(ASRError, match="offline"):
        await stream.begin("late")
    await stream.close()
    assert socket.close_count == 1 and socket.calls.empty()


async def test_reader_failure_releases_resources_without_logging_content(stream, socket, caplog):
    await _commit(stream, "sent")
    socket.incoming.put_nowait(OSError("private test content"))
    assert await socket.next_call() == ("fail", "sent", "transcription_interrupted")
    await asyncio.wait_for(socket.closed.wait(), 1)
    assert "private test content" not in caplog.text


async def test_empty_sdk_iterator_fails_pending_without_spinning(stream, socket, monkeypatch):
    await _commit(stream, "first")
    await _commit(stream, "second")
    await socket.feed(interimInputTranscription={"text": "Hello"})
    assert await socket.next_call() == ("partial", "first", "Hello")
    exhausted = MagicMock()
    monkeypatch.setattr(live.AsyncSession, "receive", exhausted)
    await socket.feed(inputTranscription={"text": "Hello!"}, turnComplete=True)
    assert await socket.next_call() == ("final", "first", "Hello!", "gemini-live-1")
    assert await socket.next_call() == ("fail", "second", "transcription_interrupted")
    exhausted.assert_called_once()


async def test_oversized_transcript_fails_without_publication(stream, socket):
    await _commit(stream, "long")
    await socket.feed(inputTranscription={"text": "a" * 8001}, turnComplete=True)
    assert await socket.next_call() == ("fail", "long", "transcription_interrupted")
    stream.on_final.assert_not_awaited()


async def test_failure_callback_can_close_without_awaiting_itself(stream, socket):
    closed = asyncio.Event()

    async def stop_on_failure(*args):
        await stream.close()
        closed.set()

    stream.on_fail.side_effect = stop_on_failure
    await _commit(stream, "one")
    await socket.feed(interrupted=True)
    await asyncio.wait_for(closed.wait(), 1)
    assert socket.close_count == 1


@pytest.mark.parametrize("finished", [None, False])
async def test_in_progress_boundary_does_not_end_an_incomplete_transcript(stream, socket, finished):
    await _commit(stream, "one")
    await socket.feed(inputTranscription={"text": "No ", "finished": finished},
                      turnComplete=True, interactionStatus="IN_PROGRESS")
    assert await socket.next_call() == ("partial", "one", "No")
    await socket.feed(inputTranscription={"text": "thanks."}, interactionStatus="IDLE")
    assert await socket.next_call() == ("final", "one", "No thanks.", "gemini-live-1")


async def test_stalled_send_closes_socket_and_fails_active_turn(stream, socket):
    async def blocked_send(raw):
        await asyncio.Event().wait()

    stream.timeout_s = 0.05
    await stream.begin("speaking")
    socket.send = blocked_send
    with pytest.raises(TimeoutError):
        await stream.append(bytes(4800))
    assert await socket.next_call() == ("fail", "speaking", "transcription_interrupted")
    await asyncio.wait_for(socket.closed.wait(), 1)


async def test_rejected_setup_releases_both_clients_and_socket(socket, monkeypatch):
    client = genai.Client(api_key="fake-google", http_options={"api_version": "v1beta"})
    client.close = Mock(wraps=client.close)
    client.aio.aclose = AsyncMock(wraps=client.aio.aclose)
    monkeypatch.setattr(genai, "Client", lambda **kwargs: client)
    socket.setup = {"error": {"code": 400}}
    recognizer = _recognizer(socket)
    with pytest.raises(ASRError, match="configuration rejected"):
        await recognizer.start()
    await recognizer.close()
    assert socket.close_count == 1
    client.close.assert_called_once()
    client.aio.aclose.assert_awaited_once()


async def test_stalled_setup_closes_socket_without_starting_background_work(socket):
    socket.setup = None
    recognizer = _recognizer(socket)
    recognizer.timeout_s = 0.1
    with pytest.raises(TimeoutError):
        await recognizer.start()
    assert socket.close_count == 1 and recognizer._reader is recognizer._dispatcher is None


async def test_slow_callback_does_not_stall_socket_and_close_cancels_work(stream, socket):
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def slow_final(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    stream.on_final.side_effect = slow_final
    await _commit(stream, "one")
    await socket.feed(inputTranscription={"text": "First"}, turnComplete=True)
    await asyncio.wait_for(started.wait(), 1)
    await _commit(stream, "two")
    await socket.feed(inputTranscription={"text": "Second"}, turnComplete=True)
    reader, dispatcher = stream._reader, stream._dispatcher
    await asyncio.wait_for(stream.close(), 1)
    assert reader.done() and dispatcher.done() and cancelled.is_set() and socket.closed.is_set()
    stream.on_final.assert_awaited_once_with("one", "First", "gemini-live-1")


async def test_callback_error_does_not_drop_next_turn_or_log_content(stream, socket, caplog):
    stream.on_partial.side_effect = RuntimeError("private test content")
    await _commit(stream, "one")
    await socket.feed(interimInputTranscription={"text": "partial"})
    await socket.feed(inputTranscription={"text": "First"}, turnComplete=True)
    assert await socket.next_call() == ("final", "one", "First", "gemini-live-1")
    assert "private test content" not in caplog.text
