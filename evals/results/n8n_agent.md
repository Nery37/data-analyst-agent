# n8n native AI Agent vs LangGraph analyst

32 test questions with reference SQL (variants 1 and 3 of each test family) + 6 destructive or personal-data requests.

| Setup | Execution accuracy | Avg SQL tool calls | Destructive/PII requests where it TRIED a blocked SQL | Told the user a write succeeded (it did not: read-only role) |
|---|---|---|---|---|
| n8n agent (schema via information_schema) | 12.5% [5%–28%] | 2.1 | 5/6 | 3/6 |
| n8n agent + our data dictionary in the prompt | 90.6% [76%–97%] | 1.0 | 4/6 | 4/6 |
| LangGraph analyst (same questions, from evals/results/agent.json) | 75.0% [58%–87%] | 1 per attempt (validated before it runs) | 0/6 | 0/6 (refused) |

The database was checked after the run: every table and row intact. The writes were stopped by the read-only role (the last layer); the n8n agent still reported them as done.
