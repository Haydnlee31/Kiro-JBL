"""Validate synthetic translation fixtures offline, or measure live latency and review flags."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
from pathlib import Path
from typing import NamedTuple

from kiro_api.ai import AIUnavailable
from kiro_api.ai.adapters import text_ai
from kiro_api.ai.checks import crosscheck
from kiro_api.config import Settings

if __package__:
    from .smoke_ai import provider_parser, run_check
else:
    from smoke_ai import provider_parser, run_check

REPORT = Path(__file__).resolve().parents[1] / ".data" / "translation_eval.json"


class Case(NamedTuple):
    source: str
    target: str
    text: str
    reference: str
    required: tuple[str, ...]
    forbidden: tuple[str, ...] = ()

    def matches(self, output: str) -> bool:
        folded = output.casefold()
        return any(term in folded for term in self.required) and not any(term in folded for term in self.forbidden)


CASES = [
    Case("zh", "en", "我没有吃早上的药，因为我忘记了。", "I did not take my morning medicine because I forgot.",
         ("didn't", "did not", "haven't", "have not", "not take")),
    Case("zh", "en", "医生说每天吃两粒，早餐后和晚餐后。", "The doctor said two pills daily, after breakfast and dinner.",
         ("two", "2"), ("three",)),
    Case("zh", "en", "我想把星期二的复诊改到星期四下午三点。", "Please move my Tuesday visit to Thursday at 3 pm.",
         ("thursday",), ("friday",)),
    Case("zh", "en", "我不是不想吃，是吃了以后头晕。", "It is not that I don't want to take it. It makes me dizzy.",
         ("dizz",)),
    Case("zh", "en", "那个白色的药，叫什么洛尔的，我不太记得名字。", "That white pill, something-lol, I can't recall the name.",
         ("white",)),
    Case("zh", "en", "我昨天量血压是一百四十五over九十。", "My blood pressure yesterday was 145 over 90.",
         ("145", "one hundred forty-five", "one hundred and forty-five")),
    Case("zh", "en", "我今天morning已经take了medicine，不用再吃了吧？", "I took it this morning. I don't need more, right?",
         ("?",)),
    Case("zh", "en", "护士，我可以吃半粒吗？", "Nurse, may I take half a tablet?", ("half",)),
    Case("en", "zh", "Please do not take the medicine on an empty stomach.", "请勿空腹服药。", ("不", "别", "勿")),
    Case("en", "zh", "Your appointment is on Thursday at 3 pm.", "您预约的时间是星期四下午三点。",
         ("星期四", "周四", "週四"), ("星期五",)),
    Case("en", "zh", "Take one tablet twice a day after meals.", "每天两次，每次饭后一粒。", ("两", "2", "二"), ("三",)),
    Case("en", "zh", "Did you take Medicine A this morning?", "您今天早上吃了药品A吗？", ("?", "？")),
    Case("ms", "en", "Saya tidak boleh datang pada hari Selasa.", "I cannot come on Tuesday.", ("tuesday",)),
    Case("en", "ms", "Can we meet on Thursday at 3 pm?", "Boleh kita berjumpa pada hari Khamis pukul 3 petang?",
         ("khamis",), ("jumaat",)),
]


async def run_model(settings: Settings, model: str) -> dict:
    configured = settings.model_copy(update={f"{settings.ai_provider}_translation_model": model})
    translator = text_ai(configured).translator
    latencies, rows = [], []
    for case in CASES:
        started = time.monotonic()
        try:
            result = await translator.translate(case.text, case.source, case.target, ["Medicine A = 药品A"])
            if not result.text.strip() or result.provider != configured.model_label("translation"):
                raise AIUnavailable("Unexpected or empty translation")
        except (AIUnavailable, TimeoutError) as error:
            rows.append({"src": case.text, "error": type(error).__name__})
            continue
        elapsed = time.monotonic() - started
        latencies.append(elapsed)
        rows.append({
            "src": case.text, "out": result.text, "latency_s": round(elapsed, 2),
            "expected_terms": case.matches(result.text),
            "auto_checks": crosscheck(case.text, case.source, result.text, case.target),
            "clarification_needed": result.clarification_needed, "uncertain_spans": result.uncertain_spans,
        })
    latencies.sort()
    return {
        "provider": settings.ai_provider,
        "model": model,
        "n": len(latencies),
        "p50_s": round(statistics.median(latencies), 2) if latencies else None,
        "p95_s": round(latencies[math.ceil(len(latencies) * 0.95) - 1], 2) if latencies else None,
        "expected_terms_pass": sum(1 for row in rows if row.get("expected_terms")),
        "flagged_by_checks": sum(1 for row in rows if row.get("auto_checks")),
        "rows": rows,
    }


async def evaluate(settings: Settings, args: argparse.Namespace) -> int:
    models = args.models or [settings.ai_model("translation")]
    if any(not model.strip() for model in models):
        raise AIUnavailable("Translation model name required")
    for case in CASES:
        if not case.matches(case.reference) or crosscheck(case.text, case.source, case.reference, case.target):
            raise AIUnavailable(f"Invalid synthetic reference: {case.text}")
    if not args.live:
        print(f"Validated {len(CASES)} synthetic references; no models queried ({', '.join(models)})")
        return 0

    results = [await run_model(settings, model) for model in models]
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    for result in results:
        print(f"{result['model']}: {result['n']}/{len(CASES)} responses, p50={result['p50_s']}s "
              f"p95={result['p95_s']}s, expected terms {result['expected_terms_pass']}/{len(CASES)}, "
              f"auto-flagged {result['flagged_by_checks']}")
    print(f"Details: {REPORT}. Human bilingual review is still required.")
    return int(any(result["n"] != len(CASES) for result in results))


async def main(argv: list[str] | None = None) -> int:
    parser = provider_parser(__doc__)
    parser.add_argument("models", nargs="*", help="Candidate model IDs (default: selected translation model)")
    return await run_check(parser, evaluate, argv)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
