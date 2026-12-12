"""Language capability registry for Kiro (English, Mandarin, Malay).

Cantonese and Hokkien dialect adapters are intentionally excluded from this build.
"""

from __future__ import annotations

from .config import Settings

ASR_LANGUAGE_CODES = {"en": "en", "ms": "ms", "zh": "zh"}

LANG_LABELS = {
    "en": ("English", "English"),
    "zh": ("Mandarin (Simplified Chinese)", "华语 / 中文"),
    "ms": ("Malay", "Bahasa Melayu"),
}

HAN_LANGS = ("zh",)


def text_language(code: str) -> str:
    """Written language of clinical messages, translated captions and read-aloud."""
    return code if code in ("en", "zh", "ms") else "en"


def capabilities(settings: Settings) -> list[dict]:
    note = "Live transcription and translation with number and negation checks."
    if settings.app_env == "practice":
        note = "Practice has sample translations, text chat and human calls, without live captions."
    elif settings.ai_mode == "mock":
        note = "Practice mode: captions and translations are simulated."
    elif not settings.live_ai_configured:
        note = "AI assistance is unavailable. Original messages and human calls still work."
    return [
        {
            "code": code,
            "label": label,
            "native_label": native,
            "status": "supported",
            "note": note,
        }
        for code, (label, native) in LANG_LABELS.items()
    ]


def caption_route(settings: Settings, lang: str) -> str:
    """'supported' | 'unavailable' for live captions in this language."""
    if settings.app_env == "practice" or (settings.ai_mode == "live" and not settings.live_ai_configured):
        return "unavailable"
    for c in capabilities(settings):
        if c["code"] == lang:
            return c["status"]
    return "unavailable"


def label(code: str) -> str:
    return LANG_LABELS.get(code, (code, code))[0]
