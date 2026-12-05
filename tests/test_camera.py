"""Staff camera panel: frames are token-gated in, passcode-gated out, memory only."""
import importlib

import pytest
from fastapi.testclient import TestClient

TOKEN, PASS = "test-token", "test-pass"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100 + b"\xff\xd9"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THEMIS_INGEST_TOKEN", TOKEN)
    monkeypatch.setenv("THEMIS_STAFF_PASSCODE", PASS)
    monkeypatch.setenv("THEMIS_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("THEMIS_SIMULATE", raising=False)
    monkeypatch.delenv("THEMIS_DEMO_REPLAY", raising=False)
    import backend.main as m
    m = importlib.reload(m)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "clock", lambda: clock["t"])
    with TestClient(m.app) as c:
        yield c, clock, tmp_path


def upload(c, body=JPEG, token=TOKEN, zone="proto"):
    return c.post(f"/api/ingest/frame?zone={zone}", content=body,
                  headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"})


def test_frame_roundtrip_staff_only(env):
    c, _, _ = env
    assert upload(c, token="nope").status_code == 401
    assert upload(c).status_code == 200
    assert c.get("/api/staff/cameras/proto/frame").status_code == 401          # no passcode
    r = c.get("/api/staff/cameras/proto/frame", headers={"X-Staff-Passcode": PASS})
    assert r.status_code == 200 and r.content == JPEG
    assert r.headers["cache-control"] == "no-store"
    cams = c.get("/api/staff/cameras", headers={"X-Staff-Passcode": PASS}).json()
    assert cams[0]["zone"] == "proto"


def test_replay_frames_are_labelled_replay(env):
    c, _, _ = env
    r = c.post("/api/ingest/frame?zone=proto&source=Replay", content=JPEG,
               headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "image/jpeg"})
    assert r.status_code == 200
    f = c.get("/api/staff/cameras/proto/frame", headers={"X-Staff-Passcode": PASS})
    assert f.headers["x-frame-source"] == "Replay"
    assert c.get("/api/staff/cameras", headers={"X-Staff-Passcode": PASS}).json()[0]["source"] == "Replay"


def test_rejects_non_jpeg_unknown_zone_and_oversize(env):
    c, _, _ = env
    assert upload(c, body=b"not an image").status_code == 415
    assert upload(c, zone="nowhere").status_code == 404
    assert upload(c, body=b"\xff\xd8" + b"0" * 2_000_001).status_code == 413


def test_frames_forgotten_after_stream_stops_and_never_on_disk(env):
    c, clock, tmp = env
    upload(c)
    clock["t"] += 31
    c.app.state.hub.tick(clock["t"])
    r = c.get("/api/staff/cameras/proto/frame", headers={"X-Staff-Passcode": PASS})
    assert r.status_code == 404
    assert not any(p.suffix in (".jpg", ".jpeg") for p in tmp.rglob("*"))


def test_public_api_never_exposes_frames(env):
    c, _, _ = env
    upload(c)
    assert "frame" not in c.get("/api/seats").text.lower()
