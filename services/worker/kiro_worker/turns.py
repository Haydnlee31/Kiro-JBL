"""End-of-turn decision for Kiro Companion voice sessions (older speakers pause mid-sentence).

The VAD closes a *fragment* after a short silence so recognition can start early. Whether the patient's *turn* is
over is decided here, from how long they have been silent AND whether what they said so far sounds finished:

- base wait after the last voiced audio (default 1.5 s);
- extended wait (default 2.8 s) when the transcript so far looks unfinished: a trailing conjunction or filler
  (and/but/so/because/um/uh/then..., 然后/还有/就是/嗯/那个/因为/所以/可是/还是...), a trailing comma, or a very
  short fragment without closing punctuation;
- while recognition of a fragment is still pending the decision waits for it (the caller gives up after a timeout).

Resuming speech before the turn is confirmed cancels the pending decision and the fragments are merged into ONE
patient turn. Pure logic (no I/O, caller-supplied clock) so it can be unit-tested deterministically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Lower-case, compared against the last word (EN) or the end of the text (ZH) after stripping punctuation.
# Only words that rarely end a finished sentence (e.g. not "that", "like", "before", "while").
EN_CONTINUERS = {
    "and", "but", "so", "because", "cause", "cos", "or", "then", "um", "uh", "erm", "er", "hmm", "mm",
    "the", "a", "an", "to", "with", "of", "my", "if", "when", "also", "plus", "until", "although", "though",
    "and then", "i mean", "and um", "and uh",
}
ZH_CONTINUERS = (
    "然后", "还有", "就是", "嗯", "呃", "那个", "这个", "因为", "所以", "可是", "但是", "不过", "还是", "而且", "或者",
    "如果", "的话", "接着", "后来", "跟", "和", "我想", "我觉得", "然后呢", "还有呢", "那么",
)
_TRAILING_COMMA = re.compile(r"[,，、;；:：…\-–—]\s*$|\.\.\.\s*$")
_TERMINAL = re.compile(r"[.!?。！？]\s*$")
_CJK = re.compile(r"[㐀-鿿]")
_PUNCT_END = re.compile(r"[\s.,!?;:。，！？；：、…\"'“”‘’()（）\-–—]+$")


def incomplete_reason(text: str) -> str | None:
    """Why `text` (the patient's turn so far) looks unfinished, or None if it looks like a complete turn."""
    t = (text or "").strip()
    if not t:
        return None
    if _TRAILING_COMMA.search(t):
        return "trailing_comma"
    core = _PUNCT_END.sub("", t)
    if not core:
        return None
    if _CJK.search(core[-2:] if len(core) >= 2 else core):
        for w in sorted(ZH_CONTINUERS, key=len, reverse=True):
            if core.endswith(w):
                return f"continuer:{w}"
        han = len(_CJK.findall(core))
        if han <= 2 and not _TERMINAL.search(t):
            return "short_fragment"
        return None
    words = re.findall(r"[a-zA-Z']+", core.lower())
    if words:
        if len(words) >= 2 and " ".join(words[-2:]) in EN_CONTINUERS:
            return f"continuer:{' '.join(words[-2:])}"
        if words[-1] in EN_CONTINUERS:
            return f"continuer:{words[-1]}"
        if len(words) <= 1 and not _TERMINAL.search(t):
            return "short_fragment"
    return None


@dataclass
class TurnPolicy:
    base_silence_ms: int = 1500
    extended_silence_ms: int = 2800


@dataclass
class TurnGate:
    """Tracks one patient turn made of one or more VAD fragments.

    Clock values are seconds (monotonic). `speech_end` is when the voice actually stopped (VAD end time minus the
    VAD's own end-silence), so waits are measured from real speech end.
    """

    policy: TurnPolicy = field(default_factory=TurnPolicy)
    fragments: dict[str, str] = field(default_factory=dict)  # key -> final text ("" = recognised nothing)
    order: list[str] = field(default_factory=list)
    pending: set[str] = field(default_factory=set)            # fragments still awaiting recognition
    speaking: bool = False
    last_speech_end: float | None = None
    generation: int = 0                                      # bumps whenever the turn text or timing changes
    resumed: int = 0                                         # times the patient resumed after a pause

    # ------------------------------------------------------------ events
    def speech_start(self, key: str) -> bool:
        """Patient started (or resumed) speaking. Returns True if this resumes a turn that was pending a decision."""
        resumed = bool(self.order)
        self.speaking = True
        self.order.append(key)
        self.pending.add(key)
        self.generation += 1
        if resumed:
            self.resumed += 1
        return resumed

    def speech_end(self, at: float) -> None:
        self.speaking = False
        self.last_speech_end = at
        self.generation += 1

    def fragment_discarded(self, key: str) -> None:
        """A blip shorter than a real utterance (cough/click): forget it."""
        self.speaking = False
        self.pending.discard(key)
        if key in self.order:
            self.order.remove(key)
        self.generation += 1

    def fragment_final(self, key: str, text: str) -> None:
        if key not in self.pending and key not in self.order:
            return
        self.pending.discard(key)
        self.fragments[key] = (text or "").strip()
        self.generation += 1

    def reset(self) -> None:
        self.fragments.clear()
        self.order.clear()
        self.pending.clear()
        self.speaking = False
        self.last_speech_end = None
        self.generation += 1
        self.resumed = 0

    # ------------------------------------------------------------ queries
    @property
    def active(self) -> bool:
        return bool(self.order)

    def text(self) -> str:
        parts = [self.fragments.get(k, "") for k in self.order]
        parts = [p for p in parts if p]
        if not parts:
            return ""
        out = parts[0]
        for p in parts[1:]:
            # Join without a space between CJK fragments; strip a sentence-final mark the recogniser put at the pause.
            if _CJK.search(p[:1]) or p[:1].islower():
                out = re.sub(r"[。.]\s*$", "", out)
            sep = "" if _CJK.search(out[-1:]) and _CJK.search(p[:1]) else ("，" if _CJK.search(out[-1:]) else " ")
            out = out + sep + p
        return out

    def wait_s(self) -> float:
        """Silence required after the last speech end before the turn counts as finished."""
        if self.pending:
            return self.policy.extended_silence_ms / 1000
        return (self.policy.extended_silence_ms if incomplete_reason(self.text()) else self.policy.base_silence_ms) / 1000

    def deadline(self) -> float | None:
        if self.speaking or self.last_speech_end is None or not self.order:
            return None
        return self.last_speech_end + self.wait_s()

    def has_text(self) -> bool:
        return bool(self.text())

    def ready(self, now: float) -> bool:
        """True when the turn is over: silent long enough, nothing pending (or waited the maximum)."""
        if self.speaking or self.last_speech_end is None or not self.order:
            return False
        if self.pending:
            return False  # never confirm without the words (see stale_pending for a late recogniser)
        return now - self.last_speech_end >= self.wait_s()

    def stale_pending(self, now: float, timeout_s: float = 6.0) -> bool:
        """Recognition result is very late: caller should give up on the pending fragments."""
        return bool(self.pending) and self.last_speech_end is not None and not self.speaking and \
            now - self.last_speech_end > timeout_s
