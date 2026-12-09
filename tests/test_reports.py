"""Reports: numbers from fixed SQL, text checked. Needs the database (skipped without it); the writer is faked."""
import os

import pytest

from analyst.config import load_config
from analyst.reports import anomaly_check, weekly_report

load_config()
pytestmark = pytest.mark.skipif(not os.environ.get("ANALYST_DATABASE_URL"), reason="no database")


def test_weekly_report_has_two_periods_and_checks_numbers():
    r = weekly_report(writer=lambda msgs: "TPV grew 999% this week.")
    assert {k["period"] for k in r["kpis"]} == {"this_week", "last_week"}
    assert "999%" in r["unsupported"]


def _full_dataset() -> bool:
    from analyst.db import run_query
    return run_query("SELECT count(*) FROM transactions").rows[0][0] > 100_000


def test_anomaly_fires_when_the_whole_window_is_in_the_spike():
    r = anomaly_check(writer=lambda msgs: "ok", end="2026-11-20")
    assert r["alert"] and r["acquirer"] == "Vertice Capture"


def test_anomaly_fires_early_on_the_planted_spike_and_breakdown_stays_in_the_window():
    if not _full_dataset():
        pytest.skip("early detection (4 days into the spike) needs the full 200k-transaction dataset; CI loads 20k")
    early = anomaly_check(writer=lambda msgs: "ok", end="2026-11-05")
    assert early["alert"] and early["acquirer"] == "Vertice Capture"
    assert sum(b["chargebacks"] for b in early["breakdown"]) <= 7 * 3   # only the 4 days of November so far


def test_no_alert_in_a_quiet_month():
    assert not anomaly_check(writer=lambda msgs: "ok", end="2026-09-15")["alert"]
