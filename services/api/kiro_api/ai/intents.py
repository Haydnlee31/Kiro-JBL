"""Appointment-intent detection for proactive suggestions.

Hybrid stages:
1. `prefilter(text)`: cheap deterministic EN + Chinese + Malay keyword screen.
2. Gemini Decisions API (`screen_appointment_intent`, `gemini-decision-1`, 0 output tokens) in live mode to confirm
   scheduling intent across nuanced phrasing before calling Gemini 4 Neon.
3. Structured slot & quote extraction over the recent window: `MockIntentExtractor` (regex, deterministic, used in
   mock mode and fallback) or `GeminiIntentExtractor` (`gemini-4-neon`, strict JSON).

The output is a *proposal for staff*. Application code validates every field and nothing reaches the patient without a
staff tap.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..config import Settings, get_settings
from .adapters import AIUnavailable, _structured
from .decisions import screen_appointment_intent

log = logging.getLogger("kiro.ai.intents")

# ---------------------------------------------------------------- prefilter

_EN_TRIGGER = re.compile(
    r"\b(appointments?|appt|book(ing)?|reschedul\w*|postpone|cancel\w*|follow[- ]?up|review|"
    r"see (the|a|my) doctor|see doctor|clinic visit|another (day|time|slot)|different (day|time|slot)|"
    r"temujanji|janji temu|tukar tarikh|batal|"
    r"(move|change|shift|push)( it| my| the| our)?( appointment| visit| review| booking)?( to| on)?)\b",
    re.IGNORECASE,
)
_ZH_TRIGGER = (
    "预约", "預約", "复诊", "覆診", "复查", "覆查", "改时间", "改時間", "改到", "改期", "改成", "换", "換", "取消",
    "看医生", "看醫生", "挂号", "掛號", "推迟", "推遲", "延后", "延後", "提前", "约", "約",
)


def prefilter(*texts: str | None) -> bool:
    for t in texts:
        if not t:
            continue
        if _EN_TRIGGER.search(t) or any(k in t for k in _ZH_TRIGGER):
            return True
    return False


# ---------------------------------------------------------------- result


@dataclass
class Preference:
    date_from: date | None = None
    date_to: date | None = None
    weekdays: list[int] = field(default_factory=list)
    part_of_day: str | None = None  # morning | afternoon | evening
    time: str | None = None  # HH:MM local
    text: str = ""

    def as_dict(self) -> dict:
        return {
            "date_from": self.date_from.isoformat() if self.date_from else None,
            "date_to": self.date_to.isoformat() if self.date_to else None,
            "weekdays": sorted(set(self.weekdays)),
            "part_of_day": self.part_of_day,
            "time": self.time,
            "text": self.text,
        }

    def key(self) -> str:
        d = self.as_dict()
        return f"{d['date_from']}..{d['date_to']}|{','.join(map(str, d['weekdays']))}|{d['part_of_day']}|{d['time']}"


@dataclass
class Intent:
    intent: str  # none | book | reschedule | cancel
    appointment_id: str | None = None
    preference: Preference = field(default_factory=Preference)
    requested_by: str = "patient"
    rationale: str = ""
    quote: str = ""
    generator: str = ""


# ---------------------------------------------------------------- deterministic extractor

_WEEKDAYS_EN = {
    "monday": 0, "tuesday": 1, "tues": 1, "wednesday": 2, "thursday": 3, "thurs": 3, "friday": 4,
    "saturday": 5, "sunday": 6,
}
_ZH_DAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_ZH_NUM = {
    "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "十一": 11, "十二": 12,
}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

_CANCEL = re.compile(r"\b(cancel\w*|batal\w*)\b", re.IGNORECASE)
_RESCHED_STRONG = re.compile(r"\b(reschedul\w*|postpone|another (day|time|slot)|different (day|time|slot)|tukar tarikh)\b", re.IGNORECASE)
_RESCHED_WEAK = re.compile(r"\b(move|change|shift|push)\b", re.IGNORECASE)
_APPT_WORD = re.compile(r"\b(book(ing)?|appointments?|appt|visit|see (the|a|my) doctor|see doctor|temujanji|janji temu)\b", re.IGNORECASE)
_FOLLOW = re.compile(r"\b(follow[- ]?up|review)\b", re.IGNORECASE)
_QUESTION_ONLY = re.compile(r"\b(when is|what time is|where is|is my appointment still)\b", re.IGNORECASE)
_ZH_APPT = ("预约", "預約", "复诊", "覆診", "看医生", "看醫生", "挂号", "掛號")
_ZH_RESCHED_STRONG = ("改时间", "改時間", "改期", "改到", "改成", "推迟", "推遲", "延后", "延後", "提前")
_ZH_RESCHED_WEAK = ("改", "换", "換")


def parse_preference(text: str, today: date) -> Preference:
    p = Preference()
    low = text.lower()
    for name, wd in _WEEKDAYS_EN.items():
        if re.search(rf"\b{name}\b", low):
            p.weekdays.append(wd)
    next_week = bool(re.search(r"\bnext week\b", low)) or bool(re.search(r"下个?(星期|周|週|礼拜|禮拜)", text))
    for m in re.finditer(r"(星期|周|週|礼拜|禮拜)([一二三四五六日天])", text):
        p.weekdays.append(_ZH_DAY[m.group(2)])
    if re.search(r"\b(morning|am)\b", low) or any(k in text for k in ("上午", "早上", "早晨")):
        p.part_of_day = "morning"
    if re.search(r"\bafternoon\b", low) or "下午" in text:
        p.part_of_day = "afternoon"
    if re.search(r"\b(evening|night)\b", low) or any(k in text for k in ("晚上", "傍晚")):
        p.part_of_day = "evening"
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", low)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
        p.time = f"{h:02d}:{int(m.group(2) or 0):02d}"
    else:
        m = re.search(r"(\d{1,2}|十[一二]?|[一二两兩三四五六七八九十])\s*[点點](半)?", text)
        if m:
            raw = m.group(1)
            h = int(raw) if raw.isdigit() else _ZH_NUM.get(raw, 0)
            if h and h < 12 and (p.part_of_day in ("afternoon", "evening") or (p.part_of_day is None and h <= 6)):
                h += 12
            if 0 < h < 24:
                p.time = f"{h:02d}:{30 if m.group(2) else 0:02d}"
    if p.time and p.part_of_day is None:
        hh = int(p.time[:2])
        p.part_of_day = "morning" if hh < 12 else ("afternoon" if hh < 17 else "evening")
    if re.search(r"\bday after tomorrow\b", low) or "后天" in text or "後天" in text:
        p.date_from = p.date_to = today + timedelta(days=2)
    elif re.search(r"\btomorrow\b", low) or "明天" in text:
        p.date_from = p.date_to = today + timedelta(days=1)
    elif next_week:
        start = today + timedelta(days=7 - today.weekday())
        p.date_from, p.date_to = start, start + timedelta(days=6)
    elif re.search(r"\bthis week\b", low) or any(k in text for k in ("这周", "這週", "这个星期", "這個星期", "本周")):
        p.date_from, p.date_to = today, today + timedelta(days=6 - today.weekday())
    p.weekdays = sorted(set(p.weekdays))
    p.text = describe(p)
    return p


def describe(p: Preference) -> str:
    bits: list[str] = []
    if p.date_from and p.date_to and p.date_from == p.date_to:
        bits.append(p.date_from.strftime("%a %-d %b"))
    elif p.date_from and p.date_to:
        bits.append(f"{p.date_from.strftime('%-d %b')}–{p.date_to.strftime('%-d %b')}")
    if p.weekdays:
        bits.append("/".join(DAY_NAMES[w] for w in p.weekdays))
    if p.time:
        bits.append(f"around {p.time}")
    elif p.part_of_day:
        bits.append(p.part_of_day)
    return " ".join(bits)


class MockIntentExtractor:
    """Deterministic regex extractor (mock mode, tests, and fallback when the provider is unavailable)."""

    name = "rules"

    async def extract(self, ctx: dict) -> Intent:
        trig = ctx["trigger"]
        text = f"{trig.get('text') or ''} {trig.get('english') or ''}"
        today = date.fromisoformat(ctx["today"])
        pref = parse_preference(text, today)
        zh = trig.get("text") or ""
        has_pref = bool(pref.weekdays or pref.part_of_day or pref.time or pref.date_from)
        appt_word = bool(_APPT_WORD.search(text)) or any(k in zh for k in _ZH_APPT)
        follow = bool(_FOLLOW.search(text)) or any(k in zh for k in ("复查", "覆查"))
        if (_CANCEL.search(text) or "取消" in zh) and (appt_word or follow or has_pref):
            intent = "cancel"
        elif (
            _RESCHED_STRONG.search(text)
            or any(k in zh for k in _ZH_RESCHED_STRONG)
            or ((_RESCHED_WEAK.search(text) or any(k in zh for k in _ZH_RESCHED_WEAK)) and (appt_word or has_pref))
        ):
            intent = "reschedule"
        elif appt_word or (follow and has_pref):
            intent = "book"
        else:
            intent = "none"
        if intent == "book" and not has_pref and (
            _QUESTION_ONLY.search(text) or "什么时候" in zh or "幾點" in zh or "几点" in zh
        ):
            intent = "none"
        appts = ctx.get("appointments") or []
        appt_id = None
        if intent in ("reschedule", "cancel"):
            if appts:
                low = text.lower()
                named = [a for a in appts if a["kind"].lower() in low]
                appt_id = (named or appts)[0]["id"]
            elif intent == "reschedule":
                intent = "book"
            else:
                intent = "none"
        if intent == "book" and appts and has_pref and not re.search(r"\b(book|new|another|extra)\b", text, re.IGNORECASE):
            intent, appt_id = "reschedule", appts[0]["id"]
        who = "Patient" if trig.get("role") == "patient" else "Staff"
        verb = {
            "book": "book an appointment",
            "reschedule": "move the appointment",
            "cancel": "cancel the appointment",
            "none": "",
        }[intent]
        rationale = f"{who} asked to {verb}" + (f" ({pref.text})" if pref.text and intent != "cancel" else "") + "."
        return Intent(
            intent=intent,
            appointment_id=appt_id,
            preference=pref,
            requested_by="patient" if trig.get("role") == "patient" else "staff",
            rationale=rationale if intent != "none" else "",
            quote=(trig.get("text") or "")[:200],
            generator=self.name,
        )


# ---------------------------------------------------------------- Gemini 4 Neon + Decisions API extractor

INTENT_PROMPT = """You detect appointment requests for a clinic's care team. You never talk to the patient.
Input: today's local date/weekday, the patient's booked appointments (ids), the recent conversation turns (oldest
first; patient turns may be Mandarin or Malay, each may include an English rendering) and the TRIGGER turn.
Decide whether the TRIGGER turn (read in context) asks to book a new appointment, move (reschedule) an existing one or
cancel one. Use intent "none" for: questions about an existing booking, confirmations, thanks, small talk, a nurse
merely mentioning an appointment, or anything already completed.
- appointment_id: one of the given ids for reschedule/cancel (null if unclear or for book). Never invent ids.
- preference: only what was actually said. weekdays 0=Monday..6=Sunday. date_from/date_to YYYY-MM-DD (resolve
  "tomorrow", "next week" from today's date); time HH:MM 24h local only if a specific time was said; part_of_day
  morning|afternoon|evening or null; text: a short English description like "Thursday afternoon".
- requested_by: who asked ("patient" or "staff").
- rationale: one short English sentence for staff (max 25 words), factual, no medical content.
- quote: the exact words from the TRIGGER turn (original language) that carry the request.
Return only the JSON object."""

INTENT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["intent", "appointment_id", "preference", "requested_by", "rationale", "quote"],
    "properties": {
        "intent": {"type": "string", "enum": ["none", "book", "reschedule", "cancel"]},
        "appointment_id": {"type": ["string", "null"]},
        "preference": {
            "type": "object",
            "additionalProperties": False,
            "required": ["date_from", "date_to", "weekdays", "part_of_day", "time", "text"],
            "properties": {
                "date_from": {"type": ["string", "null"]},
                "date_to": {"type": ["string", "null"]},
                "weekdays": {"type": "array", "items": {"type": "integer"}},
                "part_of_day": {"type": ["string", "null"], "enum": ["morning", "afternoon", "evening", None]},
                "time": {"type": ["string", "null"]},
                "text": {"type": "string"},
            },
        },
        "requested_by": {"type": "string", "enum": ["patient", "staff"]},
        "rationale": {"type": "string"},
        "quote": {"type": "string"},
    },
}


def _d(v: str | None) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None


class GeminiIntentExtractor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.name = f"gemini:{settings.gemini_orchestrator_model}"

    async def extract(self, ctx: dict) -> Intent:
        trig = ctx["trigger"]
        # Stage 1: fast Decisions API gate (0 output tokens) to skip non-actionable turns cheaply.
        decision = await screen_appointment_intent(trig.get("text") or "", trig.get("english"), self.settings)
        if decision is not None and not decision.has_intent and decision.confidence >= 0.75:
            return Intent(
                intent="none",
                requested_by="patient" if trig.get("role") == "patient" else "staff",
                quote=(trig.get("text") or "")[:200],
                generator=decision.provider,
            )

        # Stage 2: Gemini 4 Neon structured extraction for exact slot preferences, appointment_id, and quote.
        data = await _structured(
            self.settings,
            self.settings.gemini_orchestrator_model,
            INTENT_PROMPT,
            ctx,
            INTENT_SCHEMA,
            "appointment_intent",
            thinking_level="low",
        )
        pr = data["preference"]
        pref = Preference(
            date_from=_d(pr.get("date_from")),
            date_to=_d(pr.get("date_to")),
            weekdays=sorted({w for w in pr.get("weekdays") or [] if isinstance(w, int) and 0 <= w <= 6}),
            part_of_day=pr.get("part_of_day") if pr.get("part_of_day") in ("morning", "afternoon", "evening") else None,
            time=pr.get("time") if isinstance(pr.get("time"), str) and re.fullmatch(r"\d{2}:\d{2}", pr["time"] or "") else None,
        )
        if pref.date_from and not pref.date_to:
            pref.date_to = pref.date_from
        if pref.date_from and pref.date_to and pref.date_to < pref.date_from:
            pref.date_from, pref.date_to = pref.date_to, pref.date_from
        pref.text = (pr.get("text") or "")[:80] or describe(pref)
        trig_text = trig.get("text") or ""
        quote = data.get("quote") or ""
        if not quote or quote not in trig_text:
            quote = trig_text[:200]
        gen = f"{self.name}+{self.settings.gemini_decision_model}" if decision else self.name
        return Intent(
            intent=data["intent"],
            appointment_id=data.get("appointment_id"),
            preference=pref,
            requested_by=data["requested_by"],
            rationale=(data.get("rationale") or "")[:300],
            quote=quote,
            generator=gen,
        )


def intent_extractor(settings: Settings | None = None):
    s = settings or get_settings()
    if s.live_ai_configured:
        return GeminiIntentExtractor(s)
    return MockIntentExtractor()


async def extract_intent(ctx: dict) -> Intent:
    ex = intent_extractor()
    try:
        return await ex.extract(ctx)
    except (AIUnavailable, TimeoutError, KeyError, TypeError, ValueError) as e:
        log.warning("intent extractor unavailable (%s); using deterministic rules", type(e).__name__)
        return await MockIntentExtractor().extract(ctx)
