"""Verification tests for the Gemini 4 Neon + Decisions API + Gemini 3.8 TTS + Pure Firebase RTC stack."""

from __future__ import annotations

import time

from kiro_api.ai.adapters import GeminiDrafter, GeminiSpeech, GeminiSummarizer, GeminiTranslator, text_ai
from kiro_api.ai.companion import GeminiCompanionBrain, companion_brain
from kiro_api.ai.decisions import screen_appointment_intent, triage_turn_risk
from kiro_api.ai.insights import GeminiInsights, generate_insights
from kiro_api.ai.intents import GeminiIntentExtractor, intent_extractor
from kiro_api.ai.voice import GeminiVoice, companion_voice, interpreter_voice
from kiro_api.config import Settings
from kiro_api.languages import capabilities
from kiro_api.rtc import mint_media_token, verify_media_token


def _live_settings(**overrides) -> Settings:
    base = dict(
        ai_mode="live",
        gemini_api_key="test-gemini-key",
        tts_enabled=True,
        session_secret="test-secret-key-at-least-32-bytes-long",
    )
    base.update(overrides)
    return Settings(**base)


def test_supported_languages_exclude_cantonese_and_hokkien():
    caps = capabilities(_live_settings())
    codes = [c["code"] for c in caps]
    assert codes == ["en", "zh", "ms"]
    assert all(c["status"] == "supported" for c in caps)


def test_gemini_4_neon_adapters_wired_in_live_mode():
    s = _live_settings()
    ai = text_ai(s)
    assert ai.mode == "live"
    assert isinstance(ai.translator, GeminiTranslator)
    assert isinstance(ai.drafter, GeminiDrafter)
    assert isinstance(ai.summarizer, GeminiSummarizer)
    assert isinstance(ai.speech, GeminiSpeech)
    assert ai.translator.name == "gemini:gemini-3.5-flash-lite"
    assert ai.drafter.name == "gemini:gemini-4-neon"
    assert ai.summarizer.name == "gemini:gemini-4-neon"
    assert ai.speech.name == "gemini:gemini-3.8-flash-tts:Kore"
    assert isinstance(companion_brain(s), GeminiCompanionBrain)
    assert isinstance(intent_extractor(s), GeminiIntentExtractor)
    assert GeminiInsights(s).name == "gemini:gemini-4-neon"


def test_gemini_3_8_tts_voices_match_speaker_gender():
    s = _live_settings()
    comp = companion_voice(s, "zh")
    assert isinstance(comp, GeminiVoice)
    assert comp.model == "gemini-3.8-flash-tts"
    assert comp.voice == "Kore"

    female = interpreter_voice(s, "female")
    male = interpreter_voice(s, "male")
    assert isinstance(female, GeminiVoice)
    assert isinstance(male, GeminiVoice)
    assert female.model == "gemini-3.8-flash-lite-tts"
    assert male.model == "gemini-3.8-flash-lite-tts"
    assert female.voice == "Aoede"
    assert male.voice == "Charon"
    assert female.voice != male.voice


async def test_decisions_api_returns_none_in_mock_mode_and_falls_back_cleanly():
    mock_s = Settings(ai_mode="mock", gemini_api_key="")
    assert await screen_appointment_intent("Can we move to Thursday?", settings=mock_s) is None
    assert await triage_turn_risk("I feel dizzy", settings=mock_s) is None
    ins = await generate_insights(
        {
            "turns": [{"role": "patient", "text": "I feel dizzy today", "english": "I feel dizzy today"}],
            "source_counts": {"messages": 1},
            "open_callbacks": False,
        },
        settings=mock_s,
    )
    assert ins.generator == "rules"
    assert ins.concerns


def test_hmac_media_token_roundtrip_and_tamper_rejection():
    tok = mint_media_token("call-123", "user:abc", "Nurse Aisha", {"role": "nurse", "call_id": "123"}, ttl_s=60)
    claims = verify_media_token(tok)
    assert claims is not None
    assert claims["room"] == "call-123"
    assert claims["identity"] == "user:abc"
    assert claims["metadata"]["role"] == "nurse"

    # Tampered signature must be rejected
    body, sig = tok.split(".", 1)
    tampered = f"{body}.{'A' * len(sig)}"
    assert verify_media_token(tampered) is None

    # Expired token must be rejected
    expired = mint_media_token("call-123", "user:abc", "Nurse Aisha", {}, ttl_s=-5)
    assert verify_media_token(expired) is None
    assert time.time() > 0
