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


def test_demo_assistant_is_rate_limited(env):
    c, _, hub = env
    token = c.post("/api/demo/start", json={}, headers=VISITOR).json()["staff_token"]
    hdr = {"X-Staff-Passcode": token}
    body = {"question": "How many seats are in use?"}
    # without an LLM key the assistant is unavailable, but the demo is allowed to reach it
    r = c.post("/api/staff/ask", json=body, headers=hdr)
    assert r.status_code == 503 and "not configured" in r.json()["detail"]
    # a demo visitor only gets so many charged questions, however
    hub.tour._ask_used[hub.tour.staff_visitor(token)] = 10_000
    assert c.post("/api/staff/ask", json=body, headers=hdr).status_code == 429


def test_end_removes_sample_friends(env):
    c, _, hub = env
    d = c.post("/api/demo/start", json={}, headers=VISITOR).json()
    c.post("/api/demo/end", headers=VISITOR)
    s = c.post("/api/friends/sync", json={"links": [f["link"] for f in d["friends"]]}, headers=VISITOR).json()
    assert all(f["status"] == "pending" for f in s["friends"])
    assert c.post("/api/staff/login", headers={"X-Staff-Passcode": d["staff_token"]}).status_code == 401


def test_bot_seat_stays_occupied_and_swap_hands_it_to_the_visitor(env):
    c, clock, hub = env
    c.post("/api/demo/start", json={}, headers=VISITOR)
    mei = "demo-bot-mei-0001"

    def run(seconds):
        for _ in range(seconds):
            clock["t"] += 1
            hub.tick(clock["t"])

    run(5)
    seat = hub.alloc.seat_of(mei)
    assert seat and hub.seats[seat].access.get("priority_seat")          # Mei prefers a priority seat
    run(120)
    assert hub.alloc.seat_of(mei) == seat and hub.seats[seat].engine.state == "occupied"   # stays put, stays occupied

    for s in hub.seats.values():                                         # every other priority seat is taken
        if s.access.get("priority_seat") and s.id != seat and s.kind == "simulated":
            hub.sim.pin(s.id)
    run(3)
    r = c.post(f"/api/seats/{seat}/wishlist", json={"priority": True}, headers=VISITOR).json()
    assert r["asked"] is True
    run(12)                                                              # a seat frees up, Mei accepts and moves
    assert hub.alloc.seat_of(mei) not in (None, seat)
    run(10)                                                              # her old seat empties -> held for the visitor
    me = c.get("/api/me", headers=VISITOR).json()
    assert any(h["seat"] == seat for h in me["holds"])


def test_simulated_floor_never_gets_stuck_flagged(env):
    c, clock, hub = env
    for _ in range(1800):                                    # half an hour of simulated time
        clock["t"] += 1
        hub.tick(clock["t"])
    sim = [s for s in hub.seats.values() if s.kind == "simulated"]
    stuck = [s.id for s in sim if s.engine.state == "potentially_unattended"
             and clock["t"] - s.engine.state_since > hub.SIM_FLAG_TIMEOUT + 5]
    assert stuck == []
    assert any(s.engine.state != "potentially_unattended" for s in sim)


def test_demo_staff_check_is_left_to_them(env):
    c, clock, hub = env
    token = c.post("/api/demo/start", json={}, headers=VISITOR).json()["staff_token"]
    flagged = None
    for _ in range(600):
        clock["t"] += 1
        hub.tick(clock["t"])
        flagged = next((s for s in hub.seats.values() if s.kind == "simulated" and s.engine.state == "potentially_unattended"
                        and s.id not in hub.sim.pinned), None)
        if flagged:
            break
    assert flagged
    assert c.post(f"/api/staff/{flagged.id}/verify", headers={"X-Staff-Passcode": token}).status_code == 200
    for _ in range(120):
        clock["t"] += 1
        hub.tick(clock["t"])
    assert flagged.engine.state == "under_verification"     # the simulation didn't release it for them


def _run(clock, hub, seconds):
    for _ in range(seconds):
        clock["t"] += 1
        hub.tick(clock["t"])


def test_wishlisting_a_sample_friends_ordinary_seat_frees_it_for_the_visitor(env):
    c, clock, hub = env
    c.post("/api/demo/start", json={}, headers=VISITOR)
    _run(clock, hub, 5)
    arjun = "demo-bot-arjun-001"                                         # sits at an ordinary seat
    seat = hub.alloc.seat_of(arjun)
    assert seat and not hub.seats[seat].access.get("priority_seat")
    r = c.post(f"/api/seats/{seat}/wishlist", json={"priority": True}, headers=VISITOR)
    assert r.status_code == 200 and r.json()["asked"] is False          # no swap request for ordinary seats
    _run(clock, hub, 20)                                                 # he packs up, the seat frees and is held
    assert hub.alloc.seat_of(arjun) != seat
    me = c.get("/api/me", headers=VISITOR).json()
    assert any(h["seat"] == seat for h in me["holds"])
    _run(clock, hub, 120)                                                # he comes back, but not to the held seat
    assert hub.alloc.seat_of(arjun) not in (None, seat)


def test_mei_returns_to_a_priority_seat_after_a_swap(env):
    c, clock, hub = env
    c.post("/api/demo/start", json={}, headers=VISITOR)
    mei = "demo-bot-mei-0001"
    _run(clock, hub, 5)
    plain = next(s.id for s in hub.seats.values() if s.kind == "simulated"
                 and not s.access.get("priority_seat") and s.id not in hub.alloc.checkins)
    old = hub.alloc.seat_of(mei)
    hub.alloc.checkin(clock["t"], mei, plain, hub.views())               # as if she had accepted a swap
    hub.sim.unpin(old, clock["t"])
    hub.sim.pin(plain)
    _run(clock, hub, 60)
    assert hub.alloc.seat_of(mei) == plain                               # stays a while after moving
    _run(clock, hub, 200)                                                # then goes back once one is free
    now_at = hub.alloc.seat_of(mei)
    assert now_at and hub.seats[now_at].access.get("priority_seat")


def test_every_new_demo_starts_with_sample_friends_seated(env):
    """Exit and restart several times: leftovers from an earlier demo never block the next one."""
    c, clock, hub = env
    from backend.demo import BOTS
    mei = "demo-bot-mei-0001"
    v1, v2, v3 = ({"X-Device": f"demo-visitor-000{i}"} for i in (1, 2, 3))

    def all_seated():
        seats = {b: hub.alloc.seat_of(b) for b, _, _ in BOTS}
        assert all(seats.values()), seats
        assert hub.seats[seats[mei]].access.get("priority_seat"), seats

    # Demo 1: the accessibility visitor asks Mei to swap; she moves to an ordinary seat.
    c.post("/api/demo/start", json={}, headers=v1)
    _run(clock, hub, 5)
    seat = hub.alloc.seat_of(mei)
    for s in hub.seats.values():
        if s.access.get("priority_seat") and s.id != seat and s.kind == "simulated":
            hub.sim.pin(s.id)
    _run(clock, hub, 3)
    assert c.post(f"/api/seats/{seat}/wishlist", json={"priority": True}, headers=v1).json()["asked"] is True
    _run(clock, hub, 25)
    assert not hub.seats[hub.alloc.seat_of(mei)].access.get("priority_seat")
    c.post("/api/demo/end", headers=v1)
    assert not any(h.device == v1["X-Device"] for h in hub.alloc.holds.values())

    # Demo 2 straight away: Mei is back on a priority seat and checked in.
    c.post("/api/demo/start", json={}, headers=v2)
    all_seated()
    arjun = "demo-bot-arjun-001"
    c.post(f"/api/seats/{hub.alloc.seat_of(arjun)}/wishlist", json={"priority": False}, headers=v2)
    _run(clock, hub, 15)                                                 # Arjun packs up for a while
    assert hub.alloc.seat_of(arjun) is None
    c.post("/api/demo/end", headers=v2)

    # Demo 3 straight away: everyone is seated again.
    c.post("/api/demo/start", json={}, headers=v3)
    all_seated()
    _run(clock, hub, 30)
    all_seated()


def test_demo_always_has_one_seat_waiting_for_a_staff_check(env):
    c, clock, hub = env
    token = c.post("/api/demo/start", json={}, headers=VISITOR).json()["staff_token"]
    staff = {"X-Staff-Passcode": token}
    _run(clock, hub, 40)                                   # bag left, flagged after the sped-up timer
    first = hub.sim.staged
    assert first and not hub.seats[first].access.get("priority_seat")
    assert hub.seats[first].engine.state == "potentially_unattended"
    _run(clock, hub, 600)                                  # the simulation doesn't resolve it on its own
    assert hub.sim.staged == first and hub.seats[first].engine.state == "potentially_unattended"
    assert first not in {hub.alloc.seat_of(b) for b in ("demo-bot-mei-0001", "demo-bot-arjun-001", "demo-bot-sofia-001")}

    assert c.post(f"/api/staff/{first}/verify", headers=staff).status_code == 200
    _run(clock, hub, 60)
    assert hub.seats[first].engine.state == "under_verification"   # left for the visitor to finish
    assert c.post(f"/api/staff/{first}/release", headers=staff).status_code == 200
    assert hub.sim.staged is None
    _run(clock, hub, 30)
    assert hub.sim.staged is None                          # a short pause first
    _run(clock, hub, 60)
    second = hub.sim.staged
    assert second and second != first                     # then a bag is left at another seat
    assert hub.seats[second].engine.state == "potentially_unattended"

    # confirming (the owner was there) also counts as dealt with
    c.post(f"/api/staff/{second}/verify", headers=staff)
    c.post(f"/api/staff/{second}/confirm", headers=staff)
    assert hub.sim.staged is None
    _run(clock, hub, 10)
    assert hub.seats[second].engine.state == "occupied"


def test_no_staged_seat_without_demo_visitors(env):
    c, clock, hub = env
    _run(clock, hub, 60)
    assert hub.sim.staged is None
    c.post("/api/demo/start", json={}, headers=VISITOR)
    _run(clock, hub, 5)
    assert hub.sim.staged
    c.post("/api/demo/end", headers=VISITOR)
    _run(clock, hub, 2)
    assert hub.sim.staged is None
