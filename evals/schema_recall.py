"""Schema RAG recall: for each golden question, are all the tables its reference SQL uses in the retrieved set?

    python -m evals.schema_recall [--k 3]

No LLM, no cost. If a table is missing, the generator cannot write the right SQL, whatever the model.
"""
from __future__ import annotations

import argparse
import json

from analyst.config import ROOT
from analyst.datagen.golden import build
from analyst.schema_rag import retrieve
from analyst.sql_tables import tables_in


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()
    items = [i for i in build() if i["kind"] == "answer"]
    hits, sizes, misses = 0, [], []
    for i in items:
        need = tables_in(i["sql"])
        got = retrieve(i["question"], k_tables=args.k).tables
        sizes.append(len(got))
        if need <= set(got):
            hits += 1
        else:
            misses.append({"id": i["id"], "missing": sorted(need - set(got))})
    out = {"k_tables": args.k, "questions": len(items), "recall": round(hits / len(items), 4),
           "avg_tables": round(sum(sizes) / len(sizes), 2), "total_tables": 10, "misses": misses}
    path = ROOT / "evals" / "results" / f"schema_recall_k{args.k}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"k={args.k}: recall {out['recall']:.1%} ({hits}/{len(items)}), avg {out['avg_tables']} of 10 tables")
    for m in misses:
        print("  miss", m["id"], m["missing"])


if __name__ == "__main__":
    main()
