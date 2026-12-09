"""Text-to-SQL ablation: execution accuracy of each context variant on the TEST split.

    python -m evals.run_sql --variants a_zero_shot,e_repair --limit 10
    python -m evals.run_sql                     # all variants, all test questions with SQL

The reference SQL is run once (read-only role) and its rows are the answer key. A prediction is correct when
analyst.compare.results_match says the rows carry the same answer. Evals are not traced unless EVAL_TRACING=1.
"""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from analyst.budget import BudgetTracker
from analyst.compare import results_match
from analyst.config import load_config
from analyst.datagen.golden import load_golden
from analyst.db import run_query
from analyst.sqlgen import VARIANTS, generate
from evals.common import p50, pct, save

TAGS = ["local_time", "exclude_test", "money", "tpv", "chargeback_rate", "window"]


def evaluate(items, variant, workers, budget_usd):
    budget = BudgetTracker.from_config(f"eval_sql:{variant}", run_limit=budget_usd)

    def one(item):
        try:
            g = generate(item["question"], variant, budget)
            ok = bool(g.result and g.result.ok and results_match(g.result.rows, item["_gold"]))
            return {"id": item["id"], "tags": item["tags"], "lang": item["lang"], "sql": g.sql,
                    "executed": bool(g.result and g.result.ok), "correct": ok, "attempts": g.attempts,
                    "seconds": round(g.seconds, 2), "error": g.result.error if g.result else None,
                    "repaired": g.attempts > 1}
        except Exception as e:  # budget or API failure: count as wrong, keep going
            return {"id": item["id"], "tags": item["tags"], "lang": item["lang"], "sql": None, "executed": False,
                    "correct": False, "attempts": 0, "seconds": 0.0, "error": f"{type(e).__name__}: {e}"}

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, items))
    return rows, budget.spent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default=",".join(VARIANTS))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--budget", type=float, default=0.4, help="USD cap per variant")
    ap.add_argument("--name", default="sql_ablation")
    args = ap.parse_args()
    load_config()
    if os.environ.get("EVAL_TRACING") != "1":
        os.environ["LANGSMITH_TRACING"] = "false"

    items = [i for i in load_golden("test") if i["kind"] == "answer"][: args.limit or None]
    for i in items:
        gold = run_query(i["sql"])
        assert gold.ok, (i["id"], gold.error)
        i["_gold"] = gold.rows

    summary, details = {}, {}
    for v in args.variants.split(","):
        rows, cost = evaluate(items, v, args.workers, args.budget)
        n = len(rows)
        k = sum(r["correct"] for r in rows)
        by_tag = {}
        for tag in TAGS:
            sub = [r for r in rows if tag in r["tags"]]
            if sub:
                by_tag[tag] = (sum(r["correct"] for r in sub), len(sub))
        by_lang = defaultdict(lambda: [0, 0])
        for r in rows:
            by_lang[r["lang"]][0] += r["correct"]
            by_lang[r["lang"]][1] += 1
        summary[v] = {"n": n, "correct": k, "accuracy": round(k / n, 4) if n else 0,
                      "executed": sum(r["executed"] for r in rows), "cost_usd": round(cost, 4),
                      "p50_seconds": p50([r["seconds"] for r in rows]),
                      "repaired_ok": sum(r.get("repaired", False) and r["correct"] for r in rows),
                      "by_tag": by_tag, "by_lang": dict(by_lang)}
        details[v] = rows
        print(f"{v:14s} EA {pct(k, n):22s} executed {summary[v]['executed']}/{n}  ${cost:.4f}  "
              f"p50 {summary[v]['p50_seconds']:.1f}s")

    md = ["# Text-to-SQL ablation (test split, execution accuracy, 95% Wilson CI)\n",
          f"{len(items)} questions with reference SQL, model `{load_config()['models']['main']}`.\n",
          "| Variant | Execution accuracy | Ran without error | Cost (USD) | p50 latency |",
          "|---|---|---|---|---|"]
    for v, s in summary.items():
        md.append(f"| {v} | {pct(s['correct'], s['n'])} | {s['executed']}/{s['n']} | {s['cost_usd']:.4f} | "
                  f"{s['p50_seconds']:.1f}s |")
    md += ["\n## Accuracy by trap (tag)\n", "| Variant | " + " | ".join(TAGS) + " |",
           "|---|" + "---|" * len(TAGS)]
    for v, s in summary.items():
        cells = [f"{s['by_tag'][t][0]}/{s['by_tag'][t][1]}" if t in s["by_tag"] else "-" for t in TAGS]
        md.append(f"| {v} | " + " | ".join(cells) + " |")
    path = save(args.name, {"summary": summary, "details": details}, "\n".join(md) + "\n")
    print("wrote", path)


if __name__ == "__main__":
    main()
