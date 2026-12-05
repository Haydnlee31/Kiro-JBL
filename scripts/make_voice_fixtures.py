"""Generate SYNTHETIC voice fixtures for turn-taking tests (OpenAI gpt-4o-mini-tts; costs a fraction of a cent).

fixtures/audio/zh_pause_mid_sentence.wav: one Mandarin sentence spoken as two TTS clips joined by a mid-sentence pause
(default 1.2 s of digital silence after trimming each clip's own leading/trailing silence), the way an older speaker
pauses after "然后". Synthetic; not a recording of a real person.

Run: uv run python scripts/make_voice_fixtures.py [--pause 1.2]
"""

from __future__ import annotations

import argparse
import asyncio
import wave
from pathlib import Path

import numpy as np

from kiro_api.ai.adapters import _client
from kiro_api.config import get_settings

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures" / "audio"
SR = 24000
PART1 = "我今天早上去了公园，然后"
PART2 = "在那里碰到了我的老朋友，我们聊了很久。"


async def tts(text: str) -> np.ndarray:
    s = get_settings()
    async with _client(s).audio.speech.with_streaming_response.create(
            model=s.openai_tts_model, voice="coral", input=text, response_format="pcm",
            instructions="An older woman speaking slowly and naturally in Mandarin, as if thinking while she talks.") as r:
        data = b"".join([c async for c in r.iter_bytes(4800)])
    return np.frombuffer(data, dtype=np.int16)


def trim(a: np.ndarray, thr: float = 300.0) -> np.ndarray:
    n = SR // 100
    fr = a[: len(a) // n * n].reshape(-1, n).astype(np.float32)
    voiced = np.where(np.sqrt((fr ** 2).mean(1)) > thr)[0]
    return a[voiced[0] * n: (voiced[-1] + 1) * n] if len(voiced) else a


async def main(pause: float) -> None:
    a, b = trim(await tts(PART1)), trim(await tts(PART2))
    lead, tail = np.zeros(int(SR * 0.3), np.int16), np.zeros(int(SR * 0.3), np.int16)
    out = np.concatenate([lead, a, np.zeros(int(SR * pause), np.int16), b, tail])
    path = FIX / "zh_pause_mid_sentence.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out.tobytes())
    print(f"wrote {path.name}: part1 {len(a) / SR:.2f}s + pause {pause:.2f}s + part2 {len(b) / SR:.2f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pause", type=float, default=1.2)
    asyncio.run(main(ap.parse_args().pause))
