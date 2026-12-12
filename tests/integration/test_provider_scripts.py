"""Synthetic CLI checks; run this module alone with pytest --noconftest to avoid the DB harness."""

from __future__ import annotations

import json
import wave
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from kiro_api import config
from kiro_api.ai import adapters, decisions, openai_provider, voice


@pytest.fixture(params=["smoke_ai", "eval_translation", "make_voice_fixtures"])
def command(request, monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("Scripts must not load deployment settings or use real clients in tests")

    monkeypatch.setattr(config, "deployment_settings", forbidden)
    monkeypatch.setattr(adapters, "_gemini_client", forbidden)
    monkeypatch.setattr(voice, "_gemini_client", forbidden)
    monkeypatch.setattr(decisions, "_decisions_client", forbidden)
    monkeypatch.setattr(openai_provider, "client", forbidden)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-google")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    module = import_module(request.param)
    if request.param == "eval_translation":
        monkeypatch.setattr(module, "REPORT", tmp_path / "report.json")
    if request.param == "make_voice_fixtures":
        monkeypatch.setattr(module, "FIXTURE", tmp_path / "pause.wav")
    return module


async def test_offline_even_with_live_environment(command, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AI_MODE", "live")
    assert await command.main([]) == 0
    assert await command.main(["--provider", "openai"]) == 0
    output = capsys.readouterr().out
    assert "OFFLINE | gemini" in output and "OFFLINE | openai" in output
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("args", [["--live"], ["--li", "--provider", "gemini"], ["--live", "--prov", "gemini"]])
async def test_live_requires_both_full_flags(command, args):
    with pytest.raises(SystemExit) as failure:
        await command.main(args)
    assert failure.value.code == 2


@pytest.mark.parametrize("provider", ["gemini", "openai"])
async def test_live_requires_selected_key(command, provider, monkeypatch, capsys):
    key = f"{provider.upper()}_API_KEY"
    monkeypatch.setenv(key, "")
    with pytest.raises(SystemExit) as failure:
        await command.main(["--live", "--provider", provider])
    assert failure.value.code == 2
    assert key in capsys.readouterr().err


@pytest.mark.parametrize("provider", ["gemini", "openai"])
async def test_explicit_live_route_with_stubbed_adapters(command, provider, monkeypatch):
    async def translate(translator, text, source, target, glossary=None):
        assert translator.settings.ai_provider == provider
        return adapters.TranslationResult("Synthetic text", source, target, provider=translator.name)

    async def stream(speaker, text, language):
        assert speaker.name.startswith(f"{provider}:")
        yield b"\x00\x04" * (voice.SAMPLE_RATE // 10)

    monkeypatch.setenv("AI_PROVIDER", "openai" if provider == "gemini" else "gemini")
    monkeypatch.setenv("COMPANION_TTS_PROVIDER", "auto")
    monkeypatch.setenv("INTERPRETER_TTS_PROVIDER", "auto")
    monkeypatch.setenv("DECISIONS_API_ENABLED", "true")
    monkeypatch.setenv(f"{provider.upper()}_DECISION_MODEL", "test-gate")
    monkeypatch.setattr(adapters.LiveTranslator, "translate", translate)
    monkeypatch.setattr(voice.OpenAIVoice if provider == "openai" else voice.GeminiVoice, "stream", stream)
    args = ["--live", "--provider", provider]
    if command.__name__ == "smoke_ai":
        decision = SimpleNamespace(provider=f"{provider}:test-gate", likely_intent="book", risk_level="none")
        monkeypatch.setattr(command, "screen_appointment_intent", AsyncMock(return_value=decision))
        monkeypatch.setattr(command, "triage_turn_risk", AsyncMock(return_value=decision))
        notes = SimpleNamespace(summary="Synthetic notes", generator=provider)
        monkeypatch.setattr(command.LiveInsights, "generate", AsyncMock(return_value=notes))
        assert await command.main(args) == 0
        monkeypatch.setattr(command, "triage_turn_risk", AsyncMock(return_value=None))
        assert await command.main(args) == 1
    elif command.__name__ == "eval_translation":
        assert await command.main([*args, "test-model"]) == 0
        report, = json.loads(command.REPORT.read_text())
        assert (report["provider"], report["model"], report["n"]) == (provider, "test-model", len(command.CASES))
    else:
        assert await command.main(args) == 0
        with wave.open(str(command.FIXTURE), "rb") as audio:
            assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 24000)
            assert audio.getnframes() == 2 * voice.SAMPLE_RATE
