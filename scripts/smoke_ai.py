"""Check AI routing with synthetic inputs. Only --live --provider NAME permits external requests."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from typing import get_args

from kiro_api.ai import AIUnavailable
from kiro_api.ai.adapters import text_ai, translate_checked
from kiro_api.ai.decisions import screen_appointment_intent, triage_turn_risk
from kiro_api.ai.insights import LiveInsights, MockInsights
from kiro_api.ai.openai_provider import close_clients
from kiro_api.ai.voice import companion_voice, interpreter_voice
from kiro_api.config import AIJob, AIProvider, Settings, use_settings


def provider_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    parser.add_argument("--provider", choices=get_args(AIProvider), help="Required for live requests")
    parser.add_argument("--live", action="store_true", help="Send synthetic examples to the selected provider")
    return parser


async def run_check(
    parser: argparse.ArgumentParser,
    check: Callable[[Settings, argparse.Namespace], Awaitable[int]],
    argv: list[str] | None,
) -> int:
    """Shared opt-in boundary for the smoke, translation and voice fixture commands."""
    args = parser.parse_args(argv)
    if args.live and not args.provider:
        parser.error("--live requires an explicit --provider")
    try:
        settings = Settings(
            _env_file=None,
            ai_mode="live" if args.live else "mock",
            call_media_provider="webrtc",
            **({"ai_provider": args.provider} if args.provider else {}),
        )
    except (RuntimeError, ValueError) as error:
        parser.error(str(error))
    if args.live and not settings.live_ai_configured:
        parser.error(f"Set {settings.ai_provider.upper()}_API_KEY in the process environment for live checks")
    print(f"{'LIVE' if args.live else 'OFFLINE'} | {settings.ai_provider} | synthetic inputs only")
    with use_settings(settings):
        try:
            return await check(settings, args)
        except AIUnavailable as error:
            print(f"Check failed: {error}", file=sys.stderr)
            return 1
        finally:
            if args.live and settings.ai_provider == "openai":
                await close_clients()


async def smoke(settings: Settings, args: argparse.Namespace) -> int:
    for job in get_args(AIJob):
        if not settings.ai_model(job).strip():
            raise AIUnavailable(f"Missing {job} model")
        print(f"  {job}: {settings.ai_model(job)}")
    print("Transcription: configuration only, no ASR connection")

    adapters = text_ai(settings)
    text = "我想把复诊改到星期四下午三点。"
    translation = await translate_checked(text, "zh", "en", ai=adapters)
    expected = settings.model_label("translation") if args.live else "mock-translator"
    if translation.provider != expected or not translation.text.strip():
        raise AIUnavailable("Unexpected or empty translation")
    print(f"Translation: {translation.provider}, review flags: {translation.checks}")

    if args.live and settings.decisions_api_enabled:
        gate = await screen_appointment_intent("Can I move my appointment to Thursday?", settings=settings)
        triage = await triage_turn_risk("I felt dizzy this morning.", settings=settings)
        if not gate or not triage or {gate.provider, triage.provider} != {settings.model_label("decision")}:
            raise AIUnavailable("Expected both appointment and risk decisions from the selected provider")
        print(f"Decisions: {gate.likely_intent}, {triage.risk_level}")
    else:
        print("Decisions: skipped (mock or disabled)")

    insights = LiveInsights(settings) if args.live else MockInsights()
    result = await insights.generate({
        "turns": [{"role": "patient", "text": text, "english": "Please move my visit to Thursday at 3 pm."}],
        "source_counts": {"messages": 1, "segments": 0, "companion_turns": 0},
        "open_callbacks": False,
    })
    if not result.summary.strip():
        raise AIUnavailable("Empty insights summary")
    print(f"Insights: {result.generator}")

    for role, voice, script in (
        ("Interpreter", interpreter_voice(settings, "female"), "Your visit is on Thursday."),
        ("Companion", companion_voice(settings, "en"), "Good morning!"),
    ):
        if voice is None:
            print(f"{role} speech: skipped (mock or disabled)")
            continue
        pcm = b"".join([chunk async for chunk in voice.stream(script, "en")])
        if not any(pcm) or len(pcm) % 2:
            raise AIUnavailable(f"Empty, silent or malformed {role} audio")
        print(f"{role} speech: {voice.name}, {len(pcm)} PCM16 bytes")
    return 0


async def main(argv: list[str] | None = None) -> int:
    return await run_check(provider_parser(__doc__), smoke, argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
