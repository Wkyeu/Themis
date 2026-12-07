"""Check-in, wishlist, holds and nudges through the HTTP API."""
import importlib

import pytest
from fastapi.testclient import TestClient

TOKEN, PASS = "test-token", "test-pass"
SITTER, ACC, OTHER = {"X-Device": "sitter-device-1"}, {"X-Device": "access-device-1"}, {"X-Device": "other-device-1"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", TOKEN)
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", PASS)
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("THEMIS_QR_SECRET", "s3cret")
    monkeypatch.delenv("THEMIS_SIMULATE", raising=False)
    monkeypatch.delenv("THEMIS_DEMO_REPLAY", raising=False)
    import backend.main as m
    m = importlib.reload(m)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "clock", lambda: clock["t"])
    with TestClient(m.app) as c:
        yield c, clock, m


def feed(c, clock, seconds, person, belongings):
    for _ in range(int(seconds * 2)):
        c.post("/api/ingest", headers={"Authorization": f"Bearer {TOKEN}"},
               json={"source": "Replay", "time_scale": 60,
                     "seats": [{"seat_id": "P1", "person": person, "belongings": belongings}]})
        clock["t"] += 0.5
        c.app.state.hub.tick(clock["t"])


def seat(c):
    return next(s for s in c.get("/api/seats").json()["seats"] if s["id"] == "P1")


def test_checkin_needs_the_seat_code_and_a_device(env):
    c, _, m = env
    assert c.post("/api/seats/P1/checkin", json={"k": "wrong"}, headers=SITTER).status_code == 403
    assert c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}).status_code == 400
    r = c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=SITTER)
    assert r.status_code == 200 and r.json()["checkin"]["seat"] == "P1"


def test_wishlist_hold_and_nudge_flow(env):
    c, clock, m = env
    feed(c, clock, 2, True, True)                                   # someone sits at P1
    c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=SITTER)
    r = c.post("/api/seats/P1/wishlist", json={"priority": True}, headers=ACC).json()
    assert r["asked"] is True                                        # P1 is the only priority seat
    nudge = c.get("/api/me", headers=SITTER).json()["nudge"]
    assert nudge["seat"] == "P1"
    reply = c.post(f"/api/nudges/{nudge['id']}", json={"accept": True}, headers=SITTER).json()
    assert reply["status"] == "no_seat"                              # no other seat to move to in this zone
    assert seat(c)["waitlist"] == 1

    c.post("/api/checkout", headers=SITTER)
    feed(c, clock, 5, False, False)                                  # sitter leaves; seat goes Free
    s = seat(c)
    assert s["state"] == "available" and s["held"] is True          # held for the accessibility student
    assert c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=OTHER).status_code == 409
    assert c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=ACC).status_code == 200
    assert seat(c)["held"] is False


def test_staff_qr_codes(env):
    c, _, m = env
    assert c.get("/api/staff/qr").status_code == 401
    qr = c.get("/api/staff/qr", headers={"X-Staff-Passcode": PASS}).json()
    p1 = next(q for q in qr if q["seat"] == "P1")
    assert p1["url"].endswith(f"/app?checkin=P1&k={m.seat_code('P1')}") and p1["svg"].startswith("<svg")


def test_friends_see_each_others_seat_only_while_checked_in(env):
    c, clock, m = env
    link = "friendlink-1234567890ab"
    a = c.post("/api/friends/sync", json={"name": "Alice", "links": [link]}, headers=SITTER).json()
    assert a["friends"] == [{"link": link, "status": "pending"}]
    b = c.post("/api/friends/sync", json={"name": "Bob", "links": [link]}, headers=ACC).json()
    assert b["friends"][0]["name"] == "Alice" and b["friends"][0]["status"] == "away"
    feed(c, clock, 2, True, True)
    c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=SITTER)
    b = c.post("/api/friends/sync", json={"name": "Bob", "links": [link]}, headers=ACC).json()
    assert b["friends"][0]["status"] == "seated" and b["friends"][0]["seat"] == "P1"
    c.post("/api/friends/sync", json={"name": "Alice", "paused": True, "links": [link]}, headers=SITTER)
    b = c.post("/api/friends/sync", json={"name": "Bob", "links": [link]}, headers=ACC).json()
    assert b["friends"][0]["status"] == "away"                     # paused looks like away


def test_qr_endpoint_only_encodes_themis_links(env):
    c, _, _ = env
    assert c.get("/api/qr", params={"data": "https://evil.example/x"}).status_code == 400
    r = c.get("/api/qr", params={"data": "http://testserver/friends?invite=abc"})
    assert r.status_code == 200 and r.text.startswith("<svg")


def board(c, headers, name, links):
    return c.post("/api/leaderboard", json={"name": name, "links": links}, headers=headers).json()


def test_leaderboard_friends_only_and_release_forfeits_flagged_time(env):
    c, clock, m = env
    link = "friendlink-board-000001"
    board(c, ACC, "Bob", [link])
    feed(c, clock, 1, True, True)
    c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=SITTER)
    feed(c, clock, 10, True, True)                       # 10 s at x60 = 10 study minutes
    a = board(c, SITTER, "Alice", [link])
    me = next(r for r in a["daily"] if r["me"])
    assert me["minutes"] >= 9 and me["points"] >= 1 and a["me"]["earning"] is True
    assert [r["name"] for r in a["daily"]] == ["Alice", "Bob"]            # friends only, ranked
    assert board(c, OTHER, "Mallory", [])["daily"] == [{"name": "Mallory", "me": True, "points": 0, "minutes": 0, "streak": 0}]

    before = me["minutes"]
    feed(c, clock, 30, False, True)                      # walks away, bag stays -> flagged
    a = board(c, SITTER, "Alice", [link])
    assert a["me"]["flagged"] is True and a["me"]["pending_minutes"] > 0
    hdr = {"X-Staff-Passcode": PASS}
    c.post("/api/staff/P1/verify", headers=hdr)
    c.post("/api/staff/P1/release", headers=hdr)        # staff confirm hogging
    a = board(c, SITTER, "Alice", [link])
    after = next(r for r in a["daily"] if r["me"])["minutes"]
    assert after <= before + 21                          # only the 20 min before the flag can count
    assert a["me"]["seat"] is None                       # check-in ended by the release


def test_staff_confirm_credits_flagged_time(env):
    c, clock, m = env
    feed(c, clock, 1, True, True)
    c.post("/api/seats/P1/checkin", json={"k": m.seat_code("P1")}, headers=SITTER)
    feed(c, clock, 30, False, True)                      # flagged, time held
    held = board(c, SITTER, "Alice", [])["me"]["pending_minutes"]
    hdr = {"X-Staff-Passcode": PASS}
    c.post("/api/staff/P1/verify", headers=hdr)
    c.post("/api/staff/P1/confirm", headers=hdr)
    a = board(c, SITTER, "Alice", [])
    assert held > 0 and a["me"]["pending_minutes"] == 0 and a["daily"][0]["minutes"] >= held
