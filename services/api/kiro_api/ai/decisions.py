"""Gemini Decisions API (gemini-decision-1, v1beta) for zero-output-token triage & intent gating.

Used for closed-ended classification and rubric scoring:
1. Appointment-intent gating (`screen_appointment_intent`): fast EN/ZH/MS classification of whether a turn
   requests booking, rescheduling, or cancelling an appointment before invoking Gemini 4 Neon for slot extraction.
2. Call & companion risk triage (`triage_turn_risk`): calibrated clinical attention & urgency scoring (0..3)
   on patient utterances to prioritize staff insights and alerts with zero generative token latency.

Always fails open/gracefully to deterministic rules in mock mode or on provider error.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from ..config import Settings, get_settings

log = logging.getLogger("kiro.ai.decisions")

_v1beta_clients: dict[str, object] = {}


def _decisions_client(settings: Settings):
    from google import genai

    key = settings.gemini_api_key
    c = _v1beta_clients.get(key)
    if c is None:
        c = _v1beta_clients[key] = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    return c


@dataclass
class IntentGateDecision:
    has_intent: bool
    likely_intent: str  # none | book | reschedule | cancel
    confidence: float
    provider: str


@dataclass
class RiskTriageDecision:
    needs_attention: bool
    risk_level: str  # none | review | urgent
    urgency_score: float  # 0.0 .. 3.0
    confidence: float
    provider: str


async def screen_appointment_intent(text: str, english: str | None = None,
                                    settings: Settings | None = None) -> IntentGateDecision | None:
    """Fast Decisions API gate for appointment scheduling intent. Returns None if disabled/mock/unavailable."""
    s = settings or get_settings()
    if not (s.live_ai_configured and s.decisions_api_enabled):
        return None
    sample = f"Original: {text or ''}\nEnglish: {english or text or ''}".strip()
    if not sample:
        return IntentGateDecision(False, "none", 1.0, f"gemini:{s.gemini_decision_model}")

    def _call():
        client = _decisions_client(s)
        return client.decisions.create(
            model=s.gemini_decision_model,
            input=sample,
            questions={
                "has_intent": {
                    "type": "noul",
                    "instructions": "Is the speaker asking to book, reschedule, move, or cancel a clinic appointment?",
                    "criteria": {
                        "true_description": "A request to create, change, move, postpone, or cancel an appointment.",
                        "false_description": "Small talk, thanks, medication questions, or merely asking when an existing appointment is.",
                    },
                },
                "intent_kind": {
                    "type": "choice",
                    "instructions": "Which appointment action is requested?",
                    "criteria": {
                        "book": "Request to book a new appointment or follow-up visit.",
                        "reschedule": "Request to move, change, postpone, or bring forward an existing appointment.",
                        "cancel": "Request to cancel an existing appointment.",
                        "none": "No actionable appointment booking, rescheduling, or cancellation request.",
                    },
                },
            },
        )

    try:
        res = await asyncio.wait_for(asyncio.to_thread(_call), min(s.ai_timeout_s, 10.0))
        a_has = res.answers["has_intent"]
        a_kind = res.answers["intent_kind"]
        has_intent = float(getattr(a_has, "noul", 0.0)) >= 0.45
        kind = str(getattr(a_kind, "choice", "none"))
        if kind not in ("none", "book", "reschedule", "cancel"):
            kind = "none"
        conf = float(getattr(a_kind, "confidence", getattr(a_has, "confidence", 0.0)))
        return IntentGateDecision(has_intent=has_intent or kind != "none", likely_intent=kind, confidence=conf,
                                  provider=f"gemini:{s.gemini_decision_model}")
    except Exception as e:
        log.warning("decisions API intent screen failed (%s); falling back", type(e).__name__)
        return None


async def triage_turn_risk(text: str, english: str | None = None,
                           settings: Settings | None = None) -> RiskTriageDecision | None:
    """Fast Decisions API rubric scoring for clinical/wellbeing concern triage. Returns None if disabled/unavailable."""
    s = settings or get_settings()
    if not (s.live_ai_configured and s.decisions_api_enabled):
        return None
    sample = f"Patient said: {text or ''}\nEnglish: {english or text or ''}".strip()
    if not sample:
        return None

    def _call():
        client = _decisions_client(s)
        return client.decisions.create(
            model=s.gemini_decision_model,
            input=sample,
            questions={
                "needs_attention": {
                    "type": "noul",
                    "instructions": "Does this patient message contain a symptom, missed medication, fall, emotional distress, or safety concern a clinic nurse should review?",
                    "criteria": {
                        "true_description": "Mentions pain, dizziness, chest discomfort, breathing trouble, falls, missed/wrong medicine, poor sleep/appetite, sadness, or loneliness.",
                        "false_description": "Routine greeting, normal daily update, or purely administrative scheduling.",
                    },
                },
                "risk_level": {
                    "type": "choice",
                    "instructions": "What level of clinic attention does this patient utterance require?",
                    "criteria": {
                        "none": "No clinical or wellbeing concern expressed.",
                        "review": "Non-urgent symptom, missed medicine, poor sleep/appetite, sadness, or worry for nurse review.",
                        "urgent": "Emergency or safety risk: chest pain, breathing trouble, fall/injury, overdose/wrong medicine, self-harm, or danger.",
                    },
                },
                "urgency_score": {
                    "type": "score",
                    "instructions": "Rate the clinical follow-up urgency for the nurse.",
                    "criteria": [
                        "Routine: no symptom or concern.",
                        "Low: mild discomfort, loneliness, or minor question for next routine check.",
                        "Moderate: worsening symptom, missed medication, or persistent poor sleep/appetite needing nurse review.",
                        "Urgent: acute red-flag symptom, fall, medication error, or safety emergency.",
                    ],
                },
            },
        )

    try:
        res = await asyncio.wait_for(asyncio.to_thread(_call), min(s.ai_timeout_s, 10.0))
        a_att = res.answers["needs_attention"]
        a_lvl = res.answers["risk_level"]
        a_scr = res.answers["urgency_score"]
        needs = float(getattr(a_att, "noul", 0.0)) >= 0.5
        lvl = str(getattr(a_lvl, "choice", "none"))
        if lvl not in ("none", "review", "urgent"):
            lvl = "none"
        score = float(getattr(a_scr, "score", 0.0))
        conf = float(getattr(a_lvl, "confidence", 0.0))
        return RiskTriageDecision(needs_attention=needs or lvl != "none", risk_level=lvl, urgency_score=score,
                                  confidence=conf, provider=f"gemini:{s.gemini_decision_model}")
    except Exception as e:
        log.warning("decisions API risk triage failed (%s); skipping", type(e).__name__)
        return None
