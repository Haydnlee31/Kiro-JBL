"""Speakerphone echo detection for two-track captions.

On speakerphone, the nurse's voice can leak into the patient's microphone (and vice versa). Each person has their
own track, so the leak shows up as a duplicate caption attributed to the wrong person.

An utterance is treated as echo only when ALL of these hold:
- it overlaps in time with the other speaker's utterance (starts within `max_start_gap_s` of it); a person
  repeating someone ("Thursday 3 pm?") starts AFTER the other finished, so read-backs by voice are kept;
- its text closely matches the other utterance (character similarity >= `min_similarity`);
- it is quieter (lower mean RMS) than the matching utterance. The quieter copy is the leak.
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher


def normalize(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


@dataclass
class Utterance:
    key: str
    role: str
    text: str
    start: float  # monotonic seconds
    rms: float
    segment_id: object = None


@dataclass
class EchoDetector:
    max_start_gap_s: float = 1.5
    min_similarity: float = 0.6
    min_chars: int = 4
    window_s: float = 20.0
    recent: deque = field(default_factory=lambda: deque(maxlen=40))

    def check(self, u: Utterance, now: float | None = None) -> Utterance | None:
        """Register `u`. Return the utterance (u or an earlier one) that should be suppressed as echo, if any."""
        now = time.monotonic() if now is None else now
        while self.recent and now - self.recent[0].start > self.window_s:
            self.recent.popleft()
        victim = None
        if len(normalize(u.text)) >= self.min_chars:
            for other in reversed(self.recent):
                if other.role == u.role or abs(other.start - u.start) > self.max_start_gap_s:
                    continue
                if similarity(other.text, u.text) >= self.min_similarity:
                    victim = u if u.rms <= other.rms else other
                    break
        self.recent.append(u)
        if victim is not None and victim is not u:
            self.recent.remove(victim)
        if victim is u:
            self.recent.pop()
        return victim
