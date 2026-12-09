"""Output check: every number in the answer must come from the query result (or the question).

The LLM writes the sentence; the code checks the numbers. A model that "rounds" 6.36% to 7% or invents a total
is caught here, like the investigator's citation check. Formatting is forgiving (BR and EN separators, %, "mil",
"milhões", "million"); the value is not.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal

NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s*(%|mil\b|milh(?:ão|ões|ao|oes)\b|"
                 r"million\b|bilh(?:ão|ões|ao|oes)\b|billion\b|k\b)?", re.IGNORECASE)
SCALE = {"mil": 1e3, "k": 1e3, "milhão": 1e6, "milhões": 1e6, "milhao": 1e6, "milhoes": 1e6, "million": 1e6,
         "bilhão": 1e9, "bilhões": 1e9, "bilhao": 1e9, "bilhoes": 1e9, "billion": 1e9}


def _readings(token: str) -> list[tuple[float, int]]:
    """(value, decimals shown) for each plausible reading of a formatted number."""
    out = []
    for dec, thou in ((",", "."), (".", ",")):
        t = token.replace(thou, "") if token.count(thou) and (token.count(thou) > 1 or dec in token
                                                              or len(token.split(thou)[-1]) == 3) else token
        if t.count(dec) > 1:
            continue
        decimals = len(t.split(dec)[1]) if dec in t else 0
        try:
            out.append((float(t.replace(dec, ".")), decimals))
        except ValueError:
            pass
    return out or [(float(re.sub(r"[.,]", "", token)), 0)]


def allowed_values(rows: list[tuple], question: str = "") -> list[float]:
    vals: list[float] = []
    for r in rows:
        for v in r:
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, int | float | Decimal):
                f = float(v)
                vals += [f, f * 100, f / 100]          # rate shown as %, cents shown as reais
            elif isinstance(v, dt.datetime | dt.date):
                vals += [v.year, v.month, v.day] + ([v.hour] if isinstance(v, dt.datetime) else [])
    vals += [float(x) for x in re.findall(r"\d+", question)]
    vals += [float(len(rows))]
    return vals


def unsupported_numbers(answer: str, rows: list[tuple], question: str = "") -> list[str]:
    allowed = allowed_values(rows, question)
    bad = []
    for m in NUM.finditer(answer):
        token, unit = m.group(1), (m.group(2) or "").lower()
        if re.fullmatch(r"20\d\d", token):                    # years are context, not results
            continue
        ok = False
        for value, decimals in _readings(token):
            scale = SCALE.get(unit, 1.0)
            v = value * scale
            tol = 0.5 * 10 ** (-decimals) * scale              # what the shown precision can hide
            # a % needs no special case: allowed_values already holds every fraction x100
            if any(abs(v - a) <= tol + 1e-9 or math.isclose(v, a, rel_tol=1e-3) for a in allowed):
                ok = True
                break
        if not ok:
            bad.append(m.group(0).strip())
    return bad
