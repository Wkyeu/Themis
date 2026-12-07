"""Themis API: holds current seat states, serves the student and staff views.

Run locally:  uvicorn backend.main:app --reload
Env:
  THEMIS_INGEST_TOKEN    shared secret the laptop detector sends (required in production)
  THEMIS_STAFF_PASSCODE  passcode for the staff view (required in production)
  THEMIS_SIMULATE        "1" to add clearly-labelled simulated filler seats
  THEMIS_DEMO_REPLAY     recordings/<clip>.csv: loop real detector output when no laptop is sending
  THEMIS_DEMO_TIME_SCALE time scale for that loop (default 60); THEMIS_DEMO_HOLD seconds to hold the end (default 30)
  THEMIS_DB              SQLite path (default themis.db)
  THEMIS_LLM_API_KEY     ILMUcode API key for the staff analytics assistant (assistant off without it)
  THEMIS_LLM_BASE_URL    LLM API base (default https://api.ilmu.ai/v1); THEMIS_LLM_MODEL (default ilmu-glm-5.3)
"""
from __future__ import annotations

import asyncio
import csv
import hmac
import io
import logging
import os
from datetime import timedelta
import re
import hashlib
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import analytics, assistant
from .db import StateLog
from .friends import Friends
from .hub import Hub
from .demo import Demo
from .points import Points
from .replay import DemoReplay

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "frontend"
log = logging.getLogger("uvicorn.error")  # shows up in uvicorn/Render logs

INGEST_TOKEN = os.environ.get("THEMIS_INGEST_TOKEN", "dev-token")
STAFF_PASSCODE = os.environ.get("THEMIS_STAFF_PASSCODE", "staff")
REPORT_COOLDOWN_S = 60.0
QR_SECRET = os.environ.get("THEMIS_QR_SECRET", "dev-qr-secret")
DEVICE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_FRAME_BYTES = 2_000_000


def clock() -> float:
    """Indirection so tests can control time."""
    return time.time()


def _flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")


def build_hub() -> Hub:
    hub = Hub(
        zones_dir=Path(os.environ.get("THEMIS_ZONES", ROOT / "zones")),
        log=StateLog(os.environ.get("THEMIS_DB", str(ROOT / "themis.db"))),
        simulate=_flag("THEMIS_SIMULATE"),
    )
    hub.alloc.hold_s = float(os.environ.get("THEMIS_HOLD_S", "300"))
    hub.load(clock())
    hub.tour = Demo(secret=QR_SECRET)
    hub.points = Points(os.environ.get("THEMIS_DB", str(ROOT / "themis.db")),
                        tz_hours=float(os.environ.get("THEMIS_TZ_HOURS", "8")))
    demo = os.environ.get("THEMIS_DEMO_REPLAY")
    if demo:
        path = Path(demo) if Path(demo).is_absolute() else ROOT / demo
        if not path.exists():
            log.warning("THEMIS_DEMO_REPLAY file not found: %s (demo replay off)", path)
        else:
            hub.demo = DemoReplay(path, clock(),
                                  time_scale=float(os.environ.get("THEMIS_DEMO_TIME_SCALE", "60")),
                                  hold=float(os.environ.get("THEMIS_DEMO_HOLD", "30")))
            unknown = [s for s in hub.demo.seats if s not in hub.seats or hub.seats[s].kind != "camera"]
            for s in unknown:
                del hub.demo.seats[s]
            if unknown:
                log.warning("demo replay ignores seats not in the camera zone: %s", unknown)
            log.info("demo replay on: %s (%d s loop) for %s", path.name, hub.demo.period, sorted(hub.demo.seats))
    return hub


async def _ticker(app: FastAPI):
    while True:
        await asyncio.sleep(1.0)
        hub: Hub = app.state.hub
        now = clock()
        if hub.tick(now):
            hub.broadcast(now)


@asynccontextmanager
async def lifespan(app: FastAPI):
    missing = [k for k in ("THEMIS_INGEST_TOKEN", "THEMIS_STAFF_PASSCODE") if not os.environ.get(k)]
    if missing and os.environ.get("RENDER"):
        # Never run publicly with the development secrets from the README.
        raise RuntimeError(f"Set {', '.join(missing)} in the Render dashboard before deploying.")
    if missing:
        log.warning("Using development ingest token / staff passcode. Set THEMIS_INGEST_TOKEN and THEMIS_STAFF_PASSCODE before deploying.")
    if not assistant.configured():
        log.warning("THEMIS_LLM_API_KEY not set: the staff analytics assistant (/api/staff/ask) will be disabled.")
    app.state.hub = build_hub()
    app.state.report_times = {}
    task = asyncio.create_task(_ticker(app))
    yield
    task.cancel()


app = FastAPI(title="Themis", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


def hub_of(request: Request) -> Hub:
    return request.app.state.hub


def _check(secret: str | None, expected: str) -> bool:
    return bool(secret) and hmac.compare_digest(secret.encode(), expected.encode())


# ---- pages ---------------------------------------------------------------

@app.get("/", include_in_schema=False)
def landing_page():
    return FileResponse(WEB / "landing.html")


@app.get("/signin", include_in_schema=False)
def signin_page():
    return FileResponse(WEB / "signin.html")


@app.get("/app", include_in_schema=False)
def student_page():
    """Student seat map. ?view=access opens the accessibility view."""
    return FileResponse(WEB / "index.html")


@app.get("/staff", include_in_schema=False)
def staff_page():
    return FileResponse(WEB / "staff.html")


@app.get("/leaderboard", include_in_schema=False)
def leaderboard_page():
    return FileResponse(WEB / "leaderboard.html")


@app.get("/friends", include_in_schema=False)
def friends_page():
    return FileResponse(WEB / "friends.html")


@app.get("/staff/qr", include_in_schema=False)
def staff_qr_page():
    return FileResponse(WEB / "staff-qr.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---- public read API -------------------------------------------------------

@app.get("/api/seats")
def seats(request: Request):
    return hub_of(request).snapshot(clock())


@app.get("/api/stream")
async def stream(request: Request):
    """Server-sent events: a full snapshot now, then one on every change."""
    hub = hub_of(request)
    q: asyncio.Queue = asyncio.Queue(maxsize=5)
    hub.subscribers.add(q)

    async def gen():
        import json
        try:
            yield f"data: {json.dumps(hub.snapshot(clock()))}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            hub.subscribers.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/log")
def state_log(request: Request, limit: int = 200, seat_id: str | None = None):
    return hub_of(request).log.recent(min(max(limit, 1), 5000), seat_id)


@app.get("/api/log.csv", response_class=PlainTextResponse)
def state_log_csv(request: Request):
    rows = hub_of(request).log.all()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["id", "seat_id", "old_state", "new_state", "ts", "reason", "source"])
    w.writeheader()
    w.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


# ---- detector ingest (laptop -> server) ------------------------------------

class SeatFacts(BaseModel):
    seat_id: str
    person: bool
    belongings: bool


class Ingest(BaseModel):
    source: Literal["Live", "Replay", "Simulated"]  # Simulated = scripted dev feed, labelled as such
    time_scale: float = Field(1.0, ge=1.0, le=600.0)
    seats: list[SeatFacts]


@app.post("/api/ingest")
def ingest(body: Ingest, request: Request, authorization: str | None = Header(None)):
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not _check(token, INGEST_TOKEN):
        raise HTTPException(401, "bad ingest token")
    hub = hub_of(request)
    now = clock()
    was_stale = {s.id for s in hub.seats.values() if s.stale}
    trs, unknown = hub.ingest(now, body.source, body.time_scale, [s.model_dump() for s in body.seats])
    now_stale = {s.id for s in hub.seats.values() if s.stale}
    if trs or was_stale != now_stale:
        hub.broadcast(now)
    return {"server_time": now, "transitions": [t.__dict__ for t in trs], "unknown_seats": unknown}


# ---- staff -----------------------------------------------------------------

def _require_staff(passcode: str | None, request: Request | None = None) -> str:
    """'full' for the real staff passcode, 'demo' for a demo visitor's limited staff access."""
    if _check(passcode, STAFF_PASSCODE):
        return "full"
    tour = request.app.state.hub.tour if request else None
    if tour and tour.staff_visitor(passcode):
        return "demo"
    raise HTTPException(401, "wrong staff passcode")


def _require_full_staff(passcode: str | None, request: Request) -> None:
    if _require_staff(passcode, request) != "full":
        raise HTTPException(403, "not available in the demo (needs the real staff passcode)")


@app.post("/api/staff/login")
def staff_login(request: Request, x_staff_passcode: str | None = Header(None)):
    return {"ok": True, "role": _require_staff(x_staff_passcode, request)}


@app.get("/api/staff/seats")
def staff_seats(request: Request, x_staff_passcode: str | None = Header(None)):
    _require_staff(x_staff_passcode, request)
    return hub_of(request).snapshot(clock(), staff=True)


@app.post("/api/staff/{seat_id}/{action}")
def staff_action(seat_id: str, action: Literal["verify", "confirm", "release"], request: Request,
                 x_staff_passcode: str | None = Header(None)):
    role = _require_staff(x_staff_passcode, request)
    seat = hub_of(request).seats.get(seat_id)
    if role == "demo" and (not seat or seat.kind != "simulated"):
        raise HTTPException(403, "in the demo, staff actions work on simulated seats only")
    return _apply(request, seat_id, action)


@app.get("/api/staff/analytics")
def staff_analytics(request: Request, hours: float = 24, x_staff_passcode: str | None = Header(None)):
    """Aggregates from the state log. hours=0 means everything logged."""
    _require_staff(x_staff_passcode, request)
    hub, now = hub_of(request), clock()
    rows = hub.log.all()
    if hours > 0:
        start = now - hours * 3600
    else:
        start = min((r["ts"] for r in rows), default=now - 3600)
    seats = {s.id: s.zone for s in hub.seats.values()}
    zones = [{"id": z["id"], "name": z["name"]} for z in hub.zones]
    return analytics.compute(rows, seats, zones, start, now)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=500)


DEMO_ASK_LIMIT = 10  # free questions per demo visitor; LLM calls cost money


@app.post("/api/staff/ask")
def staff_ask(body: Ask, request: Request, x_staff_passcode: str | None = Header(None)):
    """Staff analytics assistant: the LLM calls fixed query tools over the state log."""
    role = _require_staff(x_staff_passcode, request)
    if role == "demo":
        visitor = request.app.state.hub.tour.staff_visitor(x_staff_passcode)
        if request.app.state.hub.tour.ask_used(visitor) >= DEMO_ASK_LIMIT:
            raise HTTPException(429, "demo limit reached: the assistant answers a limited number of "
                                     "questions per demo. Sign in with the staff passcode to keep asking.")
    if not assistant.configured():
        raise HTTPException(503, "the assistant is not configured on this server (missing THEMIS_LLM_API_KEY)")
    hub, now = hub_of(request), clock()
    seats = {s.id: s.zone for s in hub.seats.values()}
    zones = [{"id": z["id"], "name": z["name"]} for z in hub.zones]
    try:
        out = assistant.answer(hub.log.all(), seats, zones, now, body.question)
    except HTTPException:
        raise
    except Exception as e:
        log.warning("assistant failed: %s", e)
        raise HTTPException(502, "the assistant service could not be reached; try again in a moment")
    if role == "demo":
        request.app.state.hub.tour.ask_charge(visitor)
    return out


# ---- staff camera panel (opt-in: the laptop runs cv.run --stream) -------------

@app.post("/api/ingest/frame")
async def ingest_frame(request: Request, zone: str, source: Literal["Live", "Replay"] = "Live",
                       authorization: str | None = Header(None)):
    """Latest annotated frame from the laptop. Kept in memory only, replaced by
    the next one, and dropped 30 s after the stream stops."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not _check(token, INGEST_TOKEN):
        raise HTTPException(401, "bad ingest token")
    body = await request.body()
    if len(body) > MAX_FRAME_BYTES:
        raise HTTPException(413, "frame too large")
    if not body.startswith(b"\xff\xd8"):
        raise HTTPException(415, "expected a JPEG")
    hub = hub_of(request)
    if not any(z["id"] == zone for z in hub.zones):
        raise HTTPException(404, "unknown zone")
    hub.frames[zone] = (body, clock(), source)
    return {"ok": True}


@app.get("/api/staff/cameras")
def staff_cameras(request: Request, x_staff_passcode: str | None = Header(None)):
    if _require_staff(x_staff_passcode, request) == "demo":
        return []                                   # no camera frames in the demo

    hub, now = hub_of(request), clock()
    names = {z["id"]: z["name"] for z in hub.zones}
    return [{"zone": z, "name": names.get(z, z), "age": round(now - ts, 1), "source": src}
            for z, (_, ts, src) in hub.frames.items()]


@app.get("/api/staff/cameras/{zone}/frame")
def staff_camera_frame(zone: str, request: Request, x_staff_passcode: str | None = Header(None)):
    _require_full_staff(x_staff_passcode, request)
    item = hub_of(request).frames.get(zone)
    if not item:
        raise HTTPException(404, "no camera stream for this zone")
    body, ts, src = item
    return Response(body, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Frame-Age": f"{clock() - ts:.1f}", "X-Frame-Source": src})


# ---- seat check-in, wishlist and relocation nudges ------------------------------------------
# Devices are anonymous random IDs made by the browser. No names, no accounts.

def seat_code(seat_id: str) -> str:
    """Code printed in a seat's QR, so checking in needs you to be at the desk."""
    return hmac.new(QR_SECRET.encode(), seat_id.encode(), hashlib.sha256).hexdigest()[:10]


def _device(x_device: str | None) -> str:
    if not x_device or not DEVICE_RE.match(x_device):
        raise HTTPException(400, "missing device id")
    return x_device


def _seat_or_404(hub: Hub, seat_id: str):
    if seat_id not in hub.seats:
        raise HTTPException(404, "unknown seat")
    return hub.seats[seat_id]


@app.get("/api/me")
def me(request: Request, x_device: str | None = Header(None)):
    return hub_of(request).alloc.me(_device(x_device), clock())


class CheckIn(BaseModel):
    k: str


@app.post("/api/seats/{seat_id}/checkin")
def checkin(seat_id: str, body: CheckIn, request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    _seat_or_404(hub, seat_id)
    if not hmac.compare_digest(body.k, seat_code(seat_id)):
        raise HTTPException(403, "this check-in link isn't valid; scan the QR code on the desk")
    try:
        hub.alloc.checkin(clock(), dev, seat_id, hub.views())
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.broadcast(clock())
    return hub.alloc.me(dev, clock())


@app.post("/api/checkout")
def checkout(request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    hub.alloc.checkout(dev)
    hub.broadcast(clock())
    return hub.alloc.me(dev, clock())


class Wish(BaseModel):
    priority: bool = False   # true when sent from the accessibility view


@app.post("/api/seats/{seat_id}/wishlist")
def wishlist_add(seat_id: str, body: Wish, request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    _seat_or_404(hub, seat_id)
    try:
        nudge = hub.alloc.wish(clock(), dev, seat_id, body.priority, hub.views())
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.broadcast(clock())
    return {"me": hub.alloc.me(dev, clock()), "asked": bool(nudge)}


@app.delete("/api/seats/{seat_id}/wishlist")
def wishlist_remove(seat_id: str, request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    hub.alloc.unwish(dev, seat_id)
    hub.broadcast(clock())
    return hub.alloc.me(dev, clock())


class NudgeReply(BaseModel):
    accept: bool


@app.post("/api/nudges/{nudge_id}")
def nudge_reply(nudge_id: int, body: NudgeReply, request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    try:
        n = hub.alloc.respond(clock(), dev, nudge_id, body.accept, hub.views())
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.broadcast(clock())
    return {"status": n.status, "new_seat": n.new_seat, "me": hub.alloc.me(dev, clock())}


# ---- friends (mutual, opt-in; seats shown only while checked in) ---------------------------

class FriendSync(BaseModel):
    name: str = Field("", max_length=60)
    paused: bool = False
    board: bool = True        # show my points on friends' leaderboards
    links: list[str] = Field(default_factory=list, max_length=60)


@app.post("/api/friends/sync")
def friends_sync(body: FriendSync, request: Request, x_device: str | None = Header(None)):
    """The phone re-announces its friendship links and gets back where friends are sitting."""
    dev, hub = _device(x_device), hub_of(request)
    hub.friends.sync(dev, body.name, body.paused, body.links, body.board)

    def seat_of(device):
        s = hub.alloc.seat_of(device)
        return (s, hub.alloc.checkins[s][1]) if s else None

    return {"friends": hub.friends.statuses(dev, seat_of), "me": seat_of(dev) and {"seat": seat_of(dev)[0]}}


@app.post("/api/leaderboard")
def leaderboard(body: FriendSync, request: Request, x_device: str | None = Header(None)):
    """Friends-only daily and weekly boards. Re-announces friendship links first, like /api/friends/sync."""
    dev, hub = _device(x_device), hub_of(request)
    hub.friends.sync(dev, body.name, body.paused, body.links, body.board)
    now = clock()
    pts = hub.points
    today = pts.day_of(now)
    week_start = today - timedelta(days=today.weekday())
    people = {dev: hub.friends.clean_name(body.name)}
    people.update({d: n for d, n in hub.friends.friends_of(dev).items() if hub.friends.on_board.get(d, True)})
    hist = pts.days(list(people), today - timedelta(days=120))

    def board(start):
        rows = [{"name": n, "me": d == dev, **Points.score(hist[d], start, today)} for d, n in people.items()]
        return sorted(rows, key=lambda r: (-r["points"], -r["minutes"], r["name"].lower()))

    seat = hub.alloc.seat_of(dev)
    state = hub.seats[seat].engine.state if seat else None
    held = pts.pending.get(seat, (None, 0.0))[1] if seat else 0.0
    return {
        "day": today.isoformat(), "week_start": week_start.isoformat(),
        "daily": board(today), "weekly": board(week_start),
        "me": {"seat": seat, "earning": bool(seat) and state in ("occupied", "available") and not hub.seats[seat].stale,
               "flagged": state in ("potentially_unattended", "under_verification"), "pending_minutes": round(held / 60),
               "total": Points.score(hist[dev], today - timedelta(days=120), today)["points"]},
    }


# ---- demo accounts ----------------------------------------------------------------------------------

class DemoStart(BaseModel):
    name: str = Field("You", max_length=60)


@app.post("/api/demo/start")
def demo_start(body: DemoStart, request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    if not dev.startswith("demo-") or hub.tour.is_bot(dev):
        raise HTTPException(400, "demo device ids start with 'demo-'")
    out = hub.tour.start(hub, dev, Friends.clean_name(body.name), clock())
    hub.broadcast(clock())
    return out


@app.post("/api/demo/end")
def demo_end(request: Request, x_device: str | None = Header(None)):
    dev, hub = _device(x_device), hub_of(request)
    hub.tour.end(hub, dev)
    hub.broadcast(clock())
    return {"ok": True}


@app.post("/api/demo/checkin/{seat_id}")
def demo_checkin(seat_id: str, request: Request, x_device: str | None = Header(None)):
    """Demo visitors check in without scanning a QR code."""
    dev, hub = _device(x_device), hub_of(request)
    if dev not in hub.tour.visitors:
        raise HTTPException(403, "demo check-in is only for demo visitors; start the demo again")
    _seat_or_404(hub, seat_id)
    try:
        hub.alloc.checkin(clock(), dev, seat_id, hub.views())
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.broadcast(clock())
    return hub.alloc.me(dev, clock())


@app.get("/api/qr")
def qr_svg(request: Request, data: str):
    """QR image for Themis links only (friend invites), so this isn't a general QR service."""
    base = str(request.base_url).rstrip("/")
    if len(data) > 600 or not data.startswith(base + "/"):
        raise HTTPException(400, "only Themis links can be turned into QR codes")
    import qrcode
    import qrcode.image.svg
    svg = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, border=2).to_string(encoding="unicode")
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@app.get("/api/staff/qr")
def staff_qr(request: Request, x_staff_passcode: str | None = Header(None)):
    """Printable check-in QR codes, one per seat."""
    _require_full_staff(x_staff_passcode, request)
    import qrcode
    import qrcode.image.svg
    hub = hub_of(request)
    base = str(request.base_url).rstrip("/")
    names = {z["id"]: z["name"] for z in hub.zones}
    out = []
    for s in hub.seats.values():
        url = f"{base}/app?checkin={s.id}&k={seat_code(s.id)}"
        svg = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=2).to_string(encoding="unicode")
        out.append({"seat": s.id, "label": s.label, "zone": names.get(s.zone, s.zone), "url": url, "svg": svg,
                    "priority": bool(s.access.get("priority_seat"))})
    return out


# ---- student report ----------------------------------------------------------

@app.post("/api/seats/{seat_id}/report")
def report(seat_id: str, request: Request):
    ip = request.client.host if request.client else "?"
    key = (ip, seat_id)
    now = clock()
    last = request.app.state.report_times.get(key)
    if last and now - last < REPORT_COOLDOWN_S:
        raise HTTPException(429, "you reported this seat a moment ago; staff have been notified")
    result = _apply(request, seat_id, "report")
    request.app.state.report_times[key] = now
    return result


def _apply(request: Request, seat_id: str, action: str):
    hub = hub_of(request)
    if seat_id not in hub.seats:
        raise HTTPException(404, "unknown seat")
    now = clock()
    try:
        tr = hub.action(now, seat_id, action)
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.broadcast(now)
    return {"transition": tr.__dict__}
