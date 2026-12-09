"""Build the Pagare database: schema -> deterministic rows (COPY) -> read-only role for the agent.

    python -m analyst.datagen.load                 # 200k transactions (the eval database)
    python -m analyst.datagen.load --transactions 20000   # CI

Connects as the owner (DATABASE_URL). The agent never does: it uses ANALYST_DATABASE_URL (role analyst_ro).
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import psycopg
from psycopg import sql

from analyst.config import load_config
from analyst.datagen.generate import TABLE_ORDER, generate

SCHEMA = Path(__file__).with_name("schema.sql")
RO_ROLE = "analyst_ro"
# PII: the read-only role cannot read these columns at all (defense in depth under the SQL guard)
PII_COLUMNS = {"customers": {"full_name", "email", "cpf", "phone", "birth_date"}}


def create_readonly_role(conn: psycopg.Connection, password: str, timeout_ms: int) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (RO_ROLE,)).fetchone()
    role = sql.Identifier(RO_ROLE)
    verb = "ALTER" if exists else "CREATE"
    conn.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
    db = conn.info.dbname
    conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role))
    conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(db), role))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    for table in TABLE_ORDER:
        blocked = PII_COLUMNS.get(table)
        if not blocked:
            conn.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), role))
            continue
        cols = [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s ORDER BY ordinal_position",
            (table,))]
        allowed = [c for c in cols if c not in blocked]
        conn.execute(sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
            sql.SQL(", ").join(map(sql.Identifier, allowed)), sql.Identifier(table), role))
    # every session of the agent is read-only and time-boxed, whatever the SQL guard lets through
    conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
    conn.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(role, sql.Literal(f"{timeout_ms}ms")))


def load(dsn: str, n_transactions: int, seed: int, ro_password: str | None, timeout_ms: int) -> dict[str, int]:
    t0 = time.perf_counter()
    tables = generate(n_transactions, seed)
    counts = {}
    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute(SCHEMA.read_text(encoding="utf-8"))
        with conn.cursor() as cur:
            for name in TABLE_ORDER:
                table = tables[name]
                stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
                    sql.Identifier(name), sql.SQL(", ").join(map(sql.Identifier, table.columns)))
                with cur.copy(stmt) as copy:
                    for row in table.rows:
                        copy.write_row(row)
                counts[name] = len(table.rows)
        if ro_password:
            create_readonly_role(conn, ro_password, timeout_ms)
        conn.commit()
        conn.autocommit = True
        conn.execute("ANALYZE")
    print(f"loaded in {time.perf_counter() - t0:.1f}s: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return counts


def main() -> None:
    cfg = load_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--transactions", type=int, default=cfg["data"]["transactions"])
    ap.add_argument("--seed", type=int, default=cfg["data"]["seed"])
    args = ap.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL is not set (see .env.example)")
    ro = os.environ.get("ANALYST_RO_PASSWORD")
    if not ro:
        print("ANALYST_RO_PASSWORD not set: skipping the read-only role")
    load(dsn, args.transactions, args.seed, ro, cfg["sql"]["statement_timeout_ms"])


if __name__ == "__main__":
    main()
