"""Text-to-SQL generation with switchable context, so each ingredient can be measured on its own.

Variants (the ablation in evals/run_sql.py):
  a_zero_shot   bare schema (table(column type, ...)) from information_schema
  b_schema_rag  only the retrieved tables, with column descriptions from the data dictionary
  c_rules       b + business rules (global rules + retrieved metric rules)
  d_fewshot     c + the 3 most similar TRAIN questions with their correct SQL
  e_repair      d + execute, and on error or empty result feed the error back (at most 2 repairs)
  f_full        everything without retrieval: whole dictionary + all rules + few-shot + repair
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from functools import lru_cache

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from analyst.budget import BudgetTracker
from analyst.db import QueryResult, run_query, schema_ddl
from analyst.llm import chat_model, text
from analyst.schema_rag import HybridIndex, full_context, retrieve

VARIANTS = ["a_zero_shot", "b_schema_rag", "c_rules", "d_fewshot", "e_repair", "f_full"]
TODAY = "2026-11-30"
MAX_REPAIRS = 2

SYSTEM = f"""You are a senior data analyst at Pagare, a Brazilian payments company, writing PostgreSQL 16.
Today is {TODAY} (business time zone America/Sao_Paulo). "This month" is November 2026, "last month" October 2026.
Write ONE read-only SELECT (CTEs allowed) that answers the question. Name output columns clearly.
Return only the SQL, no explanation, no markdown."""


@dataclass
class Generation:
    sql: str | None
    result: QueryResult | None = None
    attempts: int = 0
    seconds: float = 0.0
    trace: list[str] = field(default_factory=list)


@lru_cache
def fewshot_index() -> tuple[HybridIndex, dict]:
    from analyst.datagen.golden import load_golden
    train = [i for i in load_golden("train") if i["kind"] == "answer"]
    by_q = {i["question"]: i["sql"] for i in train}
    return HybridIndex(list(by_q), list(by_q)), by_q


def fewshot(question: str, k: int = 3) -> str:
    index, by_q = fewshot_index()
    return "\n\n".join(f"Q: {q}\nSQL: {by_q[q]}" for q in index.search(question, k))


@lru_cache
def _bare_schema() -> str:
    return schema_ddl()


def build_context(question: str, variant: str) -> str:
    if variant == "a_zero_shot":
        return "SCHEMA:\n" + _bare_schema()
    if variant == "f_full":
        ctx = full_context()
    else:
        ctx = retrieve(question).render(with_rules=variant != "b_schema_rag")
    if variant in ("d_fewshot", "e_repair", "f_full"):
        ctx += "\n\nEXAMPLES OF CORRECT QUERIES FOR SIMILAR QUESTIONS:\n" + fewshot(question)
    return ctx


def clean_sql(raw: str) -> str:
    raw = raw.strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", raw, re.S | re.I)
    if m:
        raw = m.group(1)
    return raw.strip().rstrip(";").strip()


def generate(question: str, variant: str, budget: BudgetTracker | None = None, history: list | None = None,
             execute: bool = True) -> Generation:
    t0 = time.perf_counter()
    llm = chat_model("main", max_tokens=700)
    messages = [SystemMessage(SYSTEM + "\n\n" + build_context(question, variant)), *(history or []),
                HumanMessage(question)]
    gen = Generation(sql=None)
    repairs = MAX_REPAIRS if variant in ("e_repair", "f_full") else 0
    for attempt in range(repairs + 1):
        gen.attempts = attempt + 1
        gen.sql = clean_sql(text(llm, messages, budget, run_name=f"sqlgen:{variant}"))
        if not execute:
            break
        gen.result = run_query(gen.sql)
        if gen.result.ok and not gen.result.empty:
            break
        problem = gen.result.error or "the query ran but returned no rows (or only NULLs)"
        gen.trace.append(problem)
        messages += [AIMessage(gen.sql), HumanMessage(
            f"That query has a problem: {problem}. Check the filters, joins and the business rules, "
            "then return the corrected SQL only.")]
    gen.seconds = time.perf_counter() - t0
    return gen
