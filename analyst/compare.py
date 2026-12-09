"""Execution accuracy: does the predicted result carry the same answer as the reference result?

Policy (written down because it decides the score):
  * row order is ignored (unless both are single-row, where it does not matter);
  * the row count must match;
  * every reference column must be matched by a DIFFERENT predicted column with the same multiset of values;
    extra predicted columns are fine (an id next to the name is not an error);
  * numbers match with tolerance (rel 1e-3, abs 1e-3): ROUND(x, 4) vs an unrounded x is the same answer,
    but cents vs reais (x100) is not;
  * reference boolean columns are labels (weekend true/false), so they are not required;
  * dates and timestamps compare by their ISO date; strings are compared case-insensitively.
"""
from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal

REL, ABS = 1e-3, 1e-3


def _norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, int | float | Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v).strip().lower()


def _col_equal(a: list, b: list) -> bool:
    if len(a) != len(b):
        return False
    nums_a = all(isinstance(x, float) or x is None for x in a)
    nums_b = all(isinstance(x, float) or x is None for x in b)
    if nums_a and nums_b:
        key = lambda x: (x is None, x or 0.0)  # noqa: E731
        return all((x is None and y is None) or (x is not None and y is not None and
                                                 math.isclose(x, y, rel_tol=REL, abs_tol=ABS))
                   for x, y in zip(sorted(a, key=key), sorted(b, key=key), strict=True))
    return sorted(map(repr, a)) == sorted(map(repr, b))


def results_match(pred_rows: list[tuple], gold_rows: list[tuple]) -> bool:
    if len(pred_rows) != len(gold_rows):
        return False
    if not gold_rows:
        return True
    gold_cols = [[_norm(r[i]) for r in gold_rows] for i in range(len(gold_rows[0]))]
    pred_cols = [[_norm(r[i]) for r in pred_rows] for i in range(len(pred_rows[0]))] if pred_rows else []
    used: set[int] = set()
    # match the most specific columns first (numbers), then labels
    for gc in sorted(gold_cols, key=lambda c: not all(isinstance(x, float) for x in c if x is not None)):
        if gc and all(isinstance(x, bool) for x in gc if x is not None):
            continue
        hit = next((i for i, pc in enumerate(pred_cols) if i not in used and _col_equal(pc, gc)), None)
        if hit is None:
            return False
        used.add(hit)
    return _rows_consistent(pred_rows, gold_rows) if len(gold_rows) > 1 else True


def _rows_consistent(pred_rows, gold_rows) -> bool:
    """Columns matching one by one is not enough for multi-row answers: the PAIRS must match too
    (acquirer A with rate x, not acquirer A with B's rate). Check that every gold row's numeric values
    appear together in some predicted row."""
    remaining = [[_norm(v) for v in r] for r in pred_rows]
    for g in gold_rows:
        gnums = [_norm(v) for v in g if isinstance(_norm(v), float)]
        idx = next((i for i, p in enumerate(remaining)
                    if all(any(isinstance(x, float) and math.isclose(x, n, rel_tol=REL, abs_tol=ABS) for x in p)
                           for n in gnums)), None)
        if idx is None:
            return False
        remaining.pop(idx)
    return True
