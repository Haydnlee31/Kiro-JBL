"""Check pause assembly offline or generate a synthetic Mandarin turn-taking fixture with a stock voice."""

from __future__ import annotations

import argparse
import asyncio
import wave
from pathlib import Path

import numpy as np
from kiro_api.ai import AIUnavailable
from kiro_api.ai.voice import SAMPLE_RATE, companion_voice
from kiro_api.config import Settings

if __package__:
    from .smoke_ai import provider_parser, run_check
else:
    from smoke_ai import provider_parser, run_check

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "audio" / "zh_pause_mid_sentence.wav"
PARTS = ("我今天早上去了公园，然后", "在那里碰到了我的老朋友，我们聊了很久。")
FRAME = SAMPLE_RATE // 100


def pause_seconds(value: str) -> float:
    seconds = float(value)
    if not 0 <= seconds <= 60:
        raise argparse.ArgumentTypeError("pause must be between 0 and 60 seconds")
    return seconds


def trim(pcm: bytes) -> np.ndarray:
    if not pcm or len(pcm) % 2:
        raise AIUnavailable("Missing or malformed PCM16 audio")
    samples = np.frombuffer(pcm, dtype="<i2")
    frames = samples[: len(samples) // FRAME * FRAME].reshape(-1, FRAME).astype(np.float32)
    voiced = np.flatnonzero(np.sqrt((frames ** 2).mean(axis=1)) > 300)
    if not len(voiced):
        raise AIUnavailable("No speech detected in the synthetic clip")
    return samples[voiced[0] * FRAME: (voiced[-1] + 1) * FRAME]


async def generate(settings: Settings, args: argparse.Namespace) -> int:
    if args.live:
        voice = companion_voice(settings, "zh")
        if voice is None:
            raise AIUnavailable("Set COMPANION_TTS_PROVIDER=auto to enable the selected provider's voice")
        clips = []
        for text in PARTS:
            pcm = b"".join([chunk async for chunk in voice.stream(text, "zh")])
            clips.append(trim(pcm))
        first, second = clips
    else:
        pulse = np.pad(np.full(FRAME, 1000, dtype="<i2"), FRAME).tobytes()
        first, second = trim(pulse), trim(pulse)

    padding = np.zeros(round(SAMPLE_RATE * 0.3), dtype="<i2")
    pause = np.zeros(round(SAMPLE_RATE * args.pause), dtype="<i2")
    samples = np.concatenate([padding, first, pause, second, padding])
    if not args.live:
        if np.count_nonzero(samples) != FRAME * 2 or len(samples) != 2 * (len(padding) + FRAME) + len(pause):
            raise AIUnavailable("Invalid synthetic fixture timing")
        print(f"Validated PCM16 assembly with a {args.pause:.2f}s pause; no speech generated or file written")
        return 0

    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(FIXTURE), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(samples.astype("<i2", copy=False).tobytes())
    print(f"Wrote {FIXTURE}: {len(first) / SAMPLE_RATE:.2f}s + {args.pause:.2f}s + {len(second) / SAMPLE_RATE:.2f}s")
    return 0


async def main(argv: list[str] | None = None) -> int:
    parser = provider_parser(__doc__)
    parser.add_argument("--pause", type=pause_seconds, default=1.2, help="Pause in seconds (0–60, default 1.2)")
    return await run_check(parser, generate, argv)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
