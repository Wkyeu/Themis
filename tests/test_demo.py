"""Demo accounts: sample friends, active leaderboard, QR-free check-in, limited staff access."""
import importlib

import pytest
from fastapi.testclient import TestClient

VISITOR = {"X-Device": "demo-visitor-0001"}
REAL = {"X-Device": "real-student-0001"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", "t")
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", "real-pass")
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("THEMIS_SIMULATE", "1")
    monkeypatch.delenv("THEMIS_DEMO_REPLAY", raising=False)
    import backend.main as m
    m = importlib.reload(m)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "clock", lambda: clock["t"])
    with TestClient(m.app) as c:
        hub = c.app.state.hub
        for _ in range(200):                      # let the simulated floor fill up
            clock["t"] += 1
            hub.tick(clock["t"])
        yield c, clock, hub


def test_only_demo_ids_can_start_and_get_sample_friends(env):
    c, _, hub = env
    assert c.post("/api/demo/start", json={"name": "Judge"}, headers=REAL).status_code == 400
    d = c.post("/api/demo/start", json={"name": "Judge"}, headers=VISITOR).json()
    names = sorted(f["name"] for f in d["friends"])
    assert names == ["Arjun", "Mei", "Sofia"]
    s = c.post("/api/friends/sync", json={"name": "Judge", "links": [f["link"] for f in d["friends"]]}, headers=VISITOR).json()
    assert sorted(f["name"] for f in s["friends"]) == names
    assert any(hub.alloc.seat_of(b) for b, _, _ in __import__("backend.demo", fromlist=["BOTS"]).BOTS)


def test_leaderboard_is_active_and_streak_started(env):
    c, _, _ = env
    d = c.post("/api/demo/start", json={"name": "Judge"}, headers=VISITOR).json()
    b = c.post("/api/leaderboard", json={"name": "Judge", "links": [f["link"] for f in d["friends"]]}, headers=VISITOR).json()
    assert len(b["weekly"]) == 4 and all(r["points"] > 0 for r in b["weekly"] if not r["me"])
    me = next(r for r in b["daily"] if r["me"])
    assert me["streak"] == 2                      # yesterday and the day before: keep it going today


def test_demo_checkin_without_qr_only_for_demo_visitors(env):
    c, _, hub = env
    c.post("/api/demo/start", json={}, headers=VISITOR)
    free = next(s for s in hub.seats.values() if s.kind == "simulated" and s.id not in hub.alloc.checkins)
    free.engine.state = "available"               # make sure there is a free seat right now
    assert c.post(f"/api/demo/checkin/{free.id}", headers=REAL).status_code == 403
    r = c.post(f"/api/demo/checkin/{free.id}", headers=VISITOR)
    assert r.status_code == 200 and r.json()["checkin"]["seat"] == free.id


def test_demo_staff_is_limited(env):
    c, _, _ = env
    token = c.post("/api/demo/start", json={}, headers=VISITOR).json()["staff_token"]
    hdr = {"X-Staff-Passcode": token}
    assert c.post("/api/staff/login", headers=hdr).json()["role"] == "demo"
    assert c.get("/api/staff/analytics", headers=hdr).status_code == 200
    assert c.post("/api/staff/P1/verify", headers=hdr).status_code == 403          # real camera seat
    assert c.get("/api/staff/qr", headers=hdr).status_code == 403                  # no real check-in codes
    assert c.get("/api/staff/cameras", headers=hdr).json() == []                   # no footage
    assert c.get("/api/staff/cameras/proto/frame", headers=hdr).status_code == 403
    assert c.post("/api/staff/login", headers={"X-Staff-Passcode": "demo-staff:someone-else"}).status_code == 401


def test_end_removes_sample_friends(env):
    c, _, hub = env
    d = c.post("/api/demo/start", json={}, headers=VISITOR).json()
    c.post("/api/demo/end", headers=VISITOR)
    s = c.post("/api/friends/sync", json={"links": [f["link"] for f in d["friends"]]}, headers=VISITOR).json()
    assert all(f["status"] == "pending" for f in s["friends"])
    assert c.post("/api/staff/login", headers={"X-Staff-Passcode": d["staff_token"]}).status_code == 401
