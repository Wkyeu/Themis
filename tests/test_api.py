"""Full loop through the HTTP API with a controlled clock (no video, no sleeping)."""
import importlib

import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token"
PASS = "test-pass"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", TOKEN)
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", PASS)
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("THEMIS_SIMULATE", raising=False)
    import backend.main as m
    m = importlib.reload(m)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "clock", lambda: clock["t"])
    with TestClient(m.app) as c:
        yield c, clock


def push(c, person, belongings, seat="P1", scale=60):
    r = c.post("/api/ingest", headers={"Authorization": f"Bearer {TOKEN}"},
               json={"source": "Replay", "time_scale": scale,
                     "seats": [{"seat_id": seat, "person": person, "belongings": belongings}]})
    assert r.status_code == 200, r.text
    return r.json()


def state(c, seat="P1"):
    return next(s for s in c.get("/api/seats").json()["seats"] if s["id"] == seat)


def run(c, clock, seconds, person, belongings, step=0.5):
    for _ in range(int(seconds / step)):
        push(c, person, belongings)
        clock["t"] += step


def test_full_loop(env):
    c, clock = env
    s = state(c)
    assert s["stale"] is True and s["state"] == "available"

    run(c, clock, 2, True, True)                    # sits with a bag
    assert state(c)["state"] == "occupied"
    assert state(c)["source"] == "Replay"

    run(c, clock, 25, False, True)                  # walks away, bag stays (20 min @ x60)
    assert state(c)["state"] == "potentially_unattended"

    hdr = {"X-Staff-Passcode": PASS}
    assert c.post("/api/staff/P1/verify").status_code == 401
    assert c.post("/api/staff/P1/release", headers=hdr).status_code == 409
    assert c.post("/api/staff/P1/verify", headers=hdr).status_code == 200
    assert state(c)["state"] == "under_verification"
    assert c.post("/api/staff/P1/release", headers=hdr).status_code == 200
    assert state(c)["state"] == "available"

    log = c.get("/api/log").json()
    assert [r["new_state"] for r in reversed(log)] == [
        "occupied", "potentially_unattended", "under_verification", "available"]
    assert {r["reason"] for r in log} == {"detector", "timer", "staff"}


def test_ingest_rejects_bad_token_and_unknown_seats(env):
    c, _ = env
    r = c.post("/api/ingest", headers={"Authorization": "Bearer nope"},
               json={"source": "Live", "seats": []})
    assert r.status_code == 401
    assert push(c, True, False, seat="ZZ")["unknown_seats"] == ["ZZ"]


def test_staff_snapshot_has_facts_public_does_not(env):
    c, _ = env
    push(c, True, True)
    pub = state(c)
    assert "person" not in pub and "belongings" not in pub
    staff = c.get("/api/staff/seats", headers={"X-Staff-Passcode": PASS}).json()
    assert next(s for s in staff["seats"] if s["id"] == "P1")["person"] is True


def test_report_requires_feed_and_is_rate_limited(env):
    c, clock = env
    assert c.post("/api/seats/P1/report").status_code == 409      # feed offline
    run(c, clock, 2, True, True)
    run(c, clock, 3, False, True)                                  # away, not yet flagged
    assert c.post("/api/seats/P1/report").status_code == 200
    assert state(c)["state"] == "potentially_unattended"
    assert c.post("/api/seats/P1/report").status_code == 429


def test_feed_goes_stale(env):
    c, clock = env
    push(c, False, False)
    assert state(c)["stale"] is False
    clock["t"] += 11
    c.app.state.hub.tick(clock["t"])
    assert state(c)["stale"] is True


def test_analytics_staff_only_and_reflects_log(env):
    c, clock = env
    assert c.get("/api/staff/analytics").status_code == 401
    run(c, clock, 2, True, True)
    run(c, clock, 25, False, True)                  # flagged
    a = c.get("/api/staff/analytics?hours=1", headers={"X-Staff-Passcode": PASS}).json()
    assert a["kpis"]["flags"] == 1
    assert a["outcomes"]["by_zone"]["proto"]["Still open"] == 1
    assert a["sources"].get("Replay", 0) >= 2


def test_pages_routes(env):
    c, _ = env
    assert "Find a seat that" in c.get("/").text
    assert "Sign in to Themis" in c.get("/signin").text
    app = c.get("/app?view=access")
    assert app.status_code == 200 and "switch-view" in app.text
    assert c.get("/staff").status_code == 200


def test_priority_flag_reaches_public_snapshot(env):
    c, _ = env
    p1 = next(s for s in c.get("/api/seats").json()["seats"] if s["id"] == "P1")
    assert p1["access"].get("priority_seat") is True
