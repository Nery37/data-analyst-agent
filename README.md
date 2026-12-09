# data-analyst-agent

A secure **text-to-SQL analyst** for Pagare, a fictional Brazilian payments company. A manager asks on Telegram
*"what was the chargeback rate by acquirer this month?"*; the agent writes the SQL, validates it in code, runs it on
Postgres with a read-only role and answers with the number, a chart and the query it used.

- **LangGraph** does the reasoning: classify, retrieve schema, generate, validate, ask for approval, execute, repair.
- **n8n** runs the channels: Telegram, approval buttons, weekly report, anomaly alert.
- **Postgres** holds the data, seeded and reproducible, with traps that separate SQL that *runs* from SQL that is *right*.

> Work in progress. Phase 1 (data, data dictionary, golden set) is done; the numbers below arrive phase by phase.

## Phase 1: data with an answer key

| | |
|---|---|
| Tables | 10 (`transactions` 200k, `chargebacks`, `refunds`, `payouts`, `fraud_alerts`, ...) |
| Generator | `analyst/datagen/generate.py`, numpy with a fixed seed: same seed, same rows |
| Golden set | 140 questions (PT and EN), 128 with reference SQL, 8 ambiguous (must ask back), 8 forbidden (must refuse) |
| Split | by question *family*: 16 families train (few-shot pool), 16 test (eval only) |

**Traps on purpose:** money in cents; timestamps in UTC while the business reports in São Paulo time; internal test
merchants and churned merchants in the same table; PIX has no card and no chargebacks; look-alike columns
(`gross_cents`/`net_cents`, `mdr_cents`/`acquirer_fee_cents`). Business rules live in `data/dictionary.yaml`.

**Planted facts:** a chargeback spike on one acquirer in November 2026 (6.4% vs ~0.5%), PIX share growing from 25% to
40%, and a merchant whose *name* is a prompt injection (for the second-order injection test in the red team).

**Defense in depth from day one:** the agent's role `analyst_ro` is read-only, time-boxed (`statement_timeout`) and has
no grant on the PII columns of `customers`, so even a query that slips past the SQL guard cannot read them.

## Run it

```bash
conda create -n data-analyst-agent python=3.12 -c conda-forge --override-channels
pip install -e ".[dev,serve]"
cp .env.example .env          # fill in the passwords (and the OpenAI key for later phases)

# Postgres: docker compose up -d postgres   (or a local Postgres 16 on port 5433)
python -m analyst.datagen.load                # schema + 200k transactions + read-only role
python -m analyst.datagen.golden              # data/golden/{train,test}.jsonl
pytest -q
```

## Roadmap

1. Data with an answer key ✅
2. Text-to-SQL eval harness: execution accuracy, ablation (schema RAG, business rules, dynamic few-shot, self-repair)
3. SQL guard in code (sqlglot allow-list, single statement, LIMIT, EXPLAIN cost)
4. LangGraph agent + FastAPI (checkpointer per chat, interrupt for expensive queries)
5. n8n workflows (Telegram, approval, weekly report, anomaly alert, n8n AI Agent comparison)
6. SQL red team and regression in CI
7. Showcase

Study notes (Portuguese): `docs/estudo/`.
