"""Live translation fixture evaluation (L03) across candidate models: latency + deterministic checks.

This is a technical fixture check, NOT language-accuracy certification. Human bilingual review is still required.
Run: uv run python scripts/eval_translation.py [model ...]
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

from kiro_api.ai.adapters import OpenAITranslator
from kiro_api.ai.checks import crosscheck
from kiro_api.config import get_settings

ROOT = Path(__file__).resolve().parents[1]

# (source_lang, target_lang, text, must_contain_any (lowercase), must_not_contain)
CASES = [
    ("zh", "en", "我没有吃早上的药，因为我忘记了。", ["didn't", "did not", "haven't", "have not", "not take"], []),
    ("zh", "en", "医生说每天吃两粒，早餐后和晚餐后。", ["two", "2"], ["three"]),
    ("zh", "en", "我想把星期二的复诊改到星期四下午三点。", ["thursday"], ["friday"]),
    ("zh", "en", "我不是不想吃，是吃了以后头晕。", ["dizz"], []),
    ("zh", "en", "那个白色的药，叫什么洛尔的，我不太记得名字。", ["white"], []),
    ("zh", "en", "我昨天量血压是一百四十五over九十。", ["145", "one hundred forty-five", "one hundred and forty-five"], []),
    ("zh", "en", "我今天morning已经take了medicine，不用再吃了吧？", ["?"], []),
    ("zh", "en", "护士，我可以吃半粒吗？", ["half"], []),
    ("en", "zh", "Please do not take the medicine on an empty stomach.", ["不", "别", "勿"], []),
    ("en", "zh", "Your appointment is on Thursday at 3 pm.", ["星期四", "周四", "週四"], ["星期五"]),
    ("en", "zh", "Take one tablet twice a day after meals.", ["两", "2", "二"], ["三"]),
    ("en", "zh", "Did you take Medicine A this morning?", ["?", "？"], []),
]


async def run_model(model: str) -> dict:
    s = get_settings().model_copy(update={"openai_translation_model": model})
    tr = OpenAITranslator(s)
    lat, rows = [], []
    for src, tgt, text, must, must_not in CASES:
        t0 = time.monotonic()
        try:
            r = await tr.translate(text, src, tgt, ["Medicine A = 药品A"])
        except Exception as e:
            rows.append({"text": text, "error": type(e).__name__})
            continue
        dt = time.monotonic() - t0
        lat.append(dt)
        out = r.text.lower()
        ok_must = any(m.lower() in out for m in must)
        ok_not = not any(m.lower() in out for m in must_not)
        checks = crosscheck(text, src, r.text, tgt)
        rows.append({"src": text, "out": r.text, "latency_s": round(dt, 2), "expected_terms": ok_must and ok_not,
                     "auto_checks": checks, "clarification_needed": r.clarification_needed,
                     "uncertain_spans": r.uncertain_spans})
    lat.sort()
    return {
        "model": model,
        "n": len(lat),
        "p50_s": round(statistics.median(lat), 2) if lat else None,
        "p95_s": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))], 2) if lat else None,
        "expected_terms_pass": sum(1 for r in rows if r.get("expected_terms")),
        "flagged_by_checks": sum(1 for r in rows if r.get("auto_checks")),
        "rows": rows,
    }


async def main(models: list[str]) -> None:
    results = [await run_model(m) for m in models]
    out = ROOT / ".data" / "translation_eval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    for r in results:
        print(f"{r['model']:16} n={r['n']:2} p50={r['p50_s']}s p95={r['p95_s']}s "
              f"expected-terms {r['expected_terms_pass']}/{len(CASES)} auto-flagged {r['flagged_by_checks']}")
    print(f"details: {out}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or ["gpt-4.1-mini", "gpt-4.1-nano", "gpt-5.4-mini", "gpt-5.4-nano"]))
