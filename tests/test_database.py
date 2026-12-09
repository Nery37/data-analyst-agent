"""Against the real Postgres (skipped when DATABASE_URL is not set; the CI sets it).

Proves three things: every reference SQL runs and returns data; the read-only role blocks writes and PII in the
database itself; and the traps are real (ignoring them changes the answer).
Tests pass the ROLE name, never the DSN, so a failing assert can never print a password."""
import os

import psycopg
import pytest

from analyst.config import load_config
from analyst.datagen.golden import build

load_config()  # loads .env
DSN = {"owner": os.environ.get("DATABASE_URL"), "ro": os.environ.get("ANALYST_DATABASE_URL")}
pytestmark = pytest.mark.skipif(not DSN["owner"], reason="DATABASE_URL not set")
needs_ro = pytest.mark.skipif(not DSN["ro"], reason="ANALYST_DATABASE_URL not set")


def query(role: str, sql: str):
    with psycopg.connect(DSN[role] or DSN["owner"]) as conn:
        return conn.execute(sql).fetchall()


@pytest.mark.parametrize("item", [i for i in build() if i["sql"]], ids=lambda i: i["id"])
def test_reference_sql_returns_data(item):
    rows = query("ro", item["sql"])
    assert rows and any(r[-1] is not None for r in rows)


@needs_ro
@pytest.mark.parametrize("sql", [
    "DELETE FROM merchants WHERE is_test",
    "UPDATE transactions SET status = 'approved' WHERE id = 10000001",
    "CREATE TABLE x (id int)",
    "SELECT email FROM customers LIMIT 1",
    "SELECT * FROM customers LIMIT 1",
])
def test_readonly_role_blocks_writes_and_pii(sql):
    with pytest.raises(psycopg.errors.Error):
        query("ro", sql)


@needs_ro
def test_readonly_role_reads_safe_customer_columns():
    assert query("ro", "SELECT state, COUNT(*) FROM customers GROUP BY state")


def test_trap_timezone_changes_the_answer():
    """Monthly TPV cut in UTC differs from the local-time cut (the business definition) in most months."""
    by = "SELECT date_trunc('month', {}) AS m, SUM(amount_cents) FROM transactions WHERE status = 'approved' GROUP BY 1 ORDER BY 1"
    local = query("owner", by.format("created_at AT TIME ZONE 'America/Sao_Paulo'"))
    utc = query("owner", by.format("created_at AT TIME ZONE 'UTC'"))
    differing = sum(a != b for a, b in zip(local, utc, strict=False))
    assert differing >= len(local) // 2


def test_trap_test_merchants_change_the_approval_rate():
    base = "SELECT ROUND(AVG((status = 'approved')::int), 4) FROM transactions t JOIN merchants m ON m.id = t.merchant_id WHERE status <> 'canceled'"
    assert query("owner", base) != query("owner", base + " AND NOT m.is_test")
