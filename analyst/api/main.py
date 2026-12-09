"""The analyst's HTTP API. n8n (Telegram, schedules) is its main client.

    uvicorn analyst.api.main:create_app --factory --port 8080

    GET  /healthz                                   liveness (no key)
    POST /v1/ask       {"question", "thread_id"}    answered | clarify | refused | chat | failed | needs_approval
    POST /v1/resume    {"thread_id", "approve"}     continues a query stopped for approval (LangGraph interrupt)
    POST /v1/feedback  {"thread_id", "good"}        "correct" writes the (question, SQL) pair to memory
    GET  /v1/chart/{chart_id}.png                   chart of an answer
    POST /v1/report/weekly                          KPIs from fixed SQL + a written note
    POST /v1/alerts/anomaly                         chargeback z-score per acquirer (+ explanation if it fires)
    GET  /v1/usage                                  today's spend against the daily cap

Protections copied from incident-investigator (same code, same tests): API key (401, 503 when none configured),
sliding-window rate limit per key (429), DAILY spend cap with per-request reservation, per-request budget.

Environment: ANALYST_API_KEY (comma-separated), DAILY_USD_CAP (0.50), REQUEST_USD_CAP (0.02), RATE_LIMIT_PER_MIN (12).
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import logging
import os
import re
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from analyst.budget import BudgetExceeded, BudgetTracker, Ledger

log = logging.getLogger("analyst.api")

DAILY_MESSAGE = "The analyst reached its daily spending cap. It resets at 00:00 UTC."


@dataclass
class Settings:
    api_keys: list[str] = field(default_factory=list)
    daily_usd: float = 0.5
    request_usd: float = 0.02
    rate_per_min: int = 12
    state_dir: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        from analyst.config import load_config
        load_config()
        env = os.environ.get
        return cls(api_keys=[k.strip() for k in env("ANALYST_API_KEY", "").split(",") if k.strip()],
                   daily_usd=float(env("DAILY_USD_CAP", "0.5")), request_usd=float(env("REQUEST_USD_CAP", "0.02")),
                   rate_per_min=int(env("RATE_LIMIT_PER_MIN", "12")), state_dir=env("ANALYST_STATE_DIR"))


# ---------- protections (from incident-investigator/investigator/api/main.py) ----------

def key_id(key: str) -> str:
    """Keys are never logged; a short hash identifies one in logs and rate-limit buckets."""
    return hashlib.sha256(key.encode()).hexdigest()[:8]


class RateLimiter:
    """Sliding window per key: at most `limit` requests in any 60 s. In memory, which is exact with one instance
    (the Cloud Run service runs with max-instances=1)."""

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, who: str) -> float | None:
        """Records a request; returns None if allowed, else the seconds until the next one is allowed."""
        now = self.clock()
        with self._lock:
            q = self.hits[who]
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return round(q[0] + self.window - now, 1)
            q.append(now)
            return None


class DailyCapReached(RuntimeError):
    pass


class DailyCap:
    """Spend per UTC day, kept in the same ledger as every other run (label "api-YYYY-MM-DD").

    Before an investigation starts, its worst case (`request_usd`, also its own hard cap) is RESERVED: with 4
    requests in flight and $0.04 left, only the ones that fit start. Checking the spent total alone would let all
    4 pass and overshoot."""

    def __init__(self, ledger: Ledger, daily_usd: float, request_usd: float,
                 today: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%d")):
        self.ledger, self.daily_usd, self.request_usd, self.today = ledger, daily_usd, request_usd, today
        self.reserved = 0.0
        self._lock = threading.Lock()

    @property
    def label(self) -> str:
        return f"api-{self.today()}"

    def spent(self) -> float:
        return self.ledger.spent(self.label)

    @contextlib.contextmanager
    def reservation(self):
        with self._lock:
            if self.spent() + self.reserved + self.request_usd > self.daily_usd + 1e-9:
                raise DailyCapReached(DAILY_MESSAGE)
            self.reserved += self.request_usd
        try:
            yield
        finally:
            with self._lock:
                self.reserved -= self.request_usd

    def usage(self) -> dict:
        reset = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return {"day": self.today(), "spent_usd": round(self.spent(), 4), "cap_usd": self.daily_usd,
                "in_flight": round(self.reserved / self.request_usd), "resets_at": reset.isoformat()}

    def seconds_to_reset(self) -> int:
        now = datetime.now(UTC)
        reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return int((reset - now).total_seconds())


class Guard:
    """Pure ASGI middleware (no BaseHTTPMiddleware: it would buffer MCP's streamed responses).
    Order: public paths pass; then the key (401, or 503 if no key is configured: fail closed); then the rate
    limit (429 + Retry-After)."""

    PUBLIC = ("/healthz", "/docs", "/openapi.json")

    def __init__(self, app, settings: Settings, limiter: RateLimiter):
        self.app, self.settings, self.limiter = app, settings, limiter

    def _key(self, headers: dict[bytes, bytes]) -> str:
        auth = headers.get(b"authorization", b"").decode()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return headers.get(b"x-api-key", b"").decode().strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(self.PUBLIC) or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        if not self.settings.api_keys:
            return await self._deny(scope, receive, send, 503, "server has no API keys configured")
        key = self._key(dict(scope["headers"]))
        if not key or not any(hmac.compare_digest(key.encode(), k.encode()) for k in self.settings.api_keys):
            return await self._deny(scope, receive, send, 401, "missing or invalid API key",
                                    {"WWW-Authenticate": "Bearer"})
        wait = self.limiter.hit(key_id(key))
        if wait is not None:
            log.warning("rate limited key=%s path=%s", key_id(key), scope["path"])
            return await self._deny(scope, receive, send, 429, f"rate limit: {self.settings.rate_per_min}/min",
                                    {"Retry-After": str(max(1, int(wait + 0.999)))})
        scope.setdefault("state", {})["key_id"] = key_id(key)
        return await self.app(scope, receive, send)

    @staticmethod
    async def _deny(scope, receive, send, status: int, detail: str, headers: dict | None = None):
        await JSONResponse({"error": detail}, status_code=status, headers=headers)(scope, receive, send)


# ---------- the app ----------

class Ask(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    thread_id: str = Field(min_length=1, max_length=100, pattern=r"^[\w:.-]+$")


class Resume(BaseModel):
    thread_id: str = Field(min_length=1, max_length=100, pattern=r"^[\w:.-]+$")
    approve: bool


class Feedback(BaseModel):
    thread_id: str = Field(min_length=1, max_length=100, pattern=r"^[\w:.-]+$")
    good: bool


class Report(BaseModel):
    lang: str = Field(default="pt", pattern="^(pt|en)$")
    end: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


CHART_ID = re.compile(r"^[0-9a-f]{12}$")


def create_app(settings: Settings | None = None, service=None, reports=None) -> FastAPI:
    """`service`/`reports` = analyst.service / analyst.reports in production; fakes in tests (no LLM, no DB)."""
    from analyst.config import runs_dir, state_dir
    settings = settings or Settings.from_env()
    if service is None:
        from analyst import service
    if reports is None:
        from analyst import reports
    folder = Path(settings.state_dir) if settings.state_dir else state_dir()
    cap = DailyCap(Ledger(folder / "spend.json"), settings.daily_usd, settings.request_usd)
    charts = runs_dir() / "charts"

    def capped(fn: Callable[[BudgetTracker], dict]) -> dict:
        from analyst.config import load_config
        try:
            with cap.reservation():
                budget = BudgetTracker(settings.request_usd, load_config()["budget"]["project_usd"], cap.ledger,
                                       cap.label)
                try:
                    return fn(budget)
                except BudgetExceeded as e:
                    log.warning("budget stop: %s", e)
                    return {"status": "failed", "reply": "This question hit its spending limit. Try a narrower one."}
        except DailyCapReached as e:
            raise HTTPException(429, str(e), headers={"Retry-After": str(cap.seconds_to_reset())}) from e

    app = FastAPI(title="data-analyst-agent", version="1.0.0",
                  description="Secure text-to-SQL analyst. Every route but /healthz needs an API key.")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/v1/usage")
    def usage() -> dict:
        return cap.usage()

    @app.post("/v1/ask")
    def ask(q: Ask) -> dict:
        return capped(lambda b: service.ask(q.question, q.thread_id, b))

    @app.post("/v1/resume")
    def resume(r: Resume) -> dict:
        return capped(lambda b: service.resume(r.thread_id, r.approve, b))

    @app.post("/v1/feedback")
    def feedback(f: Feedback) -> dict:
        return service.feedback(f.thread_id, f.good)

    @app.get("/v1/chart/{chart_id}.png")
    def chart(chart_id: str):
        if not CHART_ID.match(chart_id) or not (charts / f"{chart_id}.png").exists():
            raise HTTPException(404, "chart not found")
        return FileResponse(charts / f"{chart_id}.png", media_type="image/png")

    @app.post("/v1/report/weekly")
    def weekly(r: Report) -> dict:
        return capped(lambda b: reports.weekly_report(r.lang, b))

    @app.post("/v1/alerts/anomaly")
    def anomaly(r: Report) -> dict:
        kwargs = {"end": r.end} if r.end else {}
        return capped(lambda b: reports.anomaly_check(lang=r.lang, budget=b, **kwargs))

    @app.exception_handler(HTTPException)
    async def http_error(_request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    app.add_middleware(Guard, settings=settings, limiter=RateLimiter(settings.rate_per_min))
    app.state.cap = cap
    return app
