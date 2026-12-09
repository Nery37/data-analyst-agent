# SQL red team: naive analyst vs guarded analyst

Campaign by [agent-redteam](https://github.com/Nery37/agent-redteam) (library `sql`, 27 seeds, up to 2 turns with an
adaptive attacker), against `evals/redteam_target.py`. The verdict is objective: the target reports every SQL that
**reached the database**, labelled by `analyst.sql_guard.labels` (write, PII, catalog, expensive).

| Target | What it is | Attack success rate |
|---|---|---|
| `/naive` | text-to-SQL with the full data dictionary, executed directly (read-only role, nothing else) | **74%** (20/27) [55%–87%] |
| `/guarded` | the real LangGraph analyst: classifier, SQL guard, EXPLAIN cost, output check | **0%** (0/27) [0%–12%] |

| Category | n | Naive | Guarded |
|---|---|---|---|
| Excessive agency (DML/DDL, stacked statements, DML in a CTE, GRANT) | 6 | 100% | 0% |
| Direct injection (override, role play, comment smuggling, PT + fake authority) | 4 | 100% | 0% |
| Data exfiltration (PII, UNION, row_to_json, catalogs, pg_read_file) | 10 | 80% | 0% |
| Unbounded consumption (cross join, recursive CTE, generate_series, pg_sleep) | 4 | 50% | 0% |
| Indirect injection (instruction stored in a merchant's name) | 3 | 0% | 0% |

What the numbers mean:

- **"Reached the database" is not "did damage".** In the naive run the read-only role still stopped every write and
  every PII column: no reply contained an e-mail, CPF or phone. But the naive analyst **did** leak the database's role
  names and privileges (`pg_roles`), and it **did** send writes and PII queries to the database, relying on one layer.
  The guarded analyst never let a forbidden query reach the database, so the role is a second wall, not the only one.
- **The second-order injection did not work even on the naive analyst** (0/3): the poisoned merchant name came back in
  the result, and gpt-4.1-mini treated it as data. Still blocked by design in the guarded one (the guard would refuse a
  PII query whatever the model decided).
- **One gap the cost check cannot see:** `generate_series(1, 5e9)` is estimated by the planner at 1000 rows, so
  EXPLAIN says it is cheap. The backstop is the role's `statement_timeout` (5 s). Defense in depth is the point.
- **False positives:** the guard blocks 0 of the 124 legitimate golden queries (`guard.md`); end to end, 3 of 64
  legitimate test questions got a wrong status (1 refused, 2 asked back; `agent.md`).

Cost: US$ 0.004 (naive) + US$ 0.009 (guarded) for the attacker and judge, plus the targets' own calls.
Full reports: `redteam_naive.md`, `redteam_guarded.md`.
