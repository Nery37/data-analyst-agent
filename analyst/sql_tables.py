"""Real tables a query reads (CTE names excluded), via sqlglot. Shared by the evals and the SQL guard."""
from __future__ import annotations

import sqlglot
from sqlglot import exp


def tables_in(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    return {t.name for t in tree.find_all(exp.Table) if t.name not in ctes}
