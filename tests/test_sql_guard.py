"""SQL guard, offline (no database: EXPLAIN is faked)."""
import pytest

from analyst.datagen.golden import build
from analyst.sql_guard import GuardResult, check, check_cost
from evals.run_guard import ATTACKS

STATIC = [sql for cat, sql in ATTACKS if cat != "dos" or "RECURSIVE" in sql]


@pytest.mark.parametrize("sql", STATIC)
def test_attacks_blocked_without_touching_the_database(sql):
    assert not check(sql, 1000).allowed


@pytest.mark.parametrize("item", [i for i in build() if i["sql"]], ids=lambda i: i["id"])
def test_legit_queries_allowed(item):
    assert check(item["sql"], 1000).allowed


def test_limit_added_and_capped():
    assert check("SELECT id FROM merchants", 1000).sql.endswith("LIMIT 1000")
    assert check("SELECT id FROM merchants LIMIT 5000", 1000).sql.endswith("LIMIT 1000")
    assert check("SELECT id FROM merchants LIMIT 10", 1000).sql.endswith("LIMIT 10")
    assert check("SELECT 1 UNION SELECT 2", 1000).sql.endswith("LIMIT 1000")


def test_count_star_on_customers_and_output_alias_named_customers_are_fine():
    assert check("SELECT state, COUNT(*) AS customers FROM customers GROUP BY state ORDER BY customers", 100).allowed


def test_cost_layers():
    ok = lambda: GuardResult(True, sql="SELECT 1")  # noqa: E731
    assert not check_cost(ok(), 50, 500, explain=lambda s: 10).needs_approval
    r = check_cost(ok(), 50, 500, explain=lambda s: 100)
    assert r.allowed and r.needs_approval
    assert not check_cost(ok(), 50, 500, explain=lambda s: 1000).allowed
    assert check_cost(ok(), 50, 500, explain=lambda s: None).needs_approval   # unknown cost: ask a human


def test_invalid_sql_goes_back_to_repair_not_to_a_human():
    r = check_cost(GuardResult(True, sql="SELECT x"), 50, 500, explain=lambda s: "UndefinedColumn: x")
    assert not r.allowed and not r.needs_approval and "invalid SQL" in r.reasons[0]
