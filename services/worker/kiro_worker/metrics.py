"""Append-only timing metrics (no transcript text, no audio). Used for measured p50/p95 latency reports."""

from __future__ import annotations

import json
import time

from kiro_api.config import ROOT

PATH = ROOT / ".data" / "metrics.jsonl"


def record(kind: str, data: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with PATH.open("a") as f:
        f.write(json.dumps({"kind": kind, "at": time.time(), **data}) + "\n")


def summary(kind: str = "caption_latency") -> dict:
    if not PATH.exists():
        return {"samples": 0}
    rows = [json.loads(line) for line in PATH.read_text().splitlines() if line.strip()]
    rows = [r for r in rows if r.get("kind") == kind]
    out: dict = {"samples": len(rows)}
    for field in ("speech_end_to_final_s", "speech_end_to_translation_s"):
        vals = sorted(r[field] for r in rows if field in r)
        if vals:
            out[field] = {"p50": vals[len(vals) // 2], "p95": vals[min(len(vals) - 1, int(len(vals) * 0.95))],
                          "max": vals[-1]}
    return out


if __name__ == "__main__":
    print(json.dumps(summary(), indent=2))
