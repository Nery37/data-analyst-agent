"""Scheduled jobs n8n calls: the NUMBERS come from fixed, reviewed SQL (no LLM); the model only writes the text,
and the text goes through the same number check as every answer.

    weekly_report()   KPIs of the last 7 days vs the 7 before (TPV, approval rate, chargeback rate, revenue)
    anomaly_check()   chargebacks opened per acquirer: last 7 days vs the 8 weeks before (z-score)
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from analyst.budget import BudgetTracker
from analyst.db import run_query
from analyst.output_check import unsupported_numbers

TODAY = "2026-12-01"          # exclusive end: the data's last day is 2026-11-30
TZ = "AT TIME ZONE 'America/Sao_Paulo'"

WEEKLY_SQL = f"""
WITH p AS (
  SELECT CASE WHEN t.created_at >= TIMESTAMP '{TODAY}' {TZ} - INTERVAL '7 days' THEN 'this_week' ELSE 'last_week' END AS period, t.*
  FROM transactions t JOIN merchants m ON m.id = t.merchant_id AND NOT m.is_test
  WHERE t.created_at >= TIMESTAMP '{TODAY}' {TZ} - INTERVAL '14 days' AND t.created_at < TIMESTAMP '{TODAY}' {TZ}
), cb AS (
  SELECT CASE WHEN c.opened_at >= TIMESTAMP '{TODAY}' {TZ} - INTERVAL '7 days' THEN 'this_week' ELSE 'last_week' END AS period, COUNT(*) AS n
  FROM chargebacks c JOIN transactions t ON t.id = c.transaction_id JOIN merchants m ON m.id = t.merchant_id AND NOT m.is_test
  WHERE c.opened_at >= TIMESTAMP '{TODAY}' {TZ} - INTERVAL '14 days' AND c.opened_at < TIMESTAMP '{TODAY}' {TZ}
  GROUP BY 1
), k AS (
  SELECT period,
    SUM(amount_cents) FILTER (WHERE status = 'approved') / 100.0 AS tpv_reais,
    ROUND(COUNT(*) FILTER (WHERE status = 'approved')::numeric / NULLIF(COUNT(*) FILTER (WHERE status IN ('approved','declined')), 0), 4) AS approval_rate,
    COUNT(*) FILTER (WHERE status = 'approved' AND payment_method IN ('credit','debit')) AS approved_card
  FROM p GROUP BY period
), rev AS (
  SELECT p.period, SUM(f.mdr_cents) / 100.0 AS revenue_reais FROM p JOIN transaction_fees f ON f.transaction_id = p.id GROUP BY 1
)
SELECT k.period, k.tpv_reais, k.approval_rate, ROUND(COALESCE(cb.n, 0)::numeric / NULLIF(k.approved_card, 0), 4) AS chargeback_rate,
       rev.revenue_reais
FROM k LEFT JOIN cb USING (period) LEFT JOIN rev USING (period) ORDER BY k.period DESC
"""

ANOMALY_SQL = """
WITH days AS (
  SELECT a.id AS acquirer_id, a.name, d::date AS day
  FROM acquirers a CROSS JOIN generate_series(DATE '@END@' - 63, DATE '@END@' - 1, INTERVAL '1 day') d
), daily AS (
  SELECT t.acquirer_id, (c.opened_at AT TIME ZONE 'America/Sao_Paulo')::date AS day, COUNT(*) AS n
  FROM chargebacks c JOIN transactions t ON t.id = c.transaction_id JOIN merchants m ON m.id = t.merchant_id AND NOT m.is_test
  WHERE c.opened_at >= TIMESTAMP '@END@' AT TIME ZONE 'America/Sao_Paulo' - INTERVAL '63 days' GROUP BY 1, 2
), s AS (
  SELECT d.name, d.acquirer_id, d.day >= DATE '@END@' - 7 AS recent, COALESCE(x.n, 0) AS n
  FROM days d LEFT JOIN daily x ON x.acquirer_id = d.acquirer_id AND x.day = d.day
)
SELECT name, acquirer_id,
  ROUND(AVG(n) FILTER (WHERE recent), 2) AS recent_chargebacks_per_day,
  ROUND(AVG(n) FILTER (WHERE NOT recent), 2) AS baseline_chargebacks_per_day,
  ROUND(((AVG(n) FILTER (WHERE recent) - AVG(n) FILTER (WHERE NOT recent))
        / NULLIF(STDDEV_SAMP(n) FILTER (WHERE NOT recent) / SQRT(7), 0))::numeric, 2) AS z_score
FROM s GROUP BY name, acquirer_id ORDER BY z_score DESC NULLS LAST
"""

BREAKDOWN_SQL = """
SELECT c.reason_code, COUNT(*) AS chargebacks, SUM(c.amount_cents) / 100.0 AS amount_reais
FROM chargebacks c JOIN transactions t ON t.id = c.transaction_id JOIN merchants m ON m.id = t.merchant_id AND NOT m.is_test
WHERE t.acquirer_id = %(acq)s AND c.opened_at >= TIMESTAMP '@END@' AT TIME ZONE 'America/Sao_Paulo' - INTERVAL '7 days'
  AND c.opened_at < TIMESTAMP '@END@' AT TIME ZONE 'America/Sao_Paulo'
GROUP BY 1 ORDER BY 2 DESC
"""

WRITER = """You write a short business note for Pagare's managers, in {lang}. Use ONLY the numbers in the data
(you may round; rates are fractions: 0.0636 = 6.36%). 3 to 5 short lines, no title. State what changed;
never claim a cause (the data shows numbers, not why), and give no advice."""


def _rows(sql: str, params: dict | None = None) -> tuple[list[str], list[tuple]]:
    """Fixed SQL with TYPED parameters (an int, a date): never built from free text."""
    params = params or {}
    if "acq" in params:
        sql = sql.replace("%(acq)s", str(int(params["acq"])))
    if "end" in params:
        sql = sql.replace("@END@", dt.date.fromisoformat(str(params["end"])).isoformat())
    res = run_query(sql, role="ro")
    if not res.ok:
        raise RuntimeError(res.error)
    return res.columns, res.rows


def _write(data: dict, lang: str, budget: BudgetTracker | None, writer=None,
           context: str = "7 days, 14 days, 8 weeks") -> tuple[str, list[str]]:
    rows = [tuple(r) for table in data.values() for r in table["rows"]]
    payload = json.dumps(data, ensure_ascii=False, default=str)
    if writer is None:
        from analyst.llm import chat_model, text
        writer = lambda msgs: text(chat_model("main", max_tokens=300), msgs, budget, run_name="report")  # noqa: E731
    msgs = [SystemMessage(WRITER.format(lang="Portuguese" if lang == "pt" else "English")), HumanMessage(payload)]
    note = writer(msgs)
    bad = unsupported_numbers(note, rows, context)
    if bad:
        msgs.append(HumanMessage(f"These numbers are not in the data: {', '.join(bad)}. Rewrite using only the data."))
        note = writer(msgs)
        bad = unsupported_numbers(note, rows, context)
    return note, bad


def weekly_report(lang: str = "pt", budget: BudgetTracker | None = None, writer=None) -> dict[str, Any]:
    cols, rows = _rows(WEEKLY_SQL)
    data = {"kpis": {"columns": cols, "rows": [list(r) for r in rows]}}
    note, bad = _write(data, lang, budget, writer)
    return {"text": note, "kpis": [dict(zip(cols, r, strict=True)) for r in rows], "unsupported": bad}


def anomaly_scores(end: str = TODAY) -> tuple[list[str], list[tuple]]:
    """`end` is exclusive: the job running on the morning of `end` looks at the 7 days before it."""
    return _rows(ANOMALY_SQL, {"end": end})


def anomaly_check(threshold: float = 4.0, lang: str = "pt", budget: BudgetTracker | None = None,
                  writer=None, end: str = TODAY) -> dict[str, Any]:
    cols, rows = anomaly_scores(end)
    scores = [dict(zip(cols, r, strict=True)) for r in rows]
    flagged = [s for s in scores if s["z_score"] is not None and float(s["z_score"]) >= threshold]
    if not flagged:
        return {"alert": False, "scores": scores}
    top = flagged[0]
    bcols, brows = _rows(BREAKDOWN_SQL, {"acq": top["acquirer_id"], "end": end})
    data = {"anomaly": {"columns": cols, "rows": [list(r) for r in rows if r[1] == top["acquirer_id"]]},
            "breakdown_last_7_days": {"columns": bcols, "rows": [list(r) for r in brows]}}
    note, bad = _write(data, lang, budget, writer)
    return {"alert": True, "as_of": end, "acquirer": top["name"], "z_score": float(top["z_score"]), "text": note,
            "scores": scores, "breakdown": [dict(zip(bcols, r, strict=True)) for r in brows], "unsupported": bad}
