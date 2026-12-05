"""Small energy-based voice activity detector with an adaptive noise floor.

The worker supplies turn boundaries itself (gpt-live-transcribe does not support provider VAD).
Frames are PCM16 mono. Times are in milliseconds of audio, not wall-clock.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np


@dataclass
class VADConfig:
    sample_rate: int = 24000
    min_threshold: float = 350.0        # absolute RMS floor (int16 units)
    noise_multiplier: float = 3.0
    start_ms: int = 90                  # sustained energy needed to open speech
    end_silence_ms: int = 800           # silence that closes an utterance
    preroll_ms: int = 300               # audio kept from before onset
    max_utterance_ms: int = 15000       # force a commit for very long turns
    min_utterance_ms: int = 280         # shorter blips (coughs, clicks) are discarded
    pause_ms: int = 0                   # >0: emit "pause" after this much silence (before end), "resume" if speech returns


@dataclass
class VADEvent:
    kind: str  # "start" | "audio" | "pause" | "resume" | "end" | "discard"
    pcm: bytes = b""
    duration_ms: float = 0.0


@dataclass
class EnergyVAD:
    cfg: VADConfig = field(default_factory=VADConfig)
    noise_floor: float = 200.0
    in_speech: bool = False
    _above_ms: float = 0.0
    _silence_ms: float = 0.0
    _utt_ms: float = 0.0
    _voiced_ms: float = 0.0
    _preroll: deque = field(default_factory=deque)
    _preroll_ms: float = 0.0
    _pending: list = field(default_factory=list)  # frames between first energy and confirmed start
    _paused: bool = False  # a "pause" was emitted for the current silence run

    @staticmethod
    def rms(pcm: bytes) -> float:
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(a * a))) if a.size else 0.0

    def threshold(self) -> float:
        return max(self.cfg.min_threshold, self.noise_floor * self.cfg.noise_multiplier)

    def process(self, pcm: bytes) -> list[VADEvent]:
        ms = len(pcm) / 2 / self.cfg.sample_rate * 1000
        level = self.rms(pcm)
        voiced = level > self.threshold()
        out: list[VADEvent] = []
        if not self.in_speech:
            if not voiced:
                # Track background noise slowly (only while not speaking).
                self.noise_floor = 0.95 * self.noise_floor + 0.05 * level
                self._above_ms = 0
                self._pending.clear()
            else:
                self._above_ms += ms
                self._pending.append(pcm)
            self._preroll.append(pcm)
            self._preroll_ms += ms
            while self._preroll_ms > self.cfg.preroll_ms and self._preroll:
                old = self._preroll.popleft()
                self._preroll_ms -= len(old) / 2 / self.cfg.sample_rate * 1000
            if self._above_ms >= self.cfg.start_ms:
                self.in_speech = True
                self._utt_ms = self._preroll_ms
                self._voiced_ms = self._above_ms
                self._silence_ms = 0
                out.append(VADEvent("start"))
                out.append(VADEvent("audio", b"".join(self._preroll)))
                self._preroll.clear()
                self._preroll_ms = 0
                self._pending.clear()
            return out
        # in speech
        out.append(VADEvent("audio", pcm))
        self._utt_ms += ms
        if voiced:
            self._silence_ms = 0
            self._voiced_ms += ms
            if self._paused:
                self._paused = False
                out.append(VADEvent("resume"))
        else:
            self._silence_ms += ms
            if (self.cfg.pause_ms and not self._paused and self.cfg.pause_ms <= self._silence_ms < self.cfg.end_silence_ms
                    and self._voiced_ms >= self.cfg.min_utterance_ms and self._utt_ms < self.cfg.max_utterance_ms):
                self._paused = True
                out.append(VADEvent("pause"))
        if self._silence_ms >= self.cfg.end_silence_ms or self._utt_ms >= self.cfg.max_utterance_ms:
            kind = "end" if self._voiced_ms >= self.cfg.min_utterance_ms else "discard"
            out.append(VADEvent(kind, duration_ms=self._utt_ms))
            self.in_speech = False
            self._above_ms = 0
            self._silence_ms = 0
            self._paused = False
        return out
