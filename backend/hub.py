"""In-memory seat registry: one SeatEngine per seat, plus change broadcasting.

Seat metadata comes from zones/*.json. Current state lives in memory (the
engines); every transition is appended to the SQLite state log.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path

from engine import AVAILABLE, EngineConfig, SeatEngine, Transition, VERIFYING, UNATTENDED
from .allocation import Allocation
from .db import StateLog
from .demo import Demo
from .friends import Friends
from .points import Points
from .replay import DemoReplay
from .simulate import Simulator

CAMERA_SOURCES = ("Live", "Replay")
STALE_AFTER_S = 10.0
FRAME_DROP_S = 30.0


@dataclass
class Seat:
    id: str
    label: str
    zone: str
    floor: str
    map: dict
    access: dict
    kind: str                 # "camera" | "simulated" | "manual"
    engine: SeatEngine
    source: str               # Live | Replay | Simulated | Manual
    last_update: float | None = None
    ingest_last: float | None = None  # last time a laptop sent facts for this seat
    stale: bool = False


@dataclass
class Hub:
    zones_dir: Path
    log: StateLog
    simulate: bool = False
    sim_time_scale: float = 60.0
    zones: list[dict] = field(default_factory=list)
    seats: dict[str, Seat] = field(default_factory=dict)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    sim: Simulator | None = None
    demo: DemoReplay | None = None
    alloc: Allocation = field(default_factory=Allocation)
    friends: Friends = field(default_factory=Friends)
    points: Points | None = None
    tour: Demo | None = None          # demo accounts (bots, demo staff)
    _sim_checking: set = field(default_factory=set)
    _last_tick: float | None = None
    # Staff camera panel: latest JPEG per zone, in memory only (never written to disk).
    frames: dict[str, tuple[bytes, float, str]] = field(default_factory=dict)  # zone -> (jpeg, time, source)

    def load(self, now: float) -> None:
        for path in sorted(Path(self.zones_dir).glob("*.json")):
            z = json.loads(path.read_text(encoding="utf-8"))
            if z.get("simulated") and not self.simulate:
                continue
            self.zones.append({k: z.get(k) for k in ("id", "name", "floor", "map", "simulated")})
            for s in z["seats"]:
                declared = s.get("source", "Live")
                kind = {"Simulated": "simulated", "Manual": "manual"}.get(declared, "camera")
                cfg = EngineConfig(time_scale=self.sim_time_scale if kind == "simulated" else 1.0)
                eng = SeatEngine(s["id"], cfg)
                eng.step(now, False, False)
                self.seats[s["id"]] = Seat(
                    id=s["id"], label=s.get("label", s["id"]), zone=z["id"], floor=z.get("floor", ""),
                    map=s.get("map", {}), access=s.get("access", {}), kind=kind, engine=eng,
                    source=declared, stale=(kind == "camera"),
                )
        if self.simulate:
            sim_ids = [s.id for s in self.seats.values() if s.kind == "simulated"]
            self.sim = Simulator(sim_ids, now)

    # ---- snapshots --------------------------------------------------------
    def snapshot(self, now: float, staff: bool = False) -> dict:
        seats = []
        for s in self.seats.values():
            d = {
                "id": s.id, "label": s.label, "zone": s.zone, "floor": s.floor,
                "map": s.map, "access": s.access, "source": s.source, "stale": s.stale,
                "state": s.engine.state, "state_since": s.engine.state_since,
                "last_update": s.last_update,
            }
            d.update(self.alloc.seat_info(s.id))
            if staff:
                d["person"] = s.engine.person
                d["belongings"] = s.engine.belongings
                d["checked_in"] = s.id in self.alloc.checkins
            seats.append(d)
        return {"server_time": now, "zones": self.zones, "seats": seats}

    # ---- inputs -------------------------------------------------------------
    def ingest(self, now: float, source: str, time_scale: float, items: list[dict]) -> tuple[list[Transition], list[str]]:
        out, unknown = [], []
        for it in items:
            seat = self.seats.get(it["seat_id"])
            if seat is None or seat.kind != "camera":
                unknown.append(it["seat_id"])
                continue
            seat.source = source
            seat.engine.config.time_scale = time_scale
            seat.last_update = now
            seat.ingest_last = now
            seat.stale = False
            tr = seat.engine.step(now, it["person"], it["belongings"])
            if tr:
                self._record(tr, seat)
                out.append(tr)
        return out, unknown

    def action(self, now: float, seat_id: str, action: str) -> Transition:
        seat = self.seats[seat_id]
        if action == "report" and seat.kind == "camera" and seat.stale:
            raise ValueError("this seat's camera feed is offline; reports need a live or replay feed")
        tr = seat.engine.action(now, action)
        self._record(tr, seat)
        if action == "release" and self.sim:
            self.sim.released(seat_id, now)
        elif action == "confirm" and self.sim and seat_id == self.sim.staged:
            self.sim.unstage(now, owner_back=True)   # staff found the owner: they sit back down
        return tr

    def tick(self, now: float) -> bool:
        """Called about once a second. Returns True if anything visible changed."""
        changed = False
        for zone, (_, ts, _src) in list(self.frames.items()):
            if now - ts > FRAME_DROP_S:
                del self.frames[zone]  # stream stopped: forget the last frame
        for s in self.seats.values():
            if s.kind != "camera":
                continue
            if s.ingest_last is not None and now - s.ingest_last <= STALE_AFTER_S:
                continue  # a laptop is feeding this seat; it always takes priority
            if self.demo and s.id in self.demo.seats:
                changed |= self._play_demo(s, now)
            elif not s.stale and s.last_update and now - s.last_update > STALE_AFTER_S:
                s.stale = True
                changed = True
        if self.sim:
            changed |= self._resolve_sim_flags(now)
            for sid, (p, b) in self.sim.facts(now).items():
                seat = self.seats[sid]
                seat.last_update = now
                tr = seat.engine.step(now, p, b)
                if tr:
                    self._record(tr, seat)
                    changed = True
        if self.points:
            dt = 1.0 if self._last_tick is None else min(max(now - self._last_tick, 0.0), 5.0)
            for sid, (dev, _) in list(self.alloc.checkins.items()):
                s = self.seats.get(sid)
                if s:
                    self.points.accrue(dev, sid, s.engine.state, s.stale, dt * s.engine.config.time_scale, now)
        self._last_tick = now
        if self.tour:
            changed |= self.tour.tick(self, now)
        changed |= self.alloc.tick(now, self.views())
        for s in self.seats.values():
            if s.kind == "manual":
                tr = s.engine.step(now, False, s.engine.belongings)
                if tr:
                    self._record(tr, s)
                    changed = True
        return changed

    SIM_FLAG_TIMEOUT = 120.0      # a simulated flag resolves itself after about this long
    SIM_CHECK_TIME = 20.0         # simulated staff take this long to check before releasing
    # (only checks the simulation started: a real or demo staff member's check is left to them)

    def _resolve_sim_flags(self, now: float) -> bool:
        """Without this, simulated bags left behind stay flagged forever (only staff can clear a flag)
        and the simulated floor slowly fills with stuck seats. The owner either comes back or a
        simulated staff member checks and releases the seat; both are logged as Simulated."""
        changed = False
        for s in self.seats.values():
            if s.kind != "simulated" or s.id in self.sim.pinned or s.id == self.sim.staged:
                continue                      # the demo's staged seat waits for a staff member
            age = now - s.engine.state_since
            if s.engine.state == UNATTENDED and age > self.SIM_FLAG_TIMEOUT:
                if (hash((s.id, int(s.engine.state_since))) % 2) == 0:
                    self.sim.owner_returns(s.id, now)
                else:
                    self._record(s.engine.action(now, "verify"), s)
                    self._sim_checking.add(s.id)
                changed = True
            elif s.engine.state == VERIFYING and s.id in self._sim_checking and age > self.SIM_CHECK_TIME:
                self._sim_checking.discard(s.id)
                self._record(s.engine.action(now, "release"), s)
                self.sim.released(s.id, now)
                changed = True
        return changed

    def views(self) -> dict[str, dict]:
        """Per-seat facts the allocation rules need (state, priority, zone)."""
        return {s.id: {"state": s.engine.state, "stale": s.stale, "priority": bool(s.access.get("priority_seat")),
                       "zone": s.zone, "label": s.label} for s in self.seats.values()}

    def _play_demo(self, s: Seat, now: float) -> bool:
        changed = s.stale or s.source != "Replay"
        restarted, (p, b) = self.demo.facts(s.id, now)
        s.source = "Replay"
        s.stale = False
        s.last_update = now
        if restarted:
            old, cfg = s.engine.state, s.engine.config
            s.engine = SeatEngine(s.id, cfg)
            s.engine.step(now, False, False)
            if old != AVAILABLE:
                self._record(Transition(s.id, old, AVAILABLE, now, "replay restart"), s)
                changed = True
        s.engine.config.time_scale = self.demo.time_scale
        tr = s.engine.step(now, p, b)
        if tr:
            self._record(tr, s)
            changed = True
        return changed

    def _record(self, tr: Transition, seat: Seat) -> None:
        if self.points:
            flagged = (UNATTENDED, VERIFYING)
            if tr.reason == "replay restart" or (tr.old == VERIFYING and tr.new == AVAILABLE and tr.reason == "staff"):
                self.points.forfeit(tr.seat_id)
                if tr.reason == "staff":
                    self.alloc.checkins.pop(tr.seat_id, None)   # released by staff: the check-in ends
            elif tr.old in flagged and tr.new not in flagged:
                self.points.credit(tr.seat_id, tr.t)        # confirmed in use, or the owner came back
        self._record_log(tr, seat)

    def _record_log(self, tr: Transition, seat: Seat) -> None:
        self.log.add(tr.seat_id, tr.old, tr.new, tr.t, tr.reason, seat.source)

    # ---- broadcasting -------------------------------------------------------
    def broadcast(self, now: float) -> None:
        msg = json.dumps(self.snapshot(now))
        for q in list(self.subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    def flagged_count(self) -> int:
        return sum(1 for s in self.seats.values() if s.engine.state in (UNATTENDED, VERIFYING))
