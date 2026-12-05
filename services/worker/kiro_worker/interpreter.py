"""Interpreter queue and playback echo suppression primitives (pure logic, transport-agnostic)."""

from __future__ import annotations

import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from .echo import similarity

IDENTITY_PREFIX = "kiro-voice:"


def voice_identity(call_id: uuid.UUID | str) -> str:
    return f"{IDENTITY_PREFIX}{call_id}"


def track_name(listener_user_id: str) -> str:
    return f"{IDENTITY_PREFIX}{listener_user_id}"


def listener_identity(listener_user_id: str) -> str:
    return f"user:{listener_user_id}"


def recipients(speaker_user_id: str, active_listeners: list[str]) -> list[str]:
    """Who hears a relayed segment: active listeners other than the speaker. Never the speaker themself."""
    return [u for u in active_listeners if u != str(speaker_user_id)]


def permissions_plan(track_sids: dict[str, str]) -> list[tuple[str, list[str]]]:
    """(participant identity, [allowed track sids]) for each listener: exactly their own track."""
    return [(listener_identity(lid), [sid]) for lid, sid in sorted(track_sids.items())]


@dataclass
class InterpItem:
    segment_id: uuid.UUID
    speaker_user_id: str
    listener_user_id: str
    language: str
    text: str
    speech_end: float
    vad_end: float | None = None
    enqueued: float = field(default_factory=time.monotonic)


@dataclass
class ListenerQueue:
    """Sequential queue for one listener. Pure logic (caller-supplied clock)."""

    max_lag_s: float = 20.0
    items: deque = field(default_factory=deque)

    def push(self, item: InterpItem) -> None:
        for i, old in enumerate(self.items):
            if old.segment_id == item.segment_id:
                self.items[i] = item
                return
        self.items.append(item)

    def pop_fresh(self, now: float) -> tuple[InterpItem | None, list[InterpItem]]:
        dropped = []
        while self.items:
            it = self.items.popleft()
            if now - it.speech_end > self.max_lag_s:
                dropped.append(it)
                continue
            return it, dropped
        return None, dropped

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class PlaybackEchoFilter:
    """Remembers what Kiro played into each listener's ear, to recognise it if it leaks into their microphone."""

    window_s: float = 12.0
    threshold: float = 0.55
    _played: dict[str, deque[tuple[float, float, str]]] = field(default_factory=dict)

    def record(self, listener_user_id: str, start: float, end: float, text: str) -> None:
        q = self._played.setdefault(listener_user_id, deque(maxlen=20))
        q.append((start, end, text))

    def is_echo(self, listener_user_id: str, speech_start: float, speech_end: float, text: str) -> bool:
        q = self._played.get(listener_user_id)
        if not q or not text.strip():
            return False
        for p_start, p_end, p_text in list(q):
            if speech_end < p_start - 0.5 or speech_start > p_end + self.window_s:
                continue
            if similarity(text, p_text) >= self.threshold:
                return True
        return False
