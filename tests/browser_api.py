"""Offline Playwright entry point. VAD and streaming are real; speech contents use bilingual samples."""

from __future__ import annotations

import re

from kiro_api.ai import adapters
from kiro_api.config import get_settings
from kiro_api.main import app
from kiro_worker import asr

__all__ = ["app"]

settings = get_settings()
if (settings.app_env != "development" or settings.ai_mode != "mock" or
        not re.fullmatch(r"postgresql\+asyncpg://kiro:kiro@localhost:5433/kiro_e2e_[0-9a-f]{16}", settings.database_url)):
    raise RuntimeError("Browser fixtures require the disposable local test launcher.")

PATIENT = {
    "zh": "【示例】我想把复诊改到星期四下午。",
    "ms": "[Contoh] Saya mahu menukar janji temu ke petang Khamis.",
    "en": "[Example] I'd like to reschedule my follow-up appointment to Thursday afternoon.",
}
NURSE = {
    "zh": "【示例】我来看看星期四有没有空位。",
    "ms": "[Contoh] Saya akan periksa jika ada slot pada hari Khamis.",
    "en": "[Example] Let me check if we have any slots on Thursday.",
}


class SampleRecognizer(asr.MockASR):
    async def commit(self, key: str | None = None) -> None:
        if self._key is None or not self._bytes:
            return
        self._n += 1
        sample = PATIENT if self.role == "patient" else NURSE
        current, self._key = key or self._key, None
        await self.on_final(current, sample[self.language], f"example-{self._n}")


class SampleTranslator(adapters.MockTranslator):
    async def translate(self, text, source, target, glossary=None):
        for sample in (PATIENT, NURSE):
            if text == sample.get(source) and target in sample:
                return adapters.TranslationResult(sample[target], source, target, provider=self.name)
        return await super().translate(text, source, target, glossary)


asr.MockASR = SampleRecognizer
ai = adapters.text_ai()
ai.translator = SampleTranslator()
adapters.set_override(ai)
