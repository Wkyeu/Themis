"""Staff analytics assistant: query tools and the /api/staff/ask endpoint (LLM mocked)."""
import importlib

import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token"
PASS = "test-pass"

ROWS = [
    # Level 1: flag -> staff verify -> released (a confirmed unattended incident) at 10:00 UTC
    {"id": 1, "seat_id": "A1", "old_state": "occupied", "new_state": "potentially_unattended",
     "ts": 1_000_000.0, "reason": "away", "source": "Live"},
    {"id": 2, "seat_id": "A1", "old_state": "potentially_unattended", "new_state": "under_verification",
     "ts": 1_000_120.0, "reason": "staff", "source": "Live"},
    {"id": 3, "seat_id": "A1", "old_state": "under_verification", "new_state": "available",
     "ts": 1_000_300.0, "reason": "staff", "source": "Live"},
    # Level 2: flag -> owner returns at 15:00 UTC
    {"id": 4, "seat_id": "B2", "old_state": "occupied", "new_state": "potentially_unattended",
     "ts": 1_020_000.0, "reason": "away", "source": "Live"},
    {"id": 5, "seat_id": "B2", "old_state": "potentially_unattended", "new_state": "occupied",
     "ts": 1_020_600.0, "reason": "person", "source": "Live"},
]
SEATS = {"A1": "L1", "B2": "L2"}
ZONES = [{"id": "L1", "name": "Level 1"}, {"id": "L2", "name": "Level 2"}]
NOW = 1_100_000.0


@pytest.fixture
def ctx():
    from backend.assistant import _Ctx
    return _Ctx(list(ROWS), SEATS, ZONES, NOW)


def test_flag_outcomes(ctx):
    from backend.assistant import _flag_outcomes
    out = _flag_outcomes(ctx, 0)
    by = {z["zone"]: z for z in out["by_zone"]}
    assert by["Level 1"]["Released by staff"] == 1
    assert by["Level 2"]["Owner returned"] == 1
    assert "Still open" not in by["Level 1"]


def test_unattended_by_hour(ctx):
    from backend.assistant import _unattended_by_hour
    out = _unattended_by_hour(ctx, 0)
    assert out["total_flags"] == 2
    assert out["flags_by_hour_utc"] == {"13:00": 1, "19:00": 1}  # 1_000_000 / 1_020_000 are 13:xx / 19:xx UTC


def test_check_delays(ctx):
    from backend.assistant import _check_delays
    out = _check_delays(ctx, 0)
    assert out["flags_picked_up"] == 1
    assert out["median_response_s"] == 120.0
    assert out["resolved_without_staff"] == 1


def test_answer_loop_uses_tools(monkeypatch):
    """The loop executes the model's tool call and returns its final text."""
    import backend.assistant as a

    def fake_chat(messages):
        if any(m.get("role") == "tool" for m in messages):
            return {"choices": [{"message": {"role": "assistant", "content": "Level 1 had the most."}}]}
        return {"choices": [{"message": {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "flag_outcomes_by_zone", "arguments": "{\"hours\": 0}"}}],
        }}]}

    monkeypatch.setattr(a, "API_KEY", "k-test")
    monkeypatch.setattr(a, "_chat", fake_chat)
    out = a.answer(list(ROWS), SEATS, ZONES, NOW, "which floor?")
    assert out["ok"] is True
    assert out["answer"] == "Level 1 had the most."
    assert out["tool_calls"] == [{"name": "flag_outcomes_by_zone", "args": {"hours": 0}}]


def test_answer_without_key(monkeypatch):
    import backend.assistant as a
    monkeypatch.setattr(a, "API_KEY", None)
    out = a.answer(list(ROWS), SEATS, ZONES, NOW, "q")
    assert out["ok"] is False and out["error"] == "no API key"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", TOKEN)
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", PASS)
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    import backend.main as m
    m = importlib.reload(m)
    monkeypatch.setattr(m.assistant, "API_KEY", "k-test")
    monkeypatch.setattr(m.assistant, "answer", lambda *args, **kw: {"ok": True, "answer": "ok", "tool_calls": []})
    with TestClient(m.app) as c:
        yield c


def test_endpoint_requires_full_staff(client):
    r = client.post("/api/staff/ask", json={"question": "hi"})
    assert r.status_code == 401
    r = client.post("/api/staff/ask", json={"question": "hi"}, headers={"X-Staff-Passcode": "wrong"})
    assert r.status_code == 401
    r = client.post("/api/staff/ask", json={"question": "hi"}, headers={"X-Staff-Passcode": PASS})
    assert r.status_code == 200 and r.json()["answer"] == "ok"
    r = client.post("/api/staff/ask", json={"question": ""}, headers={"X-Staff-Passcode": PASS})
    assert r.status_code == 422


def test_endpoint_reports_missing_key(client, monkeypatch):
    monkeypatch.setattr(client.app.router, "routes", client.app.router.routes)  # keep client warm
    import backend.main as m
    monkeypatch.setattr(m.assistant, "configured", lambda: False)
    monkeypatch.setattr(m.assistant, "answer", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not call")))
    r = client.post("/api/staff/ask", json={"question": "hi"}, headers={"X-Staff-Passcode": PASS})
    assert r.status_code == 503
