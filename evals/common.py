"""Shared eval helpers: Wilson interval, percentiles, result files."""
from __future__ import annotations

import json
import math
from pathlib import Path

from analyst.config import ROOT

RESULTS = ROOT / "evals" / "results"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def pct(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k / n:.1%} [{lo:.0%}–{hi:.0%}]" if n else "n/a"


def p50(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def save(name: str, data: dict, markdown: str) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str),
                                          encoding="utf-8")
    path = RESULTS / f"{name}.md"
    path.write_text(markdown, encoding="utf-8")
    return path
