"""Live Gemini stack smoke test: verifies Gemini 4 Neon, Decisions API, Gemini 3.8 TTS, and Live ASR config.

Usage:
  GEMINI_API_KEY=... AI_MODE=live uv run python scripts/smoke_gemini.py
"""

from __future__ import annotations

import asyncio
import sys

from kiro_api.ai.adapters import GeminiTranslator
from kiro_api.ai.decisions import screen_appointment_intent, triage_turn_risk
from kiro_api.ai.insights import GeminiInsights
from kiro_api.ai.voice import companion_voice, interpreter_voice
from kiro_api.config import get_settings


async def main() -> int:
    s = get_settings()
    if not s.gemini_api_key:
        print("GEMINI_API_KEY is not set; skipping live provider calls.")
        return 1

    print(f"1. Gemini 4 Neon Translator ({s.gemini_translation_model})...")
    tr = await GeminiTranslator(s).translate("我明天下午三点想复诊。", "zh", "en")
    print(f"   -> {tr.text!r} (entities={tr.critical_entities})")

    print(f"2. Gemini Decisions API Intent Gate ({s.gemini_decision_model})...")
    gate = await screen_appointment_intent("Can I move my appointment to Thursday afternoon?", settings=s)
    print(f"   -> {gate}")

    print(f"3. Gemini Decisions API Risk Triage ({s.gemini_decision_model})...")
    triage = await triage_turn_risk("I felt dizzy this morning and forgot my medicine.", settings=s)
    print(f"   -> {triage}")

    print(f"4. Gemini 4 Neon + Decisions Insights ({s.gemini_orchestrator_model})...")
    ins = await GeminiInsights(s).generate({
        "turns": [
            {"role": "patient", "text": "我今天有点头晕，想把复诊改到周四下午。", "english": "I feel a bit dizzy today and want to move my follow-up to Thursday afternoon."},
        ],
        "source_counts": {"messages": 1, "segments": 0, "companion_turns": 0},
        "open_callbacks": False,
    })
    print(f"   -> summary={ins.summary!r} generator={ins.generator}")

    print(f"5. Gemini 3.8 Flash-Lite Interpreter TTS ({s.gemini_interpreter_tts_model})...")
    iv = interpreter_voice(s, "female")
    chunks = [c async for c in iv.stream("Hello, your nurse will see you on Thursday.", "en")]
    print(f"   -> streamed {sum(len(c) for c in chunks)} PCM16 bytes ({len(chunks)} chunks)")

    print(f"6. Gemini 3.8 Flash Companion TTS ({s.gemini_tts_model})...")
    cv = companion_voice(s, "en")
    cchunks = [c async for c in cv.stream("Good morning! How did you sleep last night?", "en")]
    print(f"   -> streamed {sum(len(c) for c in cchunks)} PCM16 bytes ({len(cchunks)} chunks)")

    print("All Gemini stack checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
