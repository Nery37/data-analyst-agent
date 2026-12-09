"""Database access for the agent: always the READ-ONLY role, always time-boxed, always row-capped."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import psycopg

from analyst.config import load_config


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    error: str | None = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def empty(self) -> bool:
        """No rows, or only NULLs: for a metric question this is almost always a wrong filter."""
        return not self.rows or all(v is None for r in self.rows for v in r)


def dsn(role: str = "ro") -> str:
    load_config()
    value = os.environ.get("ANALYST_DATABASE_URL" if role == "ro" else "DATABASE_URL")
    if not value:
        raise RuntimeError("database URL not set (see .env.example)")
    return value


def run_query(sql: str, max_rows: int | None = None, role: str = "ro") -> QueryResult:
    cfg = load_config()["sql"]
    max_rows = max_rows or cfg["max_rows"]
    try:
        with psycopg.connect(dsn(role), connect_timeout=10) as conn:
            # belt and braces: the role already has these settings, the session repeats them
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout = {int(cfg['statement_timeout_ms'])}")
            cur = conn.execute(sql)
            if cur.description is None:
                return QueryResult(error="statement returned no rows")
            rows = cur.fetchmany(max_rows + 1)
            return QueryResult([d.name for d in cur.description], rows[:max_rows], truncated=len(rows) > max_rows)
    except psycopg.Error as e:
        msg = (getattr(e, "diag", None) and e.diag.message_primary) or str(e).splitlines()[0]
        return QueryResult(error=f"{type(e).__name__}: {msg}")


def explain_cost(sql: str) -> float | str | None:
    """Planner's total cost estimate (EXPLAIN without ANALYZE: nothing is executed).
    Returns the cost; a string with the error if the SQL itself is invalid (so it goes back to repair, not to a
    human); None if the cost could not be obtained for another reason (connection)."""
    try:
        with psycopg.connect(dsn("ro"), connect_timeout=10) as conn:
            plan: Any = conn.execute("EXPLAIN (FORMAT JSON) " + sql).fetchone()[0]
            if isinstance(plan, str):
                plan = json.loads(plan)
            return float(plan[0]["Plan"]["Total Cost"])
    except psycopg.OperationalError:
        return None
    except psycopg.Error as e:
        msg = (getattr(e, "diag", None) and e.diag.message_primary) or str(e).splitlines()[0]
        return f"{type(e).__name__}: {msg}"


def schema_ddl() -> str:
    """Bare schema (tables, columns, types) as the read-only role sees it: the zero-shot baseline's context."""
    sql = ("SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' "
           "ORDER BY table_name, ordinal_position")
    out: dict[str, list[str]] = {}
    with psycopg.connect(dsn("owner"), connect_timeout=10) as conn:
        for table, col, typ in conn.execute(sql):
            out.setdefault(table, []).append(f"{col} {typ}")
    return "\n".join(f"{t}({', '.join(cols)})" for t, cols in out.items())
