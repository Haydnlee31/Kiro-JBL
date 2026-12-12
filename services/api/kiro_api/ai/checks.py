"""Deterministic cross-language checks for numbers and negation.

These are review aids. They catch some mismatches; they do not prove a translation is correct.
"""

from __future__ import annotations

import re

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000, "萬": 10000}
_EN_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "hundred": 100, "half": 0.5, "once": 1, "twice": 2,
}
# Weekday names map to day numbers so "星期四" vs "Thursday" is compared, not dropped.
_ZH_WEEKDAY = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
_EN_MONTHS = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
     "December"])} | {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "Jun": 6, "Jul": 7, "Aug": 8, "Sep": 9, "Sept": 9,
                     "Oct": 10, "Nov": 11, "Dec": 12}
_EN_WEEKDAY = {"monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4, "friday": 5, "saturday": 6, "sunday": 7}

_ZH_NEG = re.compile(r"(不|没|沒|别|別|未|无|無|勿|莫|非|冇|唔|毋|袂)")
_EN_NEG = re.compile(r"\b(not|no|never|none|nothing|without|neither|nor|cannot|can't|don't|didn't|doesn't|haven't|"
                     r"hasn't|won't|isn't|aren't|wasn't|weren't|shouldn't|mustn't|n't)\b|n't\b", re.I)


def _cn_to_int(s: str) -> int | None:
    if s and all(char in _CN_DIGITS for char in s):
        return int("".join(str(_CN_DIGITS[char]) for char in s)) if len(s) <= 100 else None
    total, section, num = 0, 0, 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if unit == 10000:
                section = (section + num) * unit
                total += section
                section = 0
            else:
                section += (num or 1) * unit
            num = 0
        else:
            return None
    return total + section + num


def numbers_zh(text: str) -> list[float]:
    out: list[float] = []
    weekday_spans = set()
    for m in re.finditer(r"(星期|礼拜|禮拜|周|週)([一二三四五六日天])", text):
        out.append(100 + _ZH_WEEKDAY[m.group(2)])
        weekday_spans.add(m.start(2))
    for m in re.finditer(r"\d+(?:\.\d+)?", text):
        out.append(float(m.group()))
    for m in re.finditer(r"[零〇一二两兩三四五六七八九十百千万萬]+", text):
        if m.start() in weekday_spans:
            continue
        seg = m.group()
        # "一下", "一起", "一点点" etc are idiomatic, skip single 一 followed by these.
        nxt = text[m.end(): m.end() + 1]
        # "一天三次" = "three times a day": a rate period, not a quantity.
        if seg == "一" and nxt in ("下", "起", "些", "样", "樣", "直", "定", "般", "切", "天", "日", "周", "週", "晚"):
            continue
        v = _cn_to_int(seg)
        if v is not None:
            out.append(float(v))
    if "半" in text:
        out.append(0.5)
    return out


def numbers_en(text: str) -> list[float]:
    out: list[float] = []
    low = text.lower()
    for m in re.finditer(r"\d+(?:\.\d+)?", low):
        out.append(float(m.group()))
    for w in re.findall(r"[a-z]+", low):
        if w in _EN_WORDS:
            out.append(float(_EN_WORDS[w]))
        if w in _EN_WEEKDAY:
            out.append(100 + _EN_WEEKDAY[w])
    for w in re.findall(r"\b[A-Z][a-z]{2,8}\b", text):  # capitalized month names only ("may" the verb is ignored)
        if w in _EN_MONTHS:
            out.append(float(_EN_MONTHS[w]))
    return out


_MS_WORDS = {"satu": 1, "sekali": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5, "enam": 6,
             "tujuh": 7, "lapan": 8, "sembilan": 9, "sepuluh": 10, "sebelas": 11, "setengah": 0.5,
             "isnin": 101, "selasa": 102, "rabu": 103, "khamis": 104, "jumaat": 105, "sabtu": 106, "ahad": 107}
_MS_DIGIT = "satu|dua|tiga|empat|lima|enam|tujuh|lapan|sembilan"
_MS_COMPOUND = re.compile(rf"\b({_MS_DIGIT})\s+(belas|puluh)(?:\s+({_MS_DIGIT})\b)?", re.I)


def _nums(text: str, lang: str) -> list[float]:
    if lang == "ms":
        def decimal(m: re.Match) -> str:
            digit = _MS_WORDS[m[1]]
            if m[2] == "belas":
                return f"{10 + digit} {m[3] or ''}"
            return str(digit * 10 + _MS_WORDS.get(m[3], 0))

        expanded = _MS_COMPOUND.sub(decimal, text.lower())
        return numbers_en(expanded) + [_MS_WORDS[w] for w in re.findall(r"[a-z]+", expanded) if w in _MS_WORDS]
    return numbers_zh(text) if lang.startswith(("zh", "yue", "nan")) else numbers_en(text)


def _neg_count(text: str, lang: str) -> int:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    if lang.startswith(("zh", "yue", "nan")):
        # 不是/没有 etc. Exclude very common non-negating compounds.
        cleaned = re.sub(r"(不好意思|不客气|不錯|不错|没关系|沒關係|非常|除非|无论|無論|不管|并非常)", "", text)
        return len(_ZH_NEG.findall(cleaned))
    if lang == "ms":
        return len(re.findall(r"\b(?:tak|tidak|tiada|belum|bukan|jangan|tanpa)\b", text, re.I))
    return len(_EN_NEG.findall(text))


_CLOCK = re.compile(
    r"(?<![\d.:])(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?\s*"
    r"(?P<period>a\.?m\.?|p\.?m\.?|pagi|petang|malam|tengah hari)(?![a-z])"
    r"|(?<![\d:])(?P<full>[01]?\d|2[0-3]):(?P<minutes>[0-5]\d)(?!\d)", re.I,
)
_ZH_CLOCK = re.compile(
    r"(?P<period>上午|早上|凌晨|下午|晚上|中午)(?P<hour>\d{1,2}|[零〇一二两兩三四五六七八九十]{1,3})[点點时時]"
    r"(?:(?P<half>半)|(?P<minute>\d{1,2}|[零〇一二两兩三四五六七八九十]{1,3})分)?",
)


def _quantities_and_times(text: str, lang: str) -> tuple[list[float], list[int]]:
    times: list[int] = []

    def parse_number(value: str) -> int:
        return int(value) if value.isdecimal() else _cn_to_int(value) or 0

    def collect(match: re.Match) -> str:
        fields = match.groupdict()
        if fields.get("full"):
            times.append(60 * int(fields["full"]) + int(fields["minutes"]))
            return " "
        hour = parse_number(fields["hour"])
        minute = 30 if fields.get("half") else parse_number(fields["minute"] or "0")
        if not 1 <= hour <= 12 or minute >= 60:
            return match[0]
        period = fields["period"].lower().replace(".", "")
        afternoon = period in ("pm", "petang", "malam", "tengah hari", "下午", "晚上", "中午")
        times.append(60 * (hour % 12 + (12 if afternoon else 0)) + minute)
        return " "

    remaining = _CLOCK.sub(collect, _ZH_CLOCK.sub(collect, text))
    return sorted(_nums(remaining, lang)), sorted(times)


def crosscheck(source: str, source_lang: str, target: str, target_lang: str) -> list[str]:
    """Return review reasons when numbers/weekdays or negation do not line up across languages."""
    if not source.strip() or not target.strip() or source_lang == target_lang:
        return []
    reasons: list[str] = []
    if _quantities_and_times(source, source_lang) != _quantities_and_times(target, target_lang):
        reasons.append("number_mismatch")
    s_neg = _neg_count(source, source_lang) > 0
    t_neg = _neg_count(target, target_lang) > 0
    if s_neg != t_neg:
        reasons.append("negation_mismatch")
    return reasons
