"""Schema RAG: pick only the tables, columns and business rules a question needs from data/dictionary.yaml.

Hybrid search (dense bge-small + BM25, fused with RRF), all local (fastembed, ONNX on CPU): no API cost.
Retrieved tables are closed under their join parents (chargebacks -> transactions -> merchants), because
a table without the table it joins through is useless for SQL.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import yaml

from analyst.config import DATA, ROOT

DENSE, SPARSE = "BAAI/bge-small-en-v1.5", "Qdrant/bm25"
JOIN_PARENTS = {"transactions": ["merchants", "acquirers"], "transaction_fees": ["transactions"],
                "refunds": ["transactions"], "chargebacks": ["transactions"], "fraud_alerts": ["transactions"],
                "payouts": ["merchants"], "cards": ["customers"]}
GLOBAL_RULES = ["local_time", "money", "exclude_test", "pii", "ambiguous_terms", "sql_style"]


@lru_cache
def dictionary() -> dict:
    return yaml.safe_load((DATA / "dictionary.yaml").read_text(encoding="utf-8"))


def table_doc(name: str) -> str:
    t = dictionary()["tables"][name]
    cols = "\n".join(f"  - {c}: {d}" for c, d in t["columns"].items())
    kw = f" (keywords: {t['keywords']})" if t.get("keywords") else ""
    return f"TABLE {name}: {t['description']}{kw}\n{cols}"


def rule_doc(rule: dict) -> str:
    out = f"RULE {rule['name']}: {rule['definition'].strip()}"
    if rule.get("sql"):
        out += f"\n  SQL: {rule['sql']}"
    return out


@lru_cache
def _encoders():
    from fastembed import SparseTextEmbedding, TextEmbedding
    cache = str(ROOT / ".models")
    return TextEmbedding(DENSE, cache_dir=cache), SparseTextEmbedding(SPARSE, cache_dir=cache)


class HybridIndex:
    """Tiny in-memory hybrid index: fine for dozens of docs (a dictionary, a few-shot pool)."""

    def __init__(self, keys: list[str], texts: list[str]):
        dense, sparse = _encoders()
        self.keys = keys
        self.dense = np.array(list(dense.embed(texts)))
        self.sparse = [dict(zip(e.indices.tolist(), e.values.tolist(), strict=True)) for e in sparse.embed(texts)]

    def search(self, query: str, k: int, rrf_k: int = 60) -> list[str]:
        dense, sparse = _encoders()
        q = np.array(list(dense.query_embed([query]))[0])
        d_scores = self.dense @ q
        qs = list(sparse.query_embed([query]))[0]
        qmap = dict(zip(qs.indices.tolist(), qs.values.tolist(), strict=True))
        s_scores = np.array([sum(v * doc.get(i, 0.0) for i, v in qmap.items()) for doc in self.sparse])
        fused = np.zeros(len(self.keys))
        for scores in (d_scores, s_scores):
            for rank, idx in enumerate(np.argsort(-scores)):
                fused[idx] += 1.0 / (rrf_k + rank + 1)
        return [self.keys[i] for i in np.argsort(-fused)[:k]]


@lru_cache
def table_index() -> HybridIndex:
    names = list(dictionary()["tables"])
    return HybridIndex(names, [table_doc(n) for n in names])


@lru_cache
def rule_index() -> HybridIndex:
    rules = [r for r in dictionary()["rules"] if r["id"] not in GLOBAL_RULES]
    return HybridIndex([r["id"] for r in rules],
                       [f"{r['name']} ({', '.join(r['aliases'])}): {r['definition']}" for r in rules])


def close_joins(tables: list[str]) -> list[str]:
    out, stack = [], list(tables)
    while stack:
        t = stack.pop(0)
        if t not in out:
            out.append(t)
            stack.extend(JOIN_PARENTS.get(t, []))
    return out


@dataclass
class SchemaContext:
    tables: list[str]
    rules: list[str]

    def render(self, with_rules: bool) -> str:
        text = "\n\n".join(table_doc(t) for t in self.tables)
        if with_rules:
            by_id = {r["id"]: r for r in dictionary()["rules"]}
            text += "\n\nBUSINESS RULES (mandatory):\n" + "\n".join(rule_doc(by_id[r]) for r in self.rules)
        return text


def retrieve(question: str, k_tables: int = 2, k_rules: int = 3) -> SchemaContext:
    found = rule_index().search(question, k_rules)
    by_id = {r["id"]: r for r in dictionary()["rules"]}
    metric_tables = [t for r in found for t in by_id[r].get("tables", [])][:2]   # tables of the top metric rule
    tables = close_joins(table_index().search(question, k_tables) + metric_tables)
    rules = GLOBAL_RULES + found
    return SchemaContext(tables, rules)


def full_context() -> str:
    """Every table with descriptions and every rule (what you would paste without retrieval)."""
    ctx = SchemaContext(list(dictionary()["tables"]), [r["id"] for r in dictionary()["rules"]])
    return ctx.render(with_rules=True)
