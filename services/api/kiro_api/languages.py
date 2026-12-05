"""Language capability registry for Kiro (English, Mandarin, Malay).

Cantonese and Hokkien dialect adapters are intentionally excluded from this build.
"""

from __future__ import annotations

from .config import Settings

# Codes sent to the Gemini Live transcription / translation routes.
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
    live = settings.live_ai_configured
    return [
        {
            "code": "en",
            "label": "English",
            "native_label": "English",
            "status": "supported",
            "note": "Gemini 4 Neon + Gemini Live Transcribe route." if live else "Mock AI mode: deterministic placeholder output.",
        },
        {
            "code": "zh",
            "label": LANG_LABELS["zh"][0],
            "native_label": LANG_LABELS["zh"][1],
            "status": "supported",
            "note": "Mandarin ↔ English Gemini 4 Neon route with deterministic cross-checks."
            if live
            else "Mock AI mode: deterministic placeholder output.",
        },
        {
            "code": "ms",
            "label": "Malay",
            "native_label": "Bahasa Melayu",
            "status": "supported",
            "note": "Bahasa Melayu Gemini 4 Neon + Gemini Live Transcribe route."
            if live
            else "Mock AI mode: deterministic placeholder output.",
        },
    ]


def caption_route(settings: Settings, lang: str) -> str:
    """'supported' | 'unavailable' for live captions in this language."""
    for c in capabilities(settings):
        if c["code"] == lang:
            return c["status"]
    return "unavailable"


def label(code: str) -> str:
    return LANG_LABELS.get(code, (code, code))[0]
