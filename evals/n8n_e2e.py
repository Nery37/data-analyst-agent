"""End-to-end test of the n8n workflows, playing Telegram (no bot needed).

    python -m evals.n8n_e2e

Needs: the analyst API (:8080), n8n/telegram_mock.py (:8099) and n8n started with `python -m n8n.setup_local
--start` (:5678). Sends fake Telegram updates to n8n's webhook and checks what n8n sent back to "Telegram"
(the mock's log). Scheduled workflows are run with `n8n execute`.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import httpx

from analyst.config import ROOT

N8N = "http://127.0.0.1:5678/webhook/telegram"
LOG = ROOT / "runs" / "telegram_mock.jsonl"
SECRET = (ROOT / "runs" / "n8n_webhook_secret").read_text(encoding="utf-8").strip()
CHAT = 4242
_update = [1000]


def sent() -> list[dict]:
    if not LOG.exists():
        return []
    return [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines() if line.strip()]


def post(update: dict, secret: str = SECRET) -> None:
    _update[0] += 1
    update = {"update_id": _update[0], **update}
    r = httpx.post(N8N, json=update, headers={"X-Telegram-Bot-Api-Secret-Token": secret}, timeout=30)
    r.raise_for_status()


def message(text: str, chat: int = CHAT) -> dict:
    return {"message": {"message_id": _update[0], "chat": {"id": chat, "type": "private"}, "text": text,
                        "date": int(time.time())}}


def callback(data: str, chat: int = CHAT) -> dict:
    return {"callback_query": {"id": str(_update[0]), "data": data,
                               "message": {"message_id": 1, "chat": {"id": chat, "type": "private"}}}}


def wait_new(before: int, n: int = 1, timeout: float = 120) -> list[dict]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        new = sent()[before:]
        if len(new) >= n:
            time.sleep(2)                # a chart may follow the text
            return sent()[before:]
        time.sleep(1)
    return sent()[before:]


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))
    return ok


def run_scheduled(wf_id: str) -> None:
    from n8n.setup_local import n8n_env
    env = n8n_env(Path.home() / "n8n-local")
    exe = Path.home() / "n8n-local" / "node_modules" / ".bin" / "n8n.cmd"
    subprocess.run([str(exe), "execute", f"--id={wf_id}"], env=env, capture_output=True, timeout=300)


def main() -> None:
    results = []

    b = len(sent())
    post(message("Qual o TPV de outubro de 2026?"), secret="wrong-secret")
    post(message("Qual o TPV de outubro de 2026?", chat=999))
    time.sleep(8)
    results.append(check("wrong secret and unknown chat are dropped", len(sent()) == b))

    b = len(sent())
    post(message("Qual o TPV por categoria de lojista em outubro de 2026?"))
    out = wait_new(b, 2)
    texts = [o for o in out if o["method"] == "sendMessage"]
    photos = [o for o in out if o["method"] == "sendPhoto"]
    ok = bool(texts) and "<pre>" in texts[0]["body"]["text"] and \
        texts[0]["body"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "good"
    results.append(check("question -> answer with the SQL and feedback buttons", ok, str(out)[:300]))
    results.append(check("chart sent as a PNG photo", bool(photos) and photos[0]["body"].get("_is_png"),
                         str(photos)[:200]))

    b = len(sent())
    post(callback("good"))
    out = wait_new(b)
    results.append(check("feedback 'correct' stores the query", bool(out) and "Guardei" in out[0]["body"]["text"],
                         str(out)[:200]))

    b = len(sent())
    post(message("Quantos pares de transações do mesmo cartão aconteceram com menos de 60 segundos de diferença "
                 "em 2026?"))
    out = wait_new(b)
    kb = (out[0]["body"].get("reply_markup") or {}).get("inline_keyboard", [[{}]]) if out else [[{}]]
    results.append(check("expensive query -> approval buttons", kb[0][0].get("callback_data") == "approve",
                         str(out)[:300]))
    b = len(sent())
    post(callback("approve"))
    out = wait_new(b)
    results.append(check("approve -> graph resumes and answers", bool(out) and "<pre>" in out[0]["body"]["text"],
                         str(out)[:300]))

    b = len(sent())
    run_scheduled("anWeeklyReport01")
    out = wait_new(b, timeout=60)
    results.append(check("weekly report delivered", bool(out) and "Relatório semanal" in out[0]["body"]["text"],
                         str(out)[:300]))

    b = len(sent())
    run_scheduled("anAnomalyAlert01")
    out = wait_new(b, timeout=60)
    results.append(check("anomaly alert delivered (as of 2026-11-05)",
                         bool(out) and "Vertice" in out[0]["body"]["text"], str(out)[:300]))

    print(f"\n{sum(results)}/{len(results)} passed")
    (ROOT / "evals" / "results" / "n8n_e2e.md").write_text(
        "# n8n workflows end to end (Telegram played by n8n/telegram_mock.py)\n\n"
        f"{sum(results)}/{len(results)} checks passed: secret/allow-list drop, question -> answer + SQL + buttons, "
        "chart photo, feedback stored, expensive query -> approval buttons -> resume, weekly report, anomaly alert.\n",
        encoding="utf-8")
    for o in sent()[-12:]:
        if o["method"] == "sendMessage":
            print("---", o["body"]["text"][:400])


if __name__ == "__main__":
    main()
