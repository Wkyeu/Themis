"""Demo mode: try every feature without QR codes, friends or a staff passcode.

- A demo visitor's browser keeps a separate demo identity (see common.js), so
  starting or ending a demo never touches their real friends or points.
- Three sample friends (bots) are shared by all demo visitors. They check in at
  simulated seats, earn points, and accept a swap request after a few seconds.
  They are only ever friends with demo devices, so real students never see them.
- Demo visitors can check in to any free seat without scanning a QR code.
- Demo staff access is limited: actions only on simulated seats, no camera
  frames, no printable check-in QR codes, and a small number of assistant
  (Ask the data) questions — LLM calls cost money.

Friendship links are derived from the visitor's device ID, so a demo survives
the server restarting: starting again recreates the same links.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field

BOTS = [
    # device id, display name, prefers a priority seat (so the swap request can be tried)
    ("demo-bot-mei-0001", "Mei", True),
    ("demo-bot-arjun-001", "Arjun", False),
    ("demo-bot-sofia-001", "Sofia", False),
]
BOT_HISTORY = {  # seconds studied on days ago 0..6, for an active leaderboard
    "demo-bot-mei-0001": [5400, 3600, 2700, 3000, 0, 1800, 2400],
    "demo-bot-arjun-001": [3000, 4800, 0, 2000, 3600, 0, 0],
    "demo-bot-sofia-001": [1800, 1900, 2200, 2500, 2600, 3000, 1850],
}
VISITOR_HISTORY = [0, 2400, 2100]   # the visitor: a 2-day streak to keep going
STAFF_PREFIX = "demo-staff:"


@dataclass
class Demo:
    secret: str
    visitors: set[str] = field(default_factory=set)
    bot_links: dict[str, list[str]] = field(default_factory=dict)     # bot -> links to visitors
    _nudge_seen: dict[int, float] = field(default_factory=dict)
    _vacated: set[int] = field(default_factory=set)
    _last_tick: float = 0.0
    _ask_used: dict[str, int] = field(default_factory=dict)   # demo staff questions, rate-limited (LLM cost)

    def is_bot(self, device: str) -> bool:
        return any(device == b[0] for b in BOTS)

    def link(self, visitor: str, bot: str) -> str:
        return "demo-" + hmac.new(self.secret.encode(), f"{visitor}|{bot}".encode(), hashlib.sha256).hexdigest()[:24]

    def staff_token(self, visitor: str) -> str:
        return STAFF_PREFIX + visitor

    def staff_visitor(self, token: str | None) -> str | None:
        if token and token.startswith(STAFF_PREFIX) and token[len(STAFF_PREFIX):] in self.visitors:
            return token[len(STAFF_PREFIX):]
        return None

    def ask_used(self, visitor: str) -> int:
        """Questions this demo visitor has put to the staff assistant. Counted after the LLM
        actually answers, so retried failures don't burn a demo visitor's allowance."""
        return self._ask_used.get(visitor, 0)

    def ask_charge(self, visitor: str) -> None:
        self._ask_used[visitor] = self._ask_used.get(visitor, 0) + 1

    # ---- start / end -------------------------------------------------------------------------
    def start(self, hub, visitor: str, name: str, now: float) -> dict:
        self.visitors.add(visitor)
        friends = []
        for bot, bot_name, _ in BOTS:
            l = self.link(visitor, bot)
            links = self.bot_links.setdefault(bot, [])
            if l not in links:
                links.append(l)
            hub.friends.sync(bot, bot_name, False, links, True, max_links=10_000)
            friends.append({"link": l, "name": bot_name})
        if hub.points:
            week_ago = hub.points.day_of(now - 6 * 86400)
            seeded = hub.points.days([b[0] for b in BOTS] + [visitor], week_ago)
            for bot, hist in BOT_HISTORY.items():
                if not seeded[bot]:                      # only once, even across restarts
                    for ago, sec in enumerate(hist):
                        hub.points.add(bot, sec, now - ago * 86400)
            if not seeded[visitor]:
                for ago, sec in enumerate(VISITOR_HISTORY):
                    hub.points.add(visitor, sec, now - ago * 86400)
            hub.points.flush(now)
        self.place_bots(hub, now)
        return {"friends": friends, "staff_token": self.staff_token(visitor), "name": name}

    def end(self, hub, visitor: str) -> None:
        self.visitors.discard(visitor)
        for bot, bot_name, _ in BOTS:
            l = self.link(visitor, bot)
            links = self.bot_links.get(bot, [])
            if l in links:
                links.remove(l)
                hub.friends.sync(bot, bot_name, False, links, True, max_links=10_000)
        hub.friends.sync(visitor, "", False, [], False)
        hub.alloc.checkout(visitor)

    # ---- keep the sample friends busy ----------------------------------------------------------
    def place_bots(self, hub, now: float) -> None:
        """Seat each sample friend at a simulated seat and keep that seat occupied while they're there,
        so the map, the Friends tab and the swap flow always agree."""
        sim = hub.sim
        views = hub.views()
        taken = set(hub.alloc.checkins) | set(hub.alloc.holds)
        for bot, _, wants_priority in BOTS:
            here = hub.alloc.seat_of(bot)
            if here:
                if sim:
                    sim.pin(here)
                continue
            options = [sid for sid, v in views.items()
                       if sid not in taken and not v["stale"] and hub.seats[sid].kind == "simulated"
                       and v["state"] in ("available", "occupied")]
            # their preferred kind of seat first, then a seat someone is already using (no visible jump), then by label
            options.sort(key=lambda s: (views[s]["priority"] != wants_priority, views[s]["state"] != "occupied", views[s]["label"]))
            if options:
                sid = options[0]
                hub.alloc.checkins[sid] = (bot, now)
                taken.add(sid)
                if sim:
                    sim.pin(sid)
        if sim:   # seats no sample friend is sitting at any more go back to normal simulation
            seated = {hub.alloc.seat_of(b) for b, _, _ in BOTS}
            for sid in list(sim.pinned - seated):
                sim.unpin(sid, now)

    def tick(self, hub, now: float) -> bool:
        changed = False
        # Bots accept a swap request a few seconds after it arrives. If no other seat is free to move to,
        # someone on the simulated floor leaves first, so the demo always shows a completed swap.
        views = hub.views()
        for n in list(hub.alloc.nudges.values()):
            if n.status == "pending" and self.is_bot(n.sitter):
                first = self._nudge_seen.setdefault(n.id, now)
                open_seat = any(not v["priority"] and hub.alloc._open(sid, v) for sid, v in views.items())
                if not open_seat and hub.sim and now - first < 30:
                    pinned = hub.sim.pinned
                    spare = [sid for sid, v in views.items()          # only seats simply in use: flagged seats need staff
                             if not v["priority"] and v["state"] == "occupied" and not v["stale"]
                             and hub.seats[sid].kind == "simulated" and sid not in pinned
                             and sid not in hub.alloc.checkins and sid not in hub.alloc.holds]
                    if spare and n.id not in self._vacated:
                        hub.sim.vacate(sorted(spare, key=lambda s: views[s]["zone"] != views[n.seat]["zone"])[0], now)
                        self._vacated.add(n.id)
                    continue                             # wait until that seat shows as free
                if now - first >= 4:
                    try:
                        r = hub.alloc.respond(now, n.sitter, n.id, True, hub.views())
                        if r.new_seat:                   # actually move, so the visitor sees the swap happen
                            hub.alloc.checkin(now, n.sitter, r.new_seat, hub.views())
                            if hub.sim:
                                hub.sim.pin(r.new_seat)
                                hub.sim.unpin(n.seat, now)   # old seat empties -> the visitor's wishlist hold kicks in
                        changed = True
                    except ValueError:
                        pass
        if now - self._last_tick >= 15 and self.visitors:
            self._last_tick = now
            self.place_bots(hub, now)
        return changed
