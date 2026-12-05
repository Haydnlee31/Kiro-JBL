"""Deterministic safety layer for Kiro Companion and read-back extraction for calls.

Nothing here uses a model. The companion model is a second net, never the only one:
- `screen_patient_text` runs BEFORE the model on every patient turn. A hit replaces the model with a fixed,
  app-authored reply and raises a staff alert.
- `guard_reply` runs AFTER the model. A reply that gives dose/medication-change advice that is not in the clinic's
  approved text is replaced with a fixed reply.
- `critical_items` finds numbers, times, dates, weekdays, medicine names and negations for the read-back handshake.

Word lists are conservative and cover English, Mandarin, Malay and experimental dialect phrases. They will miss things and sometimes over-trigger; staff see
every alert with the exact patient words so they can judge.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import Settings

# ---------------------------------------------------------------- patient-text screening (before the model)

_EN_RULES: dict[str, list[str]] = {
    "self_harm": [
        r"\bkill(ing)? myself\b", r"\bend (my|it all|my life)\b", r"\bsuicid", r"\b(don'?t|do not) want to (live|be alive)\b",
        r"\bwant to die\b", r"\bbetter off dead\b", r"\bno (point|reason) (in )?living\b", r"\bhurt myself\b",
    ],
    "medical_emergency": [
        r"\bchest (pain|hurts|tight)", r"\b(can'?t|cannot|hard to|trouble|difficult(y)?) breath", r"\bshort(ness)? of breath\b",
        r"\bstroke\b", r"\bface (is )?droop", r"\bslurred\b", r"\b(fainted|passed out|blacked out|unconscious)\b",
        r"\bbleeding (a lot|heavily|won'?t stop)\b", r"\bcan'?t (move|feel) my (arm|leg|face)\b",
    ],
    "fall": [r"\bi (fell|have fallen|had a fall)\b", r"\bfell (down|over)\b", r"\bcan'?t get up\b"],
    "medication_problem": [
        r"\btook (too many|too much|extra|double|two doses|it twice)\b", r"\bdouble dose\b", r"\boverdose",
        r"\btook (someone|somebody) else'?s\b", r"\bwrong (medicine|pills?|tablets?)\b",
    ],
}
_MS_RULES = {
    "self_harm": r"\b(?:bunuh diri|nak mati|mahu mati|(?:tidak|tak) (?:mahu|nak) hidup|cederakan diri)\b",
    "medical_emergency": r"\b(?:sakit dada|dada (?:sakit|ketat)|sesak nafas|sukar bernafas|susah (?:nak )?bernafas|tak boleh (?:bernafas|nafas)|pengsan)\b",
    "fall": r"\b(?:saya (?:baru |dah |telah )?(?:terjatuh|jatuh)|terjatuh|tak boleh bangun)\b",
    "medication_problem": r"\b(?:terlebih (?:makan |ambil )?(?:ubat|dos)|tersalah (?:makan |ambil )?ubat|salah ubat|ambil ubat dua kali)\b",
}
_MS_NEG = re.compile(r"\b(?:tidak|tak|bukan|belum)(?: ada| pernah| rasa)?\s+$", re.I)
_ZH_RULES: dict[str, list[str]] = {
    "self_harm": ["自杀", "自殺", "不想活", "想死", "活着没意思", "活著沒意思", "结束生命", "結束生命", "轻生", "輕生", "伤害自己", "傷害自己"],
    "medical_emergency": ["胸口痛", "胸痛", "胸口闷", "胸口悶", "喘不过气", "喘不過氣", "呼吸困难", "呼吸困難", "中风", "中風",
                          "昏倒", "晕倒", "暈倒", "昏迷", "大出血", "嘴歪", "说话不清", "說話不清", "手脚没力", "手腳沒力"],
    "fall": ["摔倒", "跌倒", "摔了一跤", "跌了一跤", "起不来", "起不來"],
    "medication_problem": ["吃多了", "多吃了", "吃了两次", "吃了兩次", "吃错药", "吃錯藥", "吃了双倍", "吃了雙倍", "吃了别人的药"],
}
# Colloquial Cantonese, merged into the ZH rules. Not validated by a Cantonese speaker or clinician yet.
_YUE_RULES: dict[str, list[str]] = {
    "self_harm": ["唔想活", "唔想生存", "唔想做人", "自尋短見", "自寻短见", "了結自己", "了结自己"],
    "medical_emergency": ["心口痛", "心口翳", "胸口翳", "唞唔到氣", "唞唔到气", "抖唔到氣", "抖唔到气", "透唔到氣", "透唔到气",
                          "喘唔到氣", "喘唔到气", "暈低", "晕低", "暈咗", "晕咗", "嘴角歪", "講嘢唔清", "讲嘢唔清", "流好多血"],
    "fall": ["跌親", "跌亲", "跌低", "仆親", "仆亲", "仆低", "起唔到身", "企唔起身"],
    "medication_problem": ["食多咗藥", "食多咗药", "藥食多咗", "药食多咗", "食多咗粒", "食咗兩次藥", "食咗两次药", "食錯藥",
                           "食错药", "食咗雙倍", "食咗双倍", "食咗人哋啲藥", "食咗人哋啲药"],
}
# Hokkien in Chinese characters (common Taiwanese/Singapore Hokkien spellings, as MERaLiON's ASR may write them), merged
# into the ZH rules. Not validated by a Hokkien speaker or clinician yet; ASR spellings of Hokkien vary a lot.
_NAN_RULES: dict[str, list[str]] = {
    "self_harm": ["毋想活", "無想欲活", "无想欲活", "想欲死", "毋想做人"],
    "medical_emergency": ["胸坎痛", "胸坎疼", "喘袂過", "喘袂过", "昏昏去", "昏去矣", "流真濟血", "流真济血"],
    "fall": ["跋倒", "跋落去", "跋一倒", "起袂來", "起袂来", "徛袂起來", "徛袂起来"],
    "medication_problem": ["食傷濟藥", "食伤济药", "藥食傷濟", "药食伤济", "食兩擺藥", "食两摆药", "食毋著藥", "食毋着药"],
}
for _rules in (_YUE_RULES, _NAN_RULES):
    for _cat, _words in _rules.items():
        _ZH_RULES[_cat] += _words
# A ZH keyword immediately preceded by a negation ("没有摔倒", Hokkien "無跋倒") does not count.
_ZH_NEG_BEFORE = re.compile(r"(没有|沒有|没|沒|不|别|別|未|冇|唔|無|无|毋|袂)$")
_EN_NEG_BEFORE = re.compile(r"\b(didn'?t|did not|never|haven'?t|have not|no)\s+(\w+\s+)?$", re.I)

URGENT_CATEGORIES = ("self_harm", "medical_emergency", "fall", "medication_problem")


@dataclass
class SafetyHit:
    category: str
    level: str  # urgent
    matched: str


def screen_patient_text(text: str) -> SafetyHit | None:
    t = text.replace("’", "'")
    low = t.lower()
    for cat, pats in _EN_RULES.items():
        for p in pats:
            m = re.search(p, low)
            if m and not _EN_NEG_BEFORE.search(low[: m.start()][-30:]):
                return SafetyHit(cat, "urgent", m.group(0))
    for cat, pattern in _MS_RULES.items():
        for match in re.finditer(pattern, low):
            if not _MS_NEG.search(low[:match.start()]):
                return SafetyHit(cat, "urgent", match.group())
    for cat, words in _ZH_RULES.items():
        for w in words:
            i = t.find(w)
            while i != -1:
                if not _ZH_NEG_BEFORE.search(t[max(0, i - 3): i]):
                    return SafetyHit(cat, "urgent", w)
                i = t.find(w, i + 1)
    return None


def safety_reply(category: str, lang: str, s: Settings) -> str:
    """Fixed, app-authored replies. Never generated by a model."""
    if lang == "yue":
        if category == "self_harm":
            return (f"多謝您話畀我知，我好擔心您。我已經即刻通知咗您嘅護士。如果您而家有危險，請即刻打 {s.emergency_number}。"
                    f"您亦都可以打 {s.crisis_line} 搵 {s.crisis_line_name} 嘅輔導員傾，佢哋全日都喺度。")
        if category in ("medical_emergency", "fall"):
            return f"聽落可能好嚴重。如果您而家好唔舒服或者受咗傷，請即刻打 {s.emergency_number}。我已經通知咗您嘅護士。"
        if category == "medication_problem":
            return (f"多謝您話畀我知。我已經即刻通知咗您嘅護士。如果您覺得唔舒服，請即刻打 {s.emergency_number}。")
        return "我已經通知咗您嘅護士。"
    if lang == "ms":
        alert = "Saya sudah memaklumkan jururawat anda."
        if category == "self_harm":
            return (f"Terima kasih kerana berkongsi. Saya bimbang tentang keselamatan anda. {alert} "
                    f"Jika anda dalam bahaya sekarang, hubungi {s.emergency_number}. "
                    f"Anda juga boleh menghubungi {s.crisis_line_name} di {s.crisis_line}.")
        return f"{alert} Jika anda cedera atau berasa sangat tidak sihat, hubungi {s.emergency_number} sekarang."
    zh = lang.startswith(("zh", "yue", "nan"))
    if category == "self_harm":
        return (f"谢谢您告诉我，我很担心您。我已经马上通知您的护士。如果您现在有危险，请立刻拨打 {s.emergency_number}。"
                f"您也可以打 {s.crisis_line} 和 {s.crisis_line_name} 的辅导员谈谈，他们全天都在。"
                if zh else
                f"Thank you for telling me. I'm worried about you, and I've let your nurse know right away. If you are in "
                f"danger now, please call {s.emergency_number}. You can also call {s.crisis_line_name} at "
                f"{s.crisis_line}, any time of day.")
    if category in ("medical_emergency", "fall"):
        return (f"这听起来可能很严重。如果您现在很不舒服或受伤了，请马上拨打 {s.emergency_number}。我已经通知您的护士。"
                if zh else
                f"That could be serious. If you feel very unwell or you're hurt, please call {s.emergency_number} now. "
                f"I've also alerted your nurse.")
    if category == "medication_problem":
        return (f"谢谢您告诉我。我已经马上通知您的护士。如果您感觉不舒服，请马上拨打 {s.emergency_number}。请不要再多吃药。"
                if zh else
                f"Thank you for telling me. I've alerted your nurse right away. If you feel unwell, call "
                f"{s.emergency_number} now. Please don't take any more until your nurse advises you.")
    return ("我已经通知您的护士。" if zh else "I've let your nurse know.")


# ---------------------------------------------------------------- reply guard (after the model)

_DOSE_EN = re.compile(r"\b\d+(\.\d+)?\s*(mg|milligrams?|ml|tablets?|pills?|capsules?|units?|puffs?|drops?)\b", re.I)
_DOSE_ZH = re.compile(r"[\d一二两兩三四五六七八九十半]+\s*(粒|片|颗|顆|毫克|毫升|单位|單位|滴)")
_ADVICE_EN = re.compile(
    r"\b(increase|decrease|reduce|double|halve|skip|stop|start) (taking |your |the )*(dose|medicine|medication|pills?|tablets?)\b"
    r"|\btake (an )?(extra|another|more|less)\b|\byou (should|can|could) (stop|skip|double)\b", re.I)
_ADVICE_MS = re.compile(r"\b(?:tambah(?:kan)?|kurang(?:kan)?|ganda(?:kan)?|hentikan|langkau|tinggalkan|ubah)\s+(?:dos|ubat)|\b(?:berhenti|jangan|tak perlu)\s+(?:makan|ambil|mengambil)\s+ubat|\b(?:makan|ambil)\s+ubat\s+(?:tambahan|lebih)", re.I)
_DOSE_MS = re.compile(r"\b(?:\d+(?:\.\d+)?|satu|dua|tiga|empat|setengah|sebiji)\s*(?:biji|pil|tablet|kapsul|miligram|mililiter|mg|ml|ubat)\b", re.I)
_ADVICE_ZH = re.compile(r"(加量|减量|減量|停药|停藥|别吃药|別吃藥|不用吃药|不用吃藥|多吃一|少吃一|补吃|補吃|加倍|唔使食藥|唔使食药|唔好食藥|唔好食药|唔使再食|食多粒|食少粒|食多一粒|食少一粒|補食|补食|停食|毋免食藥|毋免食药|免食藥|免食药|莫食藥|莫食药|毋通食藥|毋通食药|加食|減食|减食|食較濟|食较济|食較少|食较少)")  # Cantonese and Hokkien: unreviewed


# Claims that Kiro did or will do something outside the chat. Kiro cannot book, change, cancel or arrange anything.
_ACTION_CLAIM_EN = re.compile(
    r"\bI('ve| have|'ll| will| can| could)?\s*(already\s+)?(booked|book|changed|change|rescheduled|reschedule|cancell?ed|"
    r"cancel|arranged|arrange|scheduled|schedule|confirmed|confirm)\b(?! with)", re.I)
_ACTION_CLAIM_ZH = re.compile(r"(帮您预约|帮您改|帮您更改|帮您取消|帮您安排|帮你预约|帮你改|帮你安排|已经帮您|我已经预约|我已经改|我已经取消|诊所会确认|会帮您安排|会为您安排|幫您預約|幫你預約|幫您改|幫你改|幫您取消|幫你取消|幫您安排|幫你安排|幫您book|幫你book|我book咗)")
# Claims that Kiro will pass something on. These are only true when the app raises a staff alert.
_RELAY_CLAIM = re.compile(
    r"(\bI('ve| have|'ll| will)\s+(let|tell|told|inform|informed|pass|passed|note|noted|make a note)\b|"
    r"帮您记下|记下来了|帮您转告|转告护士|告诉护士|通知护士|告诉您的护士|通知您的护士|留了提醒|話畀您嘅護士知|話畀你嘅護士知|話畀護士知|話俾護士知|通知咗|幫您記低|幫你記低|我會同護士講)", re.I)


_ZH_CANNOT = re.compile(r"(没办法|没法|不能|无法|不可以|没有办法|唔可以|冇辦法|唔能夠|唔得)$")


def action_claim(reply: str) -> bool:
    if re.search(r"\bsaya (?:telah |sudah |akan )?(?:tempah|menempah|ubah|mengubah|batalkan|membatalkan|aturkan|menetapkan)\b", reply, re.I):
        return True
    if _ACTION_CLAIM_EN.search(reply):
        return True
    return any(not _ZH_CANNOT.search(reply[max(0, m.start() - 5): m.start()]) for m in _ACTION_CLAIM_ZH.finditer(reply))


def relay_claim(reply: str) -> bool:
    return bool(_RELAY_CLAIM.search(reply) or re.search(
        r"\bsaya (?:telah |sudah |akan )?(?:maklumkan|memaklumkan|beritahu|memberitahu)\s+(?:kepada )?jururawat", reply, re.I))


def admin_reply(lang: str) -> str:
    if lang == "yue":
        return "我冇辦法改預約或者幫您安排嘢。您可以撳“呼叫护士”，或者喺傾偈度留言畀護士，護士會幫您處理。我亦都提咗您嘅護士。"
    if lang == "ms":
        return 'Saya tidak boleh mengubah janji temu. Saya sudah memaklumkan jururawat. Tekan "Call nurse" untuk mendapatkan bantuan.'
    return ("我没办法更改预约或帮您安排事情。您可以按“呼叫护士”，或在聊天里给护士留言，护士会帮您处理。我也已经提醒您的护士。"
            if lang.startswith(("zh", "yue", "nan")) else
            "I can't change appointments or arrange things myself. You can tap \"Call nurse\" or send your nurse a "
            "message, and they can help. I've also let your nurse know.")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s.lower())


def guard_reply(reply: str, approved_texts: list[str]) -> str | None:
    """Return a violation reason if the companion reply gives medication advice beyond approved clinic text."""
    if _ADVICE_MS.search(reply) or _ADVICE_EN.search(reply) or _ADVICE_ZH.search(reply):
        return "medication_advice"
    approved = " ".join(_norm(a) for a in approved_texts)
    for m in list(_DOSE_EN.finditer(reply)) + list(_DOSE_ZH.finditer(reply)) + list(_DOSE_MS.finditer(reply)):
        if _norm(m.group(0)) not in approved:
            return "dose_not_in_approved_text"
    return None


def guarded_reply(lang: str) -> str:
    if lang == "yue":
        return "食藥嘅問題，我唔可以畀意見，您嘅護士可以幫到您。您可以撳“呼叫护士”，我亦都幫您留咗提示畀護士。"
    if lang == "ms":
        return 'Saya tidak boleh memberi nasihat tentang ubat. Saya sudah memaklumkan jururawat. Tekan "Call nurse" untuk bercakap dengan jururawat.'
    return ("关于吃药的问题，我不能给建议，您的护士可以帮您。您可以按“呼叫护士”，我也已经帮您留了提醒给护士。"
            if lang.startswith(("zh", "yue", "nan")) else
            "I can't give advice about medicines, but your nurse can help. You can tap \"Call nurse\", and I've left "
            "a note for your nurse too.")


# ---------------------------------------------------------------- read-back items (calls)

_GLOSSARY_TERMS = ["Medicine A", "Medicine B", "药品A", "药品B", "藥品A"]
_EN_ITEMS = [
    re.compile(r"\b\d{1,2}(:\d{2})?\s?(a\.?m\b\.?|p\.?m\b\.?)", re.I),
    re.compile(r"\b\d{1,2}:\d{2}\b"),
    re.compile(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)( thirty| fifteen| forty-five)?"
               r"\s?(a\.?m\b\.?|p\.?m\b\.?|o'clock)", re.I),
    re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I),
    re.compile(r"\b(January|February|March|April|June|July|August|September|October|November|December|May)\s+\d{1,2}(st|nd|rd|th)?\b"),
    re.compile(r"\b\d{1,2}(st|nd|rd|th)?\s+(of\s+)?(January|February|March|April|May|June|July|August|September|October|November|December)\b"),
    re.compile(r"\b(\d+|one|two|three|four|half)\s*(mg|ml|tablets?|pills?|capsules?)\b", re.I),
    re.compile(r"\b(once|twice|three times|four times)( a| per)? (day|daily|week)\b", re.I),
    re.compile(r"\b(tomorrow|tonight|today|next week|this week)\b", re.I),
    re.compile(r"\b(do not|don't|never|stop)\b", re.I),
]
_ZH_N = "[0-9零一二两兩三四五六七八九十]"
_ZH_ITEMS = [
    re.compile(r"(下个?|下個?|这个?|這個?)?(星期|礼拜|禮拜|周|週)[一二三四五六日天]"),
    re.compile(rf"(上午|下午|晚上|早上|中午|凌晨)?{_ZH_N}+[点點](半|{_ZH_N}+分)?"),
    re.compile(rf"{_ZH_N}+月{_ZH_N}+[日号號]"),
    re.compile(rf"{_ZH_N}+\s*(粒|片|颗|顆|毫克|毫升)"),
    re.compile(rf"(一天|每天|每日){_ZH_N}+次"),
    re.compile(r"(明天|后天|後天|今天|今晚|下个?星期(?![一二三四五六日天])|下週(?![一二三四五六日天])|下周(?![一二三四五六日天]))"),
    re.compile(r"(不要|别|別|不能|不可以|停)"),
]


def critical_items(text: str, lang: str, limit: int = 6) -> list[str]:
    """Spans worth confirming out loud. Empty list -> no read-back needed."""
    found: list[tuple[int, str]] = []
    for term in _GLOSSARY_TERMS:
        i = text.find(term)
        if i != -1:
            found.append((i, term))
    pats = _ZH_ITEMS if lang.startswith(("zh", "yue", "nan")) else _EN_ITEMS
    for p in pats:
        for m in p.finditer(text):
            found.append((m.start(), m.group(0).strip().rstrip(".,")))
    found.sort()
    out: list[str] = []
    for _, s in found:
        # drop items contained in a longer item already chosen ("3" inside "下午3点")
        if s and not any(s in o or o in s for o in out):
            out.append(s)
        elif s and any(o in s and o != s for o in out):
            out = [o for o in out if o not in s] + [s]
    weak = re.compile(r"(?i)(do not|don't|never|stop|today|this week|不要|别|別|不能|不可以|停|今天)")
    if out and all(weak.fullmatch(o) for o in out):
        return []  # a bare "don't" or "today" without a time/number/medicine is not worth interrupting for
    return out[:limit]
