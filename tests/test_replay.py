"""Server-side recorded replay: loops real detector facts when no laptop is sending."""
import importlib

import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token"

# 0-4 s empty, 5-14 s seated with bag, 15-59 s bag left behind (like scenario 3)
ROWS = ["t,seat_id,state,person,belongings"] + [
    f"{t},P1,x,{int(5 <= t < 15)},{int(t >= 5)}" for t in range(60)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    rec = tmp_path / "s3.csv"
    rec.write_text("\n".join(ROWS) + "\n")
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", TOKEN)
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", "p")
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("THEMIS_DEMO_REPLAY", str(rec))
    monkeypatch.setenv("THEMIS_DEMO_HOLD", "20")
    monkeypatch.delenv("THEMIS_SIMULATE", raising=False)
    import backend.main as m
    m = importlib.reload(m)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "clock", lambda: clock["t"])
    with TestClient(m.app) as c:
        yield c, clock


def seat(c):
    return next(s for s in c.get("/api/seats").json()["seats"] if s["id"] == "P1")


def advance(c, clock, seconds):
    hub = c.app.state.hub
    for _ in range(int(seconds)):
        clock["t"] += 1
        hub.tick(clock["t"])


def test_demo_replay_plays_flags_and_restarts(env):
    c, clock = env
    advance(c, clock, 1)
    s = seat(c)
    assert s["source"] == "Replay" and s["stale"] is False and s["state"] == "available"
    advance(c, clock, 10)                       # t ~ 11: seated
    assert seat(c)["state"] == "occupied"
    advance(c, clock, 30)                       # t ~ 41: 20 s scaled away with bag
    assert seat(c)["state"] == "potentially_unattended"
    advance(c, clock, 40)                       # past 60 s clip + 20 s hold -> loop
    assert seat(c)["state"] in ("available", "occupied")
    reasons = [r["reason"] for r in c.get("/api/log").json()]
    assert "replay restart" in reasons


def test_laptop_feed_takes_over_and_demo_resumes(env):
    c, clock = env
    advance(c, clock, 3)
    r = c.post("/api/ingest", headers={"Authorization": f"Bearer {TOKEN}"},
               json={"source": "Live", "seats": [{"seat_id": "P1", "person": True, "belongings": False}]})
    assert r.status_code == 200
    advance(c, clock, 5)
    assert seat(c)["source"] == "Live"          # demo does not overwrite a live laptop
    advance(c, clock, 12)                       # laptop silent > 10 s
    assert seat(c)["source"] == "Replay"
