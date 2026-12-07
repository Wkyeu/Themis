"""Seat check-in, wishlists, soft holds and gentle relocation nudges.

Everything here is keyed by an anonymous device ID (a random string the
browser makes and keeps). There are no names and no accounts, and the camera
pipeline is unchanged: it still only reports "person present / belongings
present". State is in memory only and resets when the server restarts.

- Check-in: scanning a seat's QR code ties a device to that seat. It ends on
  check-out, on checking in elsewhere, or when the camera has shown the seat
  Free for a short grace period.
- Wishlist: a device can line up for a seat that isn't free (max 3 seats).
  When the seat becomes free, the first in line (accessibility view first,
  then first come) gets a soft hold: the seat shows "Held" to everyone else
  for a few minutes. Nothing is enforced physically. If someone else sits
  down, the hold lapses and the holder goes back to the front of the line.
- Nudge: when a student in the accessibility view wishlists a priority seat,
  no priority seat is free, and the person in that seat has checked in, that
  person is asked once, gently, whether they'd move. If they say yes, Themis
  holds the best free non-priority seat for them. Declining has no
  consequence and the requester is never told who declined.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

AVAILABLE = "available"


@dataclass
class Entry:
    device: str
    priority: bool
    created: float


@dataclass
class Hold:
    device: str
    until: float
    reason: str          # "wishlist" | "relocation"
    entry: Entry | None = None


@dataclass
class Nudge:
    id: int
    seat: str
    requester: str
    sitter: str
    created: float
    status: str = "pending"   # pending | accepted | declined | no_seat | expired
    new_seat: str | None = None


@dataclass
class Allocation:
    hold_s: float = 300.0
    checkin_grace_s: float = 120.0
    nudge_ttl_s: float = 600.0
    nudge_cooldown_s: float = 600.0
    max_wishlist: int = 3
    checkins: dict[str, tuple[str, float]] = field(default_factory=dict)    # seat -> (device, since)
    queues: dict[str, list[Entry]] = field(default_factory=dict)            # seat -> line
    holds: dict[str, Hold] = field(default_factory=dict)                    # seat -> hold
    nudges: dict[int, Nudge] = field(default_factory=dict)
    last_nudge_by: dict[str, float] = field(default_factory=dict)           # requester device -> time
    nudged: set[tuple[str, float]] = field(default_factory=set)             # (seat, check-in since)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    # ---- helpers ------------------------------------------------------------------
    def seat_of(self, device: str) -> str | None:
        return next((s for s, (d, _) in self.checkins.items() if d == device), None)

    @staticmethod
    def _free(v: dict) -> bool:
        return v["state"] == AVAILABLE and not v["stale"]

    def _open(self, sid: str, v: dict) -> bool:
        """Free per the camera, not held, nobody checked in."""
        return self._free(v) and sid not in self.holds and sid not in self.checkins

    def _end_checkin(self, seat: str) -> None:
        self.checkins.pop(seat, None)

    def _drop_holds_for(self, device: str, keep: str | None = None) -> None:
        for sid, h in list(self.holds.items()):
            if h.device == device and sid != keep:
                del self.holds[sid]

    # ---- check-in ---------------------------------------------------------------------
    def checkin(self, now: float, device: str, seat: str, view: dict) -> None:
        h = self.holds.get(seat)
        if h and h.device != device:
            raise ValueError("this seat is held for another student for a few minutes")
        old = self.seat_of(device)
        if old and old != seat:
            self._end_checkin(old)
        prev = self.checkins.get(seat)
        if prev and prev[0] != device:
            # Someone new checked in here; the earlier check-in is stale.
            self._end_checkin(seat)
        if not prev or prev[0] != device:
            self.checkins[seat] = (device, now)
        self.holds.pop(seat, None)
        self._drop_holds_for(device)                 # they've got a seat; pass other holds on
        self.queues[seat] = [e for e in self.queues.get(seat, []) if e.device != device]

    def checkout(self, device: str) -> None:
        s = self.seat_of(device)
        if s:
            self._end_checkin(s)

    # ---- wishlist -----------------------------------------------------------------------
    def wish(self, now: float, device: str, seat: str, priority: bool, views: dict[str, dict]) -> Nudge | None:
        v = views[seat]
        if self.seat_of(device) == seat:
            raise ValueError("you're already checked in at this seat")
        if self._open(seat, v):
            raise ValueError("this seat is free right now, so you can go straight there")
        mine = [s for s, q in self.queues.items() if any(e.device == device for e in q)]
        if seat not in mine and len(mine) >= self.max_wishlist:
            raise ValueError(f"you can wishlist up to {self.max_wishlist} seats")
        q = self.queues.setdefault(seat, [])
        if not any(e.device == device for e in q):
            q.append(Entry(device, priority, now))
        return self._maybe_nudge(now, device, seat, priority, views)

    def unwish(self, device: str, seat: str) -> None:
        self.queues[seat] = [e for e in self.queues.get(seat, []) if e.device != device]
        h = self.holds.get(seat)
        if h and h.device == device:
            del self.holds[seat]

    def _maybe_nudge(self, now, device, seat, priority, views) -> Nudge | None:
        v = views[seat]
        ci = self.checkins.get(seat)
        if not (priority and v["priority"] and ci) or ci[0] == device:
            return None
        if any(views[s]["priority"] and self._open(s, w) for s, w in views.items()):
            return None                                  # a priority seat is free: no need to ask anyone
        if now - self.last_nudge_by.get(device, -1e9) < self.nudge_cooldown_s:
            return None
        if (seat, ci[1]) in self.nudged:
            return None                                  # ask each sitter at most once per sitting
        n = Nudge(next(self._ids), seat, device, ci[0], now)
        self.nudges[n.id] = n
        self.nudged.add((seat, ci[1]))
        self.last_nudge_by[device] = now
        return n

    # ---- responding to a nudge -------------------------------------------------------------
    def respond(self, now: float, device: str, nudge_id: int, accept: bool, views: dict[str, dict]) -> Nudge:
        n = self.nudges.get(nudge_id)
        if not n or n.sitter != device or n.status != "pending":
            raise ValueError("this request is no longer open")
        if not accept:
            n.status = "declined"
            return n
        zone = views[n.seat]["zone"]
        options = sorted((s for s, v in views.items() if not v["priority"] and self._open(s, v)),
                         key=lambda s: (views[s]["zone"] != zone, views[s]["label"]))
        if not options:
            n.status = "no_seat"
            return n
        n.status, n.new_seat = "accepted", options[0]
        self.holds[n.new_seat] = Hold(device, now + self.hold_s, "relocation")
        return n

    # ---- time passes -----------------------------------------------------------------------------
    def tick(self, now: float, views: dict[str, dict]) -> bool:
        changed = False
        for sid, h in list(self.holds.items()):
            v = views.get(sid)
            taken = v is not None and not self._free(v) and self.checkins.get(sid, ("",))[0] != h.device
            if now > h.until or taken or v is None:
                del self.holds[sid]
                changed = True
                if taken and h.entry:                    # someone else sat down: back to the front of the line
                    self.queues.setdefault(sid, []).insert(0, h.entry)
        for sid, (dev, since) in list(self.checkins.items()):
            v = views.get(sid)
            if v is None or (self._free(v) and now - since > self.checkin_grace_s):
                self._end_checkin(sid)
                changed = True
        for sid, q in self.queues.items():
            v = views.get(sid)
            if q and v and self._open(sid, v):
                q.sort(key=lambda e: (not e.priority, e.created))
                e = q.pop(0)
                self.holds[sid] = Hold(e.device, now + self.hold_s, "wishlist", e)
                changed = True
        for n in self.nudges.values():
            if n.status == "pending" and now - n.created > self.nudge_ttl_s:
                n.status = "expired"
                changed = True
        return changed

    # ---- views -------------------------------------------------------------------------------------
    def seat_info(self, seat: str) -> dict:
        h = self.holds.get(seat)
        return {"held": bool(h), "held_until": h.until if h else None, "waitlist": len(self.queues.get(seat, []))}

    def me(self, device: str, now: float | None = None) -> dict:
        seat = self.seat_of(device)
        wl = []
        for sid, q in self.queues.items():
            ordered = sorted(q, key=lambda e: (not e.priority, e.created))
            for i, e in enumerate(ordered):
                if e.device == device:
                    wl.append({"seat": sid, "position": i + 1})
        pending = next((n for n in self.nudges.values() if n.sitter == device and n.status == "pending"), None)
        asked = {}
        for n in self.nudges.values():
            if n.requester == device:
                # Gentle by design: the requester learns when someone offers, never who declined.
                asked[n.seat] = "offered" if n.status == "accepted" else "asked"
        recent = (lambda n: True) if now is None else (lambda n: now - n.created <= self.nudge_ttl_s)
        relocated = next((n for n in sorted(self.nudges.values(), key=lambda n: -n.created)
                          if n.sitter == device and n.status in ("accepted", "no_seat") and recent(n)), None)
        return {
            "checkin": {"seat": seat, "since": self.checkins[seat][1]} if seat else None,
            "wishlist": wl,
            "holds": [{"seat": s, "until": h.until, "reason": h.reason} for s, h in self.holds.items() if h.device == device],
            "nudge": {"id": pending.id, "seat": pending.seat} if pending else None,
            "asked": [{"seat": s, "status": st} for s, st in asked.items()],
            "relocation": {"status": relocated.status, "seat": relocated.new_seat} if relocated else None,
        }
