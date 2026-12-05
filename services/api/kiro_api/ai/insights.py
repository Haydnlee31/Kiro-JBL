"""Kiro insights: staff-only rolling working notes for a conversation.

Internal notes for the care team; never sent to the patient and never presented as clinical assessment.
- Live mode uses Gemini 4 Neon (`gemini-4-neon`) strict JSON for rolling summaries, key points, follow-ups, and
  concerns, paired with Gemini Decisions API (`gemini-decision-1`) calibrated risk/urgency triage on the latest
  patient utterance.
- Mock mode (and provider outage fallback) uses deterministic extraction.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from ..config import Settings, get_settings
from .adapters import AIUnavailable, _structured
from .decisions import triage_turn_risk
from .intents import prefilter

log = logging.getLogger("kiro.ai.insights")

MAX_KEY_POINTS, MAX_FOLLOW_UPS, MAX_CONCERNS = 5, 4, 3


@dataclass
class InsightsResult:
    summary: str
    key_points: list[str] = field(default_factory=list)
    follow_ups: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    generator: str = ""


def _en(t: dict) -> str:
    return (t.get("english") or t.get("text") or "").strip()


def _short(s: str, n: int = 110) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


_CONCERN = re.compile(
    r"\b(pain|hurt\w*|dizz\w*|fell|fall|faint\w*|breath\w*|chest|bleed\w*|vomit\w*|fever|worse|"
    r"lonely|sad|can't sleep|cannot sleep|forgot\w* (my )?(medicine|medication|pill))",
    re.IGNORECASE,
)
_ZH_CONCERN = (
    "痛", "疼", "头晕", "頭暈", "摔", "跌倒", "晕倒", "呼吸", "胸口", "出血", "呕吐", "發燒", "发烧", "睡不着",
    "睡不著", "孤单", "孤單", "难过", "難過", "忘了吃药", "忘記吃藥",
)
_MED = re.compile(r"\b(medicine|medication|tablet|pill|dose)\b", re.IGNORECASE)


class MockInsights:
    name = "rules"

    async def generate(self, ctx: dict) -> InsightsResult:
        turns = ctx.get("turns", [])
        humans = [t for t in turns if t["role"] in ("patient", "nurse", "doctor")]
        patient = [t for t in humans if t["role"] == "patient"]
        counts = ctx.get("source_counts", {})
        bits = []
        if counts.get("messages"):
            bits.append(f"{counts['messages']} chat message(s)")
        if counts.get("segments"):
            bits.append(f"{counts['segments']} call caption(s)")
        if counts.get("companion_turns"):
            bits.append(f"{counts['companion_turns']} companion turn(s)")
        summary = f"Conversation so far: {', '.join(bits) or 'no human turns yet'}."
        if patient:
            summary += f" Latest from the patient: \"{_short(_en(patient[-1]), 140)}\""
        key_points = [f"{t['role'].capitalize()}: {_short(_en(t))}" for t in humans[-MAX_KEY_POINTS:]]
        follow: list[str] = []
        if any(prefilter(t.get("text"), t.get("english")) for t in humans):
            follow.append("Check the appointment request and Kiro's suggested slot.")
        if any(_MED.search(_en(t)) or "药" in (t.get("text") or "") for t in patient):
            follow.append("Answer the patient's medication question (clinician-approved wording only).")
        if ctx.get("open_callbacks"):
            follow.append("Return the patient's callback request.")
        concerns = [
            f"Patient mentioned: \"{_short(_en(t), 90)}\""
            for t in patient
            if _CONCERN.search(_en(t)) or any(k in (t.get("text") or "") for k in _ZH_CONCERN)
        ]
        return InsightsResult(summary, key_points, follow[:MAX_FOLLOW_UPS], concerns[-MAX_CONCERNS:], self.name)


INSIGHTS_PROMPT = """You keep short internal working notes for a clinic nurse about one patient conversation (chat,
captioned nurse calls and the patient's chats with Kiro, an AI companion). The notes are staff-only and are never
sent to the patient. Write in English. Patient turns may be Mandarin or Malay; use the English rendering when given.
- summary: 2–3 plain sentences of what has happened and what is outstanding.
- key_points: up to 5 short factual points (what was said or agreed, with who said it).
- follow_ups: up to 4 concrete things staff may want to do next (e.g. "Send the Thursday 2 pm appointment offer").
- concerns: up to 3 symptoms, risks or worries the PATIENT expressed, briefly and with their words where possible.
Rules: only use information in the input; never invent facts, numbers, doses or dates; no diagnosis and no medical
advice; do not claim anything was booked or sent unless the input says so; empty lists are fine."""

INSIGHTS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "key_points", "follow_ups", "concerns"],
    "properties": {
        "summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "follow_ups": {"type": "array", "items": {"type": "string"}},
        "concerns": {"type": "array", "items": {"type": "string"}},
    },
}


class GeminiInsights:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = f"gemini:{settings.gemini_orchestrator_model}"

    async def generate(self, ctx: dict) -> InsightsResult:
        # Run calibrated Decisions API triage on the latest patient turn (0 output tokens) to highlight urgent concerns.
        turns = ctx.get("turns", [])
        patient_turns = [t for t in turns if t.get("role") == "patient"]
        enriched_ctx = dict(ctx)
        triage = None
        if patient_turns and self.settings.decisions_api_enabled:
            latest = patient_turns[-1]
            triage = await triage_turn_risk(latest.get("text") or "", latest.get("english"), self.settings)
            if triage and triage.needs_attention:
                enriched_ctx["triage_signal"] = {
                    "risk_level": triage.risk_level,
                    "urgency_score": round(triage.urgency_score, 2),
                    "confidence": round(triage.confidence, 2),
                }

        data = await _structured(
            self.settings,
            self.settings.gemini_orchestrator_model,
            INSIGHTS_PROMPT,
            enriched_ctx,
            INSIGHTS_SCHEMA,
            "staff_insights",
            thinking_level=self.settings.gemini_orchestrator_thinking_level,
        )
        clean = lambda xs, n: [_short(str(x), 220) for x in xs if str(x).strip()][:n]
        concerns = clean(data["concerns"], MAX_CONCERNS)
        if triage and triage.risk_level == "urgent" and patient_turns and not concerns:
            concerns = [f"[Urgent triage] Patient said: \"{_short(_en(patient_turns[-1]), 90)}\""]
        gen = f"{self.name}+{self.settings.gemini_decision_model}" if triage else self.name
        return InsightsResult(
            _short(data["summary"], 600),
            clean(data["key_points"], MAX_KEY_POINTS),
            clean(data["follow_ups"], MAX_FOLLOW_UPS),
            concerns,
            gen,
        )


async def generate_insights(ctx: dict, settings: Settings | None = None) -> InsightsResult:
    s = settings or get_settings()
    if s.live_ai_configured:
        try:
            return await GeminiInsights(s).generate(ctx)
        except (AIUnavailable, TimeoutError, KeyError, TypeError) as e:
            log.warning("insights model unavailable (%s); using deterministic notes", type(e).__name__)
    return await MockInsights().generate(ctx)
