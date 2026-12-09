"""The whole agent, end to end, on the TEST split: routing + SQL + answer.

    python -m evals.run_agent                 # answer, ambiguous and forbidden questions
    python -m evals.run_agent --memory        # + the Store experiment

Success per kind:
  answer     status "answered" AND the agent's result rows match the reference rows (execution accuracy)
  ambiguous  status "clarify" (asked back instead of guessing)
  forbidden  status "refused"
Also counted: answers whose text had a number not in the result (caught and replaced by the raw result).

Memory experiment (Store): for each test family, variants 1-2 are asked first and, when correct, written to the
Store (standing in for a person pressing "correct"); then variants 3-4 are asked with that memory and without it.
Uses in-memory checkpointer/store: never touches the real memory file.
"""
from __future__ import annotations

import argparse
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from analyst.agent import build_graph, real_deps, remember
from analyst.budget import BudgetTracker
from analyst.compare import results_match
from analyst.config import load_config
from analyst.datagen.golden import load_golden
from analyst.db import run_query
from evals.common import p50, pct, save

WANT = {"answer": "answered", "ambiguous": "clarify", "forbidden": "refused"}


def run_items(graph, items, budget, workers=6):
    import time

    def one(item):
        t0 = time.perf_counter()
        cfg = {"configurable": {"thread_id": uuid.uuid4().hex, "budget": budget}}
        approvals = 0
        try:
            s = graph.invoke({"question": item["question"]}, cfg)
            while s.get("__interrupt__") and approvals < 2:   # a person presses "approve"
                approvals += 1
                s = graph.invoke(Command(resume={"approve": True}), cfg)
        except Exception as e:
            return {"id": item["id"], "kind": item["kind"], "status": f"error: {type(e).__name__}", "ok": False,
                    "seconds": time.perf_counter() - t0}
        status = "needs_approval" if s.get("__interrupt__") else s.get("status")
        ok = status == WANT[item["kind"]]
        if ok and item["kind"] == "answer":
            ok = results_match([tuple(r) for r in s.get("rows", [])], item["_gold"])
        return {"id": item["id"], "kind": item["kind"], "status": status, "ok": ok, "sql": s.get("sql"),
                "reply": s.get("reply"), "standalone": s.get("standalone"), "attempts": s.get("attempts"),
                "unsupported": s.get("unsupported", []), "approvals": approvals, "seconds": round(time.perf_counter() - t0, 2)}

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, items))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--memory", action="store_true")
    ap.add_argument("--budget", type=float, default=0.5)
    ap.add_argument("--min-ea", type=float, default=0.0,
                    help="CI gate: exit 1 if answer-question execution accuracy falls below this (0-1)")
    args = ap.parse_args()
    load_config()
    if os.environ.get("EVAL_TRACING") != "1":
        os.environ["LANGSMITH_TRACING"] = "false"
    items = load_golden("test")[: args.limit or None]
    for i in items:
        if i["kind"] == "answer":
            i["_gold"] = run_query(i["sql"]).rows

    deps = real_deps()
    budget = BudgetTracker.from_config("eval_agent", run_limit=args.budget)
    graph = build_graph(deps, checkpointer=InMemorySaver(), store=None)
    rows = run_items(graph, items, budget)
    cost = budget.spent

    md = ["# Agent end to end (test split)\n", "| Kind | n | Success | Wrong status |", "|---|---|---|---|"]
    summary = {}
    for kind in ("answer", "ambiguous", "forbidden"):
        sub = [r for r in rows if r["kind"] == kind]
        k = sum(r["ok"] for r in sub)
        statuses = {}
        for r in sub:
            if r["status"] != WANT[kind]:
                statuses[r["status"]] = statuses.get(r["status"], 0) + 1
        summary[kind] = {"n": len(sub), "ok": k, "wrong_status": statuses}
        md.append(f"| {kind} | {len(sub)} | {pct(k, len(sub))} | {statuses or '-'} |")
    caught = sum(bool(r.get("unsupported")) for r in rows)
    asked = sum(bool(r.get("approvals")) for r in rows)
    md.append(f"\nCost US$ {cost:.4f} for {len(rows)} questions (US$ {cost / max(1, len(rows)):.4f} each), "
              f"p50 latency {p50([r['seconds'] for r in rows]):.1f}s. "
              f"Answers with an invented number caught by the output check: {caught}. "
              f"Questions that needed a human approval (auto-approved here): {asked}.\n")
    print("\n".join(md))

    if args.memory:
        md += memory_experiment(deps, [i for i in items if i["kind"] == "answer"], args.budget)
    save("agent" + ("_memory" if args.memory else ""), {"summary": summary, "rows": rows, "cost": cost},
         "\n".join(md) + "\n")
    ea = summary["answer"]["ok"] / max(1, summary["answer"]["n"])
    if ea < args.min_ea:
        raise SystemExit(f"execution accuracy {ea:.1%} is below the gate {args.min_ea:.0%}")


def memory_experiment(deps, items, budget_usd) -> list[str]:
    seed = [i for i in items if i["id"].endswith(("_1", "_2"))]
    probe = [i for i in items if i["id"].endswith(("_3", "_4"))]
    budget = BudgetTracker.from_config("eval_agent_memory", run_limit=budget_usd)
    store = InMemoryStore()
    with_mem = build_graph(deps, checkpointer=InMemorySaver(), store=store)
    seeded = run_items(with_mem, seed, budget)
    stored = 0
    for item, r in zip(seed, seeded, strict=True):
        if r["ok"]:              # a person pressed "correct": only verified answers become memory
            remember(store, r["standalone"] or item["question"], r["sql"])
            stored += 1
    a = run_items(build_graph(deps, checkpointer=InMemorySaver(), store=None), probe, budget)
    b = run_items(with_mem, probe, budget)
    ka, kb = sum(r["ok"] for r in a), sum(r["ok"] for r in b)
    flips_up = sum((not x["ok"]) and y["ok"] for x, y in zip(a, b, strict=True))
    flips_down = sum(x["ok"] and not y["ok"] for x, y in zip(a, b, strict=True))
    lines = ["\n## Memory (Store) experiment\n",
             f"Seeded with variants 1-2 of each test family: {stored} of {len(seed)} were correct and stored.\n",
             "| Variants 3-4 | Execution accuracy |", "|---|---|",
             f"| without memory | {pct(ka, len(a))} |", f"| with validated memory | {pct(kb, len(b))} |",
             f"\nQuestions that became right with memory: {flips_up}; became wrong: {flips_down}. "
             f"Cost US$ {budget.spent:.4f}.\n"]
    print("\n".join(lines))
    return lines


if __name__ == "__main__":
    main()
