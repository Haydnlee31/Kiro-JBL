"""Worker units: VAD segmentation, Gemini Live ASR resampling, and background task draining."""

from __future__ import annotations

import asyncio

import numpy as np
from kiro_worker.asr import MockASR, _resample_24k_to_16k
from kiro_worker.vad import EnergyVAD

SR = 24000


async def test_finished_background_tasks_release_the_event_loop(monkeypatch):
    from kiro_api import tasks

    future = asyncio.get_running_loop().create_future()
    future.set_result(None)
    pending = {future}
    future.add_done_callback(pending.discard)
    gather = asyncio.gather
    passes = 0

    def bounded_gather(*args, **kwargs):
        nonlocal passes
        passes += 1
        assert passes <= 2, "Bookkeeping callbacks need a turn before checking this queue again"
        return gather(*args, **kwargs)

    monkeypatch.setattr(asyncio, "gather", bounded_gather)
    monkeypatch.setattr(tasks, "_pending", pending)
    await tasks.drain()
    assert not pending


def frames(signal: np.ndarray, ms: int = 10):
    n = SR * ms // 1000
    for i in range(0, len(signal) - n + 1, n):
        yield signal[i:i + n].astype(np.int16).tobytes()


def tone(sec: float, amp: int = 4000) -> np.ndarray:
    t = np.arange(int(SR * sec)) / SR
    return (np.sin(2 * np.pi * 220 * t) * amp).astype(np.int16)


def silence(sec: float) -> np.ndarray:
    return (np.random.default_rng(0).normal(0, 30, int(SR * sec))).astype(np.int16)


def run_vad(sig: np.ndarray) -> list[str]:
    vad = EnergyVAD()
    kinds = []
    for f in frames(sig):
        for ev in vad.process(f):
            if ev.kind != "audio":
                kinds.append(ev.kind)
    return kinds


def test_vad_two_utterances_and_discards_blips():
    sig = np.concatenate([silence(0.5), tone(1.2), silence(1.0), tone(0.8), silence(1.0)])
    assert run_vad(sig) == ["start", "end", "start", "end"]
    blip = np.concatenate([silence(0.5), tone(0.12), silence(1.0)])
    assert run_vad(blip) == ["start", "discard"]
    assert run_vad(silence(2.0)) == []


def test_vad_short_pause_does_not_split():
    sig = np.concatenate([silence(0.4), tone(0.8), silence(0.4), tone(0.8), silence(1.0)])
    assert run_vad(sig) == ["start", "end"]


def test_vad_forces_commit_on_very_long_turns():
    assert run_vad(np.concatenate([silence(0.3), tone(16.5), silence(1.0)])).count("end") == 2


def test_resample_24k_to_16k_ratio():
    # 2400 samples at 24 kHz (100 ms) -> 1600 samples at 16 kHz (3200 bytes)
    pcm24 = tone(0.1).tobytes()
    pcm16 = _resample_24k_to_16k(pcm24)
    assert len(pcm16) == 1600 * 2


async def test_mock_asr_emits_language_labelled_final():
    finals = []

    async def on_partial(k, t):
        pass

    async def on_final(k, t, item):
        finals.append((k, t, item))

    async def on_fail(k, r):
        finals.append((k, "FAIL:" + r, None))

    asr = MockASR("zh", on_partial, on_final, on_fail, "patient")
    await asr.start()
    await asr.begin("utt1")
    await asr.append(tone(0.5).tobytes())
    await asr.commit()
    await asr.close()
    assert len(finals) == 1
    assert finals[0][0] == "utt1"
    assert "模拟字幕" in finals[0][1]
