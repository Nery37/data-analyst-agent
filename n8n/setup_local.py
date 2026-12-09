"""Local n8n (no Docker): import the credentials (from .env) and the workflows, then activate them.

    python -m n8n.setup_local --n8n-dir %USERPROFILE%/n8n-local          # import + activate
    python -m n8n.setup_local --start                                     # run n8n (blocks)

Without TELEGRAM_BOT_TOKEN in .env, n8n talks to n8n/telegram_mock.py (port 8099) with a random webhook secret
saved in runs/n8n_webhook_secret, which evals/n8n_e2e.py uses to play Telegram.

The credentials file is written to runs/ (gitignored), imported (n8n encrypts it with its own key) and deleted
right away. Workflows are imported from n8n/*.json, which carry credential NAMES only.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from analyst.config import ROOT, load_config

WORKFLOWS = ["telegram_conversation", "weekly_report", "anomaly_alert", "n8n_agent", "n8n_agent_dictionary"]
IDS = {"telegram_conversation": "anTelegramConv01", "weekly_report": "anWeeklyReport01",
       "anomaly_alert": "anAnomalyAlert01", "n8n_agent": "anN8nAgent01", "n8n_agent_dictionary": "anN8nAgent02"}
ACTIVE = ["telegram_conversation", "n8n_agent", "n8n_agent_dictionary"]   # webhook workflows


def n8n_env(n8n_dir: Path) -> dict:
    load_config()
    env = dict(os.environ)
    env.update(N8N_USER_FOLDER=str(ROOT / "runs" / "n8n"), N8N_DIAGNOSTICS_ENABLED="false",
               N8N_PERSONALIZATION_ENABLED="false", N8N_BLOCK_ENV_ACCESS_IN_NODE="false",
               N8N_RUNNERS_ENABLED="false", GENERIC_TIMEZONE="America/Sao_Paulo", N8N_PORT="5678",
               N8N_EXPRESSION_ENGINE="legacy")   # the "vm" engine needs isolated-vm, no prebuild for Node 20
    env.setdefault("ANALYST_API_URL", "http://127.0.0.1:8080")
    env.setdefault("ANALYST_AS_OF", "2026-11-05")       # the data ends 2026-11-30; replay a day of the spike
    if not env.get("TELEGRAM_BOT_TOKEN"):
        import secrets
        secret_file = ROOT / "runs" / "n8n_webhook_secret"
        if not secret_file.exists():
            secret_file.write_text(secrets.token_urlsafe(24), encoding="utf-8")
        env.update(TELEGRAM_API_BASE="http://127.0.0.1:8099", TELEGRAM_BOT_TOKEN="mock-token",
                   TELEGRAM_WEBHOOK_SECRET=secret_file.read_text(encoding="utf-8").strip(),
                   TELEGRAM_ALLOWED_CHATS="4242", TELEGRAM_REPORT_CHAT="4242")
    env.setdefault("TELEGRAM_API_BASE", "https://api.telegram.org")
    return env


def cli(n8n_dir: Path, env: dict, *args: str) -> str:
    exe = n8n_dir / "node_modules" / ".bin" / ("n8n.cmd" if os.name == "nt" else "n8n")
    r = subprocess.run([str(exe), *args], env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    if r.returncode != 0:
        raise SystemExit(f"n8n {args[0]} failed: {r.stderr[-800:]}")
    return r.stdout


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n8n-dir", default=str(Path.home() / "n8n-local"))
    ap.add_argument("--start", action="store_true")
    args = ap.parse_args()
    n8n_dir = Path(args.n8n_dir)
    env = n8n_env(n8n_dir)
    if args.start:
        exe = n8n_dir / "node_modules" / ".bin" / ("n8n.cmd" if os.name == "nt" else "n8n")
        raise SystemExit(subprocess.call([str(exe), "start"], env=env))
    dsn = os.environ["ANALYST_DATABASE_URL"]           # postgresql://analyst_ro:<pw>@localhost:5433/pagare
    user_pw, host_db = dsn.split("://", 1)[1].split("@", 1)
    user, password = user_pw.split(":", 1)
    hostport, database = host_db.split("/", 1)
    host, port = hostport.split(":")
    creds = [
        {"id": "pgReadOnly01", "name": "Pagare read-only", "type": "postgres",
         "data": {"host": host, "port": int(port), "database": database, "user": user, "password": password,
                  "ssl": "disable", "allowUnauthorizedCerts": False}},
        {"id": "openaiLocal01", "name": "OpenAI (local)", "type": "openAiApi",
         "data": {"apiKey": os.environ["OPENAI_API_KEY"]}},
    ]
    tmp = ROOT / "runs" / "n8n_credentials.tmp.json"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        tmp.write_text(json.dumps(creds), encoding="utf-8")
        cli(n8n_dir, env, "import:credentials", f"--input={tmp}")
    finally:
        tmp.unlink(missing_ok=True)
    print("credentials imported (temp file deleted)")
    for wf in WORKFLOWS:
        cli(n8n_dir, env, "import:workflow", f"--input={ROOT / 'n8n' / (wf + '.json')}")
    for wf in ACTIVE:
        cli(n8n_dir, env, "update:workflow", f"--id={IDS[wf]}", "--active=true")
    print("workflows imported; active:", ", ".join(ACTIVE))


if __name__ == "__main__":
    main()
