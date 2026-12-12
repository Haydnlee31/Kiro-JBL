"""The live provider boundary is tested with synthetic data and no network access."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import uuid
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from kiro_api.ai import AIUnavailable, openai_provider
from kiro_api.ai.adapters import text_ai
from kiro_api.ai.companion import companion_brain
from kiro_api.ai.decisions import screen_appointment_intent, triage_turn_risk
from kiro_api.ai.insights import generate_insights
from kiro_api.ai.intents import intent_extractor
from kiro_api.ai.routing import clinic_settings
from kiro_api.ai.voice import OpenAIVoice, companion_voice, interpreter_voice
from kiro_api.config import Settings, get_settings, use_settings
from kiro_api.db import session_scope
from kiro_api.models import AuditEvent, User
from kiro_worker.asr import ASRError, GeminiLiveASR, MockASR, speech_recognizer
from kiro_worker.openai_asr import OpenAILiveASR
from openai import AsyncOpenAI
from sqlalchemy import select


@pytest.fixture
def settings():
    return Settings(
        _env_file=None, ai_mode="live", ai_provider="openai", tts_enabled=True,
        openai_api_key="fake-openai", gemini_api_key="fake-google", openai_decision_model="test-decisions",
        openai_translation_model="test-translation", openai_companion_model="test-companion",
        openai_draft_model="test-writing", openai_orchestrator_model="test-planning",
    )


def _result(name: str) -> dict:
    return {
        "translation": {
            "translated_text": "Good morning", "source_language": "zh", "target_language": "en",
            "uncertain_spans": [], "critical_entities": [], "clarification_needed": False,
        },
        "reply_draft": {
            "draft_text": "Hello!", "evidence": [], "missing_information": [], "review_flags": [],
            "proposed_administrative_action": None,
        },
        "call_summary": {
            "patient_summary_text": "We spoke.", "evidence": [], "review_flags": [],
            "sections": {key: [] for key in ("patient_concerns", "nurse_statements", "completed_actions",
                                            "agreed_follow_up", "unresolved_questions", "gaps")},
        },
        "companion_turn": {
            "reply": "How are you?", "highlights": [], "wants_nurse": False, "remember": [],
            "checkin": {"mood": 4, "pain": None, "medication": None, "sleep": None, "appetite": None},
            "risk": {"level": "none", "category": "none", "reason_en": ""}, "end_conversation": False,
        },
        "risk_triage": {"risk_level": "review", "urgency_score": 3, "confidence": 0.9},
        "staff_insights": {"summary": "Needs review", "key_points": [], "follow_ups": [], "concerns": []},
        "appointment_gate": {"intent": "book", "confidence": 0.95},
        "appointment_intent": {
            "intent": "book", "appointment_id": None, "requested_by": "patient", "rationale": "Requested",
            "quote": "Book a visit", "preference": {
                "date_from": None, "date_to": None, "weekdays": [], "part_of_day": None, "time": None, "text": "",
            },
        },
    }[name]


async def test_openai_responses_all_structured_paths(settings, monkeypatch):
    calls = {}

    async def handle(request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        body = json.loads(request.content)
        assert body["store"] is False
        assert body["instructions"] and "secret-unrelated-fact" not in body["input"]
        output = body["text"]["format"]
        assert output["type"] == "json_schema" and output["strict"]
        name = output["name"]
        calls[name] = body["model"]
        value = json.dumps(_result(name))
        return httpx.Response(200, json={
            "id": "resp_test", "object": "response", "status": "completed",
            "output": [{"type": "message", "role": "assistant", "status": "completed", "id": "msg_test",
                        "content": [{"type": "output_text", "text": value, "annotations": []}]}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        sdk = AsyncOpenAI(api_key="fake-key", base_url="https://api.openai.com/v1", http_client=http)
        monkeypatch.setattr(openai_provider, "client", lambda config: sdk)
        with use_settings(settings):
            stack = text_ai()
            assert (await stack.translator.translate("早安", "zh", "en")).text == "Good morning"
            assert (await stack.drafter.draft({"facts": ["secret-unrelated-fact"]})).text == "Hello!"
            assert (await stack.summarizer.summarize({})).text == "We spoke."
            assert (await companion_brain().respond({})).checkin == {"mood": 4}
            assert (await screen_appointment_intent("Book a visit")).has_intent
            result = await triage_turn_risk("synthetic test")
            assert result.needs_attention and result.risk_level == "urgent"
            turn = {"text": "Book a visit", "role": "patient"}
            assert (await generate_insights({"turns": [turn]})).summary == "Needs review"
            assert (await intent_extractor().extract({"trigger": turn})).intent == "book"
    assert calls == {
        "translation": "test-translation", "reply_draft": "test-writing", "call_summary": "test-writing",
        "companion_turn": "test-companion", "appointment_gate": "test-decisions", "risk_triage": "test-decisions",
        "staff_insights": "test-planning", "appointment_intent": "test-planning",
    }


@pytest.mark.parametrize("status,output", [("completed", "{}"), ("completed", "not json"),
                                            ("incomplete", json.dumps(_result("translation"))), ("completed", "")])
async def test_invalid_or_incomplete_output_is_unavailable(settings, monkeypatch, status, output):
    create = AsyncMock(return_value=SimpleNamespace(status=status, output_text=output))
    monkeypatch.setattr(openai_provider, "client", lambda config: SimpleNamespace(responses=SimpleNamespace(create=create)))
    with pytest.raises(AIUnavailable):
        await text_ai(settings).translator.translate("早安", "zh", "en")


async def test_missing_credentials_never_use_other_provider(settings):
    settings.openai_api_key = ""
    with pytest.raises(AIUnavailable):
        await text_ai(settings).translator.translate("早安", "zh", "en")
    with pytest.raises(AIUnavailable):
        await companion_brain(settings).respond({})
    assert companion_voice(settings) is None and interpreter_voice(settings) is None
    assert await screen_appointment_intent("Book a visit", settings=settings) is None
    with pytest.raises(ASRError):
        speech_recognizer(settings, "zh", "patient", AsyncMock(), AsyncMock(), AsyncMock())
    settings.ai_mode = "mock"
    assert isinstance(speech_recognizer(settings, "zh", "patient", AsyncMock(), AsyncMock(), AsyncMock()), MockASR)
    settings.ai_mode = "live"
    settings.ai_provider = "gemini"
    assert isinstance(speech_recognizer(settings, "zh", "patient", AsyncMock(), AsyncMock(), AsyncMock()), GeminiLiveASR)


class Connection:
    def __init__(self, events):
        self.events = events
        self.sent = []
        self.closed = False

    async def enter(self):
        return self

    __aenter__ = enter

    async def __aexit__(self, *args):
        await self.close()

    async def close(self):
        self.closed = True

    async def send(self, event):
        self.sent.append(event)

    async def recv(self):
        return SimpleNamespace(type="session.updated")

    async def __aiter__(self):
        for event in self.events:
            yield SimpleNamespace(**event)

    def install(self, monkeypatch):
        def connect(**options):
            self.options = options
            return self

        realtime = SimpleNamespace(connect=connect)
        monkeypatch.setattr(openai_provider, "client", lambda config: SimpleNamespace(realtime=realtime))


async def test_openai_manual_vad_maps_reordered_events(settings, monkeypatch):
    prefix = "conversation.item.input_audio_transcription."
    connection = Connection([
        {"type": "input_audio_buffer.committed", "item_id": "first"},
        {"type": "input_audio_buffer.committed", "item_id": "second", "previous_item_id": "first"},
        {"type": prefix + "delta", "item_id": "first", "delta": "早"},
        {"type": prefix + "completed", "item_id": "second", "transcript": "谢谢"},
        {"type": prefix + "completed", "item_id": "second", "transcript": "duplicate"},
        {"type": prefix + "delta", "item_id": "first", "delta": "安"},
        {"type": prefix + "completed", "item_id": "first", "transcript": "早安"},
        {"type": "input_audio_buffer.committed", "item_id": "third"},
        {"type": prefix + "failed", "item_id": "third"},
    ])
    connection.install(monkeypatch)
    partial, final, fail = AsyncMock(), AsyncMock(), AsyncMock()
    recognizer = speech_recognizer(settings, "zh", "patient", partial, final, fail)
    assert isinstance(recognizer, OpenAILiveASR)
    await recognizer.start()
    for key in ("greeting", "thanks", "gap", "short"):
        await recognizer.begin(key)
        await recognizer.append(bytes(4800 if key != "short" else 120))
        await recognizer.commit()
    await asyncio.wait_for(asyncio.gather(recognizer._reader, recognizer._dispatcher), 1)
    assert connection.options == {"extra_query": {"intent": "transcription"}, "max_retries": 0}
    assert connection.sent[0] == {"type": "session.update", "session": {
        "type": "transcription", "audio": {"input": {
            "format": {"type": "audio/pcm", "rate": 24000},
            "transcription": {"model": "gpt-live-transcribe", "languages": ["zh"]},
        }},
    }}
    assert connection.sent[-1]["type"] == "input_audio_buffer.clear"
    partial.assert_awaited_with("greeting", "早安")
    assert [entry.args for entry in final.await_args_list] == [
        ("greeting", "早安", "first"), ("thanks", "谢谢", "second"),
    ]
    assert [entry.args[0] for entry in fail.await_args_list] == ["gap", "short"]
    await recognizer.close()
    assert connection.closed


@pytest.mark.parametrize("model,hint", [
    ("gpt-transcribe", {"languages": ["ms"]}),
    ("gpt-4o-mini-transcribe", {"language": "ms"}),
    ("whisper-1", {"language": "ms"}),
])
async def test_openai_asr_alternate_model_manual_vad(settings, monkeypatch, model, hint):
    connection = Connection([])
    connection.install(monkeypatch)
    settings.openai_transcription_model = model
    recognizer = speech_recognizer(settings, "ms", "patient", AsyncMock(), AsyncMock(), AsyncMock())
    await recognizer.start()
    await recognizer.close()
    audio = connection.sent[0]["session"]["audio"]["input"]
    assert audio["transcription"] == {"model": model, **hint}
    assert audio["turn_detection"] is None


class ASRConnection(Connection):
    def __init__(self):
        super().__init__(asyncio.Queue())
        self.disconnected = asyncio.Event()
        self.close_count = 0

    async def __aiter__(self):
        while True:
            yield await self.events.get()
            self.events.task_done()

    async def feed(self, event_type, item_id, **data):
        if event_type == "committed":
            event_type = "input_audio_buffer.committed"
        else:
            event_type = "conversation.item.input_audio_transcription." + event_type
        self.events.put_nowait(SimpleNamespace(type=event_type, item_id=item_id, **data))
        await asyncio.wait_for(self.events.join(), 1)

    async def close(self):
        self.close_count += 1
        await super().close()
        self.disconnected.set()


@pytest.fixture
async def openai_asr(settings, monkeypatch):
    connection = ASRConnection()
    connection.install(monkeypatch)
    recognizer = speech_recognizer(settings, "en", "patient", AsyncMock(), AsyncMock(), AsyncMock())
    await recognizer.start()
    try:
        yield recognizer, connection
    finally:
        await recognizer.close()
        assert connection.close_count == 1


async def _commit(recognizer, key):
    await recognizer.begin(key)
    await recognizer.append(bytes(4800))
    await recognizer.commit()


async def test_openai_asr_precommit_deltas_match_only_the_acknowledged_item(openai_asr):
    recognizer, connection = openai_asr
    partials = asyncio.Queue()
    recognizer.on_partial.side_effect = lambda *args: partials.put_nowait(args)
    await recognizer.begin("discarded")
    await recognizer.append(bytes(4800))
    await connection.feed("delta", "old", delta="unrelated")
    await recognizer.discard()
    await recognizer.begin("draft")
    await recognizer.append(bytes(4800))
    await connection.feed("delta", "first", delta="Good")
    await connection.feed("delta", "first", delta=" morning")
    await recognizer.commit("greeting")
    await _commit(recognizer, "next")
    await connection.feed("delta", "second", delta="Thanks")
    recognizer.on_partial.assert_not_awaited()
    await connection.feed("committed", "first")
    assert await asyncio.wait_for(partials.get(), 1) == ("greeting", "Good morning")
    await connection.feed("committed", "second", previous_item_id="first")
    await connection.feed("delta", "first", delta="!")
    assert await asyncio.wait_for(partials.get(), 1) == ("greeting", "Good morning!")
    await connection.feed("completed", "first", transcript="Good morning!")
    assert await asyncio.wait_for(partials.get(), 1) == ("next", "Thanks")


async def test_openai_asr_missing_commit_fails_closed(openai_asr, settings):
    recognizer, connection = openai_asr
    settings.ai_timeout_s = 0.1
    await _commit(recognizer, "missing")
    await _commit(recognizer, "unmapped")
    await asyncio.wait_for(connection.disconnected.wait(), 1)
    await asyncio.wait_for(recognizer._dispatcher, 1)
    assert [entry.args for entry in recognizer.on_fail.await_args_list] == [
        ("missing", "transcription_timeout"), ("unmapped", "transcription_interrupted"),
    ]
    with pytest.raises(ASRError, match="offline"):
        await recognizer.begin("late")


async def test_openai_asr_missing_final_releases_later_turns(openai_asr, settings):
    recognizer, connection = openai_asr
    settings.ai_timeout_s = 0.1
    delivered = asyncio.Event()
    recognizer.on_final.side_effect = lambda *_: delivered.set()
    await _commit(recognizer, "one")
    await connection.feed("committed", "first")
    await _commit(recognizer, "two")
    await connection.feed("committed", "second", previous_item_id="first")
    await connection.feed("completed", "second", transcript="Thanks")
    recognizer.on_final.assert_not_awaited()
    await asyncio.wait_for(delivered.wait(), 1)
    await connection.feed("completed", "first", transcript="Too late")
    recognizer.on_fail.assert_awaited_once_with("one", "transcription_timeout")
    recognizer.on_final.assert_awaited_once_with("two", "Thanks", "second")
    assert not connection.closed


async def test_openai_asr_reads_during_slow_callback_and_cancels_on_close(openai_asr):
    recognizer, connection = openai_asr
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_final(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    recognizer.on_final.side_effect = slow_final
    await _commit(recognizer, "one")
    await connection.feed("committed", "first")
    await connection.feed("completed", "first", transcript="First")
    await asyncio.wait_for(started.wait(), 1)
    await _commit(recognizer, "two")
    await connection.feed("committed", "second", previous_item_id="first")
    await connection.feed("completed", "second", transcript="Second")
    reader, dispatcher = recognizer._reader, recognizer._dispatcher
    await asyncio.wait_for(recognizer.close(), 1)
    assert reader.done() and dispatcher.done() and cancelled.is_set() and connection.closed
    recognizer.on_final.assert_awaited_once_with("one", "First", "first")


@pytest.mark.parametrize("error", [
    {"type": "error"},
    {"type": "input_audio_buffer.committed", "item_id": "second", "previous_item_id": "missing"},
])
async def test_openai_asr_reader_failure_closes_socket_and_fails_pending(openai_asr, error):
    recognizer, connection = openai_asr
    await _commit(recognizer, "sent")
    await recognizer.begin("speaking")
    connection.events.put_nowait(SimpleNamespace(**error))
    await asyncio.wait_for(connection.disconnected.wait(), 1)
    await asyncio.wait_for(recognizer._dispatcher, 1)
    assert [entry.args for entry in recognizer.on_fail.await_args_list] == [
        ("sent", "transcription_interrupted"), ("speaking", "transcription_interrupted"),
    ]
    recognizer.on_final.assert_not_awaited()


@pytest.mark.parametrize("response,reason", [
    (SimpleNamespace(type="error"), "configuration rejected"),
    (SimpleNamespace(type="session.updated", session=SimpleNamespace(audio=SimpleNamespace(
        input=SimpleNamespace(turn_detection=SimpleNamespace(type="server_vad"))
    ))), "turn detection is still active"),
])
async def test_openai_asr_rejected_session_closes_without_reader(settings, monkeypatch, response, reason):
    connection = ASRConnection()
    connection.install(monkeypatch)
    connection.recv = AsyncMock(return_value=response)
    recognizer = speech_recognizer(settings, "en", "patient", AsyncMock(), AsyncMock(), AsyncMock())
    with pytest.raises(ASRError, match=reason):
        await recognizer.start()
    assert connection.close_count == 1
    assert recognizer._reader is recognizer._dispatcher is None


async def test_openai_asr_send_timeout_closes_socket(openai_asr, settings):
    recognizer, connection = openai_asr
    settings.ai_timeout_s = 0.1

    async def stalled_send(event):
        await asyncio.Event().wait()

    connection.send = stalled_send
    await recognizer.begin("pending")
    with pytest.raises(TimeoutError):
        await recognizer.append(bytes(4800))
    await asyncio.wait_for(connection.disconnected.wait(), 1)
    await asyncio.wait_for(recognizer._dispatcher, 1)
    recognizer.on_fail.assert_awaited_once_with("pending", "transcription_interrupted")


async def test_openai_asr_callback_error_does_not_drop_the_next_turn(openai_asr, caplog):
    recognizer, connection = openai_asr
    delivered = asyncio.Event()

    async def handle_final(key, text, item_id):
        if key == "one":
            raise RuntimeError("private-test-content")
        delivered.set()

    recognizer.on_final.side_effect = handle_final
    for key in ("one", "two"):
        await _commit(recognizer, key)
        await connection.feed("committed", key)
        await connection.feed("completed", key, transcript="Done")
    await asyncio.wait_for(delivered.wait(), 1)
    assert "private-test-content" not in caplog.text
    recognizer.on_final.assert_awaited_with("two", "Done", "two")


async def test_openai_asr_can_close_from_failure_callback(openai_asr):
    recognizer, connection = openai_asr
    closed = asyncio.Event()

    async def stop_on_failure(*args):
        await recognizer.close()
        closed.set()

    recognizer.on_fail.side_effect = stop_on_failure
    await _commit(recognizer, "one")
    await connection.feed("committed", "first")
    await connection.feed("failed", "first")
    await asyncio.wait_for(closed.wait(), 1)
    assert connection.closed


async def test_stock_speech_and_wav_reject_changed_transcript(settings, monkeypatch):
    pcm = b"\x40\x00\xc0\xff" * 1000
    connection = Connection([
        {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm).decode()},
        {"type": "response.output_audio_transcript.done", "transcript": "Good morning."},
        {"type": "response.done", "response": SimpleNamespace(status="completed")},
    ])
    connection.install(monkeypatch)
    assert isinstance(companion_voice(settings), OpenAIVoice)
    assert interpreter_voice(settings, "male").voice == settings.openai_interpreter_voice_male
    voice = interpreter_voice(settings, "female")
    chunks = [part async for part in voice.stream("Good morning", "en")]
    assert [len(part) for part in chunks] == [1920, 1920, 160]
    assert connection.sent[0]["response"]["audio"]["output"]["voice"] == settings.openai_interpreter_voice_female
    assert connection.closed
    wav = await text_ai(settings).speech.synthesize("Good morning", "en")
    with wave.open(io.BytesIO(wav)) as audio:
        assert audio.getframerate() == 24000 and audio.getnchannels() == 1 and audio.readframes(2000) == pcm
    with pytest.raises(AIUnavailable, match="differed"):
        await text_ai(settings).speech.synthesize("A different script", "en")


@pytest.mark.parametrize("payload", [b"", bytes(4800), b"odd"])
async def test_stock_speech_rejects_invalid_or_silent_pcm(settings, monkeypatch, payload):
    connection = Connection([
        {"type": "response.output_audio.delta", "delta": base64.b64encode(payload).decode()},
        {"type": "response.output_audio_transcript.done", "transcript": "Hello"},
        {"type": "response.done", "response": SimpleNamespace(status="completed")},
    ])
    connection.install(monkeypatch)
    with pytest.raises(AIUnavailable, match="Incomplete speech"):
        await text_ai(settings).speech.synthesize("Hello", "en")


async def test_admin_switch_is_scoped_audited_and_csrf_protected(login, monkeypatch):
    base = get_settings()
    monkeypatch.setattr(base, "ai_mode", "live")
    monkeypatch.setattr(base, "gemini_api_key", "private-google-key")
    monkeypatch.setattr(base, "ai_provider_admin_emails", "NURSE.AISHA@demo.kiro, patient.lin@demo.kiro")
    admin, doctor, patient = await login("aisha"), await login("chen"), await login("lin")
    path = "/v1/settings/ai-provider"
    assert "manage_ai_provider" in admin.me["capabilities"]
    for account in (doctor, patient):
        assert "manage_ai_provider" not in account.me["capabilities"]
        assert (await account.get(path)).status_code == 404
        assert (await account.patch(path, {"provider": "openai"})).status_code == 404
    assert (await admin.http.patch(path, json={"provider": "openai"})).status_code == 403
    assert (await admin.patch(path, {"provider": "openai"})).status_code == 409
    monkeypatch.setattr(base, "openai_api_key", "private-openai-key")
    changed = await admin.patch(path, {"provider": "openai"})
    assert changed.json() == {"active": "openai", "default": "gemini", "configured": ["gemini", "openai"], "overridden": True}
    assert "private-" not in (await admin.get(path)).text
    assert "OpenAI" in (await doctor.get("/v1/status")).json()["ai_detail"]
    assert (await patient.get("/v1/status")).json()["ai_detail"] == ""
    async with session_scope() as db:
        actor = await db.get(User, uuid.UUID(admin.me["id"]))
        assert await db.scalar(select(AuditEvent.id).where(AuditEvent.action == "ai.provider.openai",
                                                         AuditEvent.entity_id == actor.org_id))
        selected = await clinic_settings(db, actor.org_id)
        other = await clinic_settings(db, uuid.uuid4())

    async def child(config):
        with use_settings(config):
            await asyncio.sleep(0)
            return get_settings().ai_provider

    assert await asyncio.gather(child(selected), child(other)) == ["openai", "gemini"]
    assert get_settings().ai_provider == "gemini"
    assert (await admin.patch(path, {"provider": "default"})).json()["active"] == "gemini"
    assert not (await admin.get(path)).json()["overridden"]
