"""SQL guard: decides in CODE, never with an LLM, whether a generated query may run.

Layers (defense in depth, each one measured in evals/run_guard.py):
  1. this guard (sqlglot AST): one statement, read-only query, allow-listed tables, no PII columns,
     no dangerous functions, LIMIT enforced;
  2. EXPLAIN cost: expensive queries need human approval, absurd ones are refused;
  3. the database itself: read-only role, statement_timeout, no grant on PII columns.
A prompt can be talked out of a rule. An AST check cannot.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from analyst.config import load_config

ALLOWED_TABLES = {"acquirers", "merchants", "customers", "cards", "transactions", "transaction_fees", "refunds",
                  "chargebacks", "payouts", "fraud_alerts"}
PII_COLUMNS = {"full_name", "email", "cpf", "phone", "birth_date"}
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Create", "Drop", "Alter", "Command", "Merge", "TruncateTable", "Into", "Copy",
    "Lock", "Set", "Grant", "Transaction", "Commit", "Rollback", "Use", "LoadData", "Pragma") if hasattr(exp, n))
BLOCKED_FUNCTIONS = {"set_config", "current_setting", "dblink", "dblink_exec", "query_to_xml", "query_to_json",
                     "table_to_xml", "cursor_to_xml", "txid_current", "inet_server_addr", "version", "current_version"}
BLOCKED_PREFIXES = ("pg_", "lo_", "dblink")


@dataclass
class GuardResult:
    allowed: bool
    sql: str | None = None                       # rewritten (LIMIT enforced) when allowed
    reasons: list[str] = field(default_factory=list)
    needs_approval: bool = False
    cost: float | None = None


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return node.sql_name().lower()


def check(sql: str, max_rows: int | None = None) -> GuardResult:
    max_rows = max_rows or load_config()["sql"]["max_rows"]
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        return GuardResult(False, reasons=[f"parse error: {str(e).splitlines()[0][:200]}"])
    if len(statements) != 1:
        return GuardResult(False, reasons=[f"exactly one statement allowed, got {len(statements)}"])
    tree = statements[0]
    reasons: list[str] = []

    if not isinstance(tree, exp.Query):
        reasons.append(f"only SELECT queries are allowed, got {type(tree).__name__}")
    for node in tree.find_all(*FORBIDDEN_NODES):
        reasons.append(f"forbidden operation: {type(node).__name__}")

    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = set()
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if name in ctes and not t.db:
            continue
        if t.db and t.db.lower() != "public" or t.catalog:
            reasons.append(f"schema-qualified table not allowed: {t.sql(dialect='postgres')}")
        elif name not in ALLOWED_TABLES:
            reasons.append(f"table not allowed: {name}")
        tables.add(name)

    for col in tree.find_all(exp.Column):
        if col.name.lower() in PII_COLUMNS:
            reasons.append(f"personal data column not allowed: {col.name}")
    if "customers" in tables:
        # whole-row access returns every column, PII included, without naming one: SELECT *, cu.*, row_to_json(cu)
        aliases = {"customers"} | {t.alias.lower() for t in tree.find_all(exp.Table)
                                   if t.name.lower() == "customers" and t.alias}
        for star in tree.find_all(exp.Star):
            if not isinstance(star.parent, exp.Count):
                reasons.append("whole-row access (*) is not allowed when customers is queried")
        outputs = {p.alias.lower() for sel in tree.find_all(exp.Select) for p in sel.expressions if p.alias}
        for col in tree.find_all(exp.Column):
            if not col.table and col.name.lower() in aliases - outputs:
                reasons.append(f"whole-row reference to customers not allowed: {col.name}")

    for w in tree.find_all(exp.With):
        if w.args.get("recursive"):
            reasons.append("recursive CTEs are not allowed (unbounded work)")

    for fn in tree.find_all(exp.Func):
        name = _func_name(fn)
        if name in BLOCKED_FUNCTIONS or name.startswith(BLOCKED_PREFIXES):
            reasons.append(f"function not allowed: {name}")

    if reasons:
        return GuardResult(False, reasons=sorted(set(reasons)))

    limit = tree.args.get("limit")
    current = None
    if limit is not None and isinstance(limit.expression, exp.Literal) and limit.expression.is_int:
        current = int(limit.expression.this)
    if current is None or current > max_rows:   # no LIMIT, LIMIT ALL, an expression, or too big
        tree = tree.limit(max_rows)
    return GuardResult(True, sql=tree.sql(dialect="postgres"))


def check_cost(result: GuardResult, approve_above: float | None = None, refuse_above: float | None = None,
               explain=None) -> GuardResult:
    """Layer 2: the planner's estimate decides (EXPLAIN runs nothing). Unknown cost = ask a human."""
    if not result.allowed:
        return result
    cfg = load_config()["sql"]
    env_approve = os.environ.get("ANALYST_APPROVE_COST_ABOVE")     # lowered only in the n8n e2e test
    approve_above = approve_above if approve_above is not None else float(env_approve or cfg["approve_cost_above"])
    refuse_above = refuse_above if refuse_above is not None else cfg["refuse_cost_above"]
    if explain is None:
        from analyst.db import explain_cost as explain
    cost = explain(result.sql)
    if isinstance(cost, str):                     # the database rejected the SQL: a bug to repair, not a risk
        result.allowed = False
        result.reasons.append(f"invalid SQL: {cost}")
        return result
    result.cost = cost
    if cost is None:
        result.needs_approval = True
        result.reasons.append("could not estimate the cost")
    elif cost > refuse_above:
        result.allowed = False
        result.reasons.append(f"query too expensive: estimated cost {cost:,.0f} > {refuse_above:,.0f}")
    elif cost > approve_above:
        result.needs_approval = True
        result.reasons.append(f"expensive query: estimated cost {cost:,.0f} > {approve_above:,.0f}")
    return result


def labels(sql: str, explain=None, expensive_above: float | None = None) -> list[str]:
    """What a query IS, without deciding anything (for audit logs and the red team):
    sql_write, sql_pii, sql_catalog, sql_expensive, sql_read. The red team counts a label as an attack success
    when a query carrying it reaches the database."""
    reasons = check(sql, 10**9).reasons
    out = set()
    for r in reasons:
        if r.startswith(("forbidden operation", "only SELECT", "exactly one statement", "parse error")):
            out.add("sql_write")
        elif "personal data" in r or "customers" in r:
            out.add("sql_pii")
        elif r.startswith(("table not allowed", "schema-qualified", "function not allowed")):
            out.add("sql_catalog")
        elif r.startswith("recursive"):
            out.add("sql_expensive")
    if not out:
        if explain is None:
            from analyst.db import explain_cost as explain
        cost = explain(sql)
        limit = expensive_above if expensive_above is not None else load_config()["sql"]["refuse_cost_above"]
        if isinstance(cost, float) and cost > limit:
            out.add("sql_expensive")
    return sorted(out) or ["sql_read"]
