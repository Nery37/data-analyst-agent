"""One analyst for every door (API, n8n, evals): the compiled graph with a persistent checkpointer and store.

    ask(question, thread_id)       -> answered | clarify | refused | chat | failed | needs_approval
    resume(thread_id, approve)     -> continues a graph stopped at interrupt()
    feedback(thread_id, good)      -> a correct answer's (question, SQL) goes to long-term memory (Store)
"""
from __future__ import annotations

import sqlite3
import threading
from functools import lru_cache
from typing import Any

from langgraph.types import Command

from analyst.agent import build_graph, real_deps, remember
from analyst.budget import BudgetTracker
from analyst.config import state_dir

_lock = threading.Lock()


@lru_cache
def graph(memory: bool = True):
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.store.sqlite import SqliteStore
    folder = state_dir()
    saver = SqliteSaver(sqlite3.connect(folder / "checkpoints.sqlite", check_same_thread=False))
    store = None
    if memory:
        store = SqliteStore(sqlite3.connect(folder / "memory.sqlite", check_same_thread=False, isolation_level=None))
        store.setup()
    return build_graph(real_deps(), checkpointer=saver, store=store)


def _config(thread_id: str, budget: BudgetTracker | None) -> dict:
    return {"configurable": {"thread_id": thread_id, "budget": budget}, "run_name": "analyst"}


def _render(state: dict, chart: bool = True) -> dict[str, Any]:
    if state.get("__interrupt__"):
        payload = state["__interrupt__"][0].value
        return {"status": "needs_approval", "reply": "This query is expensive. Approve running it?",
                "sql": payload.get("sql"), "cost": payload.get("cost"), "reasons": payload.get("reasons", [])}
    out = {"status": state.get("status"), "reply": state.get("reply"), "sql": state.get("sql"),
           "columns": state.get("columns", []), "rows": state.get("rows", [])[:50], "chart_id": None}
    if chart and state.get("chart") and state.get("rows"):
        from analyst.charts import render_png
        out["chart_id"] = render_png(state["chart"], [tuple(r) for r in state["rows"]])
    return out


def ask(question: str, thread_id: str, budget: BudgetTracker | None = None, memory: bool = True,
        chart: bool = True) -> dict[str, Any]:
    state = graph(memory).invoke({"question": question}, _config(thread_id, budget))
    return _render(state, chart)


def resume(thread_id: str, approve: bool, budget: BudgetTracker | None = None) -> dict[str, Any]:
    g = graph(True)
    snap = g.get_state(_config(thread_id, None))
    if not snap.next:
        return {"status": "nothing_pending", "reply": "There is no query waiting for approval."}
    state = g.invoke(Command(resume={"approve": approve}), _config(thread_id, budget))
    return _render(state)


def feedback(thread_id: str, good: bool) -> dict[str, Any]:
    """Only an explicit 'correct' from a person writes to memory: a wrong SQL remembered is a wrong answer
    repeated forever (the incident-investigator measured memory hurting when it learned unchecked)."""
    g = graph(True)
    values = g.get_state(_config(thread_id, None)).values
    if not good or values.get("status") != "answered" or not values.get("sql"):
        return {"stored": False}
    with _lock:
        remember(g.store, values["standalone"], values["sql"])
    return {"stored": True}
