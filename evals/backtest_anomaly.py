"""Backtest the daily anomaly job: replay every morning of 2026 and record which alerts would have fired.

    python -m evals.backtest_anomaly [--threshold 3]

No LLM (scores only). The data has ONE planted anomaly: acquirer 3 (Vertice) chargebacks opened in November 2026.
Reports: day of first detection, alerts on the planted acquirer, and false alarms (any other acquirer, or
Vertice before November)."""
from __future__ import annotations

import argparse
import datetime as dt

from analyst.datagen.generate import SPIKE_ACQUIRER
from analyst.reports import anomaly_scores
from evals.common import save


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=4.0)
    args = ap.parse_args()
    day, last = dt.date(2026, 1, 1), dt.date(2026, 12, 1)
    alerts = []
    while day <= last:
        cols, rows = anomaly_scores(day.isoformat())
        for r in rows:
            row = dict(zip(cols, r, strict=True))
            if row["z_score"] is not None and float(row["z_score"]) >= args.threshold:
                alerts.append({"day": day.isoformat(), "acquirer_id": row["acquirer_id"], "name": row["name"],
                               "z": float(row["z_score"])})
        day += dt.timedelta(days=1)
    spike_start = "2026-11-01"
    true = [a for a in alerts if a["acquirer_id"] == SPIKE_ACQUIRER and a["day"] > spike_start]
    false = [a for a in alerts if a not in true]
    first = true[0]["day"] if true else None
    md = [f"# Anomaly job backtest (every morning of 2026, z >= {args.threshold})\n",
          "| | |", "|---|---|",
          f"| Days replayed | {(last - dt.date(2026, 1, 1)).days + 1} |",
          f"| Planted anomaly | acquirer {SPIKE_ACQUIRER} chargebacks from {spike_start} |",
          f"| First detection | {first or 'never'} |",
          f"| Days alerting on the planted anomaly | {len(true)} |",
          f"| False alarms (other acquirers, or before the anomaly) | {len(false)} |"]
    if false:
        md += ["\nFalse alarms:\n"] + [f"- {a['day']} {a['name']} z={a['z']}" for a in false]
    save(f"anomaly_backtest_z{args.threshold:g}", {"alerts": alerts, "first": first, "false": false},
         "\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
