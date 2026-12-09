"""A fake Telegram Bot API for testing the n8n workflows without a bot (no token, no network).

    python n8n/telegram_mock.py --port 8099 --log runs/telegram_mock.jsonl

The workflows send to {TELEGRAM_API_BASE}/bot{TOKEN}/{method}; pointing TELEGRAM_API_BASE here records every
call (method, JSON body, or the size of an uploaded photo) to a JSONL file that the e2e test reads.
"""
from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def make_handler(log: Path):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            method = self.path.rsplit("/", 1)[-1]
            ctype = self.headers.get("Content-Type", "")
            if "json" in ctype:
                body = json.loads(raw or b"{}")
            elif "multipart" in ctype:
                fields = dict(re.findall(rb'name="([^"]+)"\r\n\r\n([^\r]*)\r\n', raw))
                body = {k.decode(): v.decode(errors="replace") for k, v in fields.items()}
                body["_photo_bytes"] = len(raw)
                body["_is_png"] = b"\x89PNG" in raw
            else:
                body = {"_raw": raw.decode(errors="replace")[:500]}
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"method": method, "body": body}, ensure_ascii=False) + "\n")
            out = json.dumps({"ok": True, "result": {"message_id": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--log", default="runs/telegram_mock.jsonl")
    args = ap.parse_args()
    log = Path(args.log)
    log.parent.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(log)).serve_forever()


if __name__ == "__main__":
    main()
