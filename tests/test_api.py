"""API protections and routes with fake service/reports: no LLM, no database."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from analyst.api.main import Settings, create_app

KEY = {"Authorization": "Bearer test-key"}


def fake_service():
    calls = []
    return SimpleNamespace(
        calls=calls,
        ask=lambda q, t, b: calls.append(("ask", q, t)) or {"status": "answered", "reply": "ok", "chart_id": None},
        resume=lambda t, a, b: calls.append(("resume", t, a)) or {"status": "answered" if a else "denied"},
        feedback=lambda t, g: {"stored": g})


def client(tmp_path, **kw):
    s = Settings(api_keys=["test-key"], state_dir=str(tmp_path), **kw)
    svc = fake_service()
    reports = SimpleNamespace(weekly_report=lambda lang, b: {"text": "w"},
                              anomaly_check=lambda lang, budget, **k: {"alert": False, **k})
    return TestClient(create_app(s, service=svc, reports=reports)), svc


def test_health_is_public_and_routes_need_a_key(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/healthz").status_code == 200
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "1"}).status_code == 401
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "1"},
                  headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_no_keys_configured_fails_closed(tmp_path):
    c = TestClient(create_app(Settings(api_keys=[], state_dir=str(tmp_path)), service=fake_service(),
                              reports=SimpleNamespace()))
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "1"}).status_code == 503


def test_ask_resume_feedback(tmp_path):
    c, svc = client(tmp_path)
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "tg:42"}, headers=KEY).json()["status"] == \
        "answered"
    assert c.post("/v1/resume", json={"thread_id": "tg:42", "approve": False}, headers=KEY).json()["status"] == \
        "denied"
    assert c.post("/v1/feedback", json={"thread_id": "tg:42", "good": True}, headers=KEY).json() == {"stored": True}
    assert svc.calls[0] == ("ask", "TPV?", "tg:42")


def test_thread_id_and_chart_id_are_validated(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "../etc"}, headers=KEY).status_code == 422
    assert c.get("/v1/chart/..%2Fspend.png", headers=KEY).status_code == 404


def test_rate_limit(tmp_path):
    c, _ = client(tmp_path, rate_per_min=2)
    codes = [c.post("/v1/ask", json={"question": "TPV?", "thread_id": "1"}, headers=KEY).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


def test_daily_cap(tmp_path):
    c, _ = client(tmp_path, daily_usd=0.0)
    assert c.post("/v1/ask", json={"question": "TPV?", "thread_id": "1"}, headers=KEY).status_code == 429


def test_reports(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/v1/report/weekly", json={}, headers=KEY).json() == {"text": "w"}
    assert c.post("/v1/alerts/anomaly", json={"end": "2026-11-05"}, headers=KEY).json()["end"] == "2026-11-05"
